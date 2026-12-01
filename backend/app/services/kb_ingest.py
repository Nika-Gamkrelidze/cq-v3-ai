"""Knowledge-base ingestion: extract text -> chunk -> embed -> store.

Supports unstructured docs (PDF/DOCX/TXT/MD), pasted text, and semi-structured CSV
(each row becomes a chunk with its fields preserved in JSONB metadata). Flexible by
design: doc_type is free-text, and arbitrary metadata/tags ride on each document/chunk.
"""
import asyncio
import csv
import hashlib
import io
import json
import logging
import time

from ..db import pool
from . import embeddings
from .embeddings.base import to_pgvector

log = logging.getLogger("cq")

CHUNK_SIZE = 1000        # characters
CHUNK_OVERLAP = 150

# Ingestion is the thing that starves everything else on this single event loop: a whole
# document used to go to the CPU-bound TEI encoder in ONE request, so a 400-chunk PDF
# monopolised the encoder for as long as it took. Cap it two ways — bounded batches, and
# one document's batch in flight at a time — so a latency-critical query embed (the chat
# copilot's read path) always has an encoder slot within roughly one batch's time.
EMBED_BATCH = 32
_embed_gate = asyncio.Semaphore(1)


class IngestError(RuntimeError):
    pass


async def _embed_batched(contents: list[str]) -> list[list[float]]:
    """Embed in EMBED_BATCH-sized slices under the ingest gate, concatenated in order.

    Order matters: callers zip the result against their chunk list positionally.
    """
    out: list[list[float]] = []
    for start in range(0, len(contents), EMBED_BATCH):
        batch = contents[start:start + EMBED_BATCH]
        async with _embed_gate:
            vecs = await embeddings.embed_texts(batch)
        # Per-batch guard: without it two batches could drift in opposite directions and
        # still produce a correct-looking total, silently misaligning content <-> vector.
        if len(vecs) != len(batch):
            raise IngestError(
                f"embedding count mismatch in batch at {start} ({len(vecs)} != {len(batch)})")
        out.extend(vecs)
    return out


# ---- text extraction -------------------------------------------------------
def extract_text(filename: str, content_type: str, data: bytes) -> str:
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    if name.endswith(".pdf") or "pdf" in ctype:
        return _pdf_text(data)
    # Legacy Office formats before the modern branches: ".doc" would otherwise fall into
    # the docx branch via its "application/msword" content type and die inside python-docx
    # with a parser traceback instead of a sentence the uploader can act on.
    if name.endswith(".doc"):
        raise ValueError("Legacy .doc is not supported — open the file in Word and save it "
                         "as .docx, then import again.")
    if name.endswith(".xls"):
        raise ValueError("Legacy .xls is not supported — open the file in Excel and save it "
                         "as .xlsx, then import again.")
    if name.endswith(".docx") or "word" in ctype or "officedocument.wordprocessingml" in ctype:
        return _docx_text(data)
    if name.endswith((".xlsx", ".xlsm")) or "spreadsheet" in ctype:
        return _xlsx_text(data)
    # txt / md / anything else WITHOUT a known extension: accept only if it really is text.
    # An unknown binary used to sail through this decode and die much later, in Postgres,
    # as `invalid byte sequence for encoding "UTF8": 0x00` — an error no uploader can act on.
    text = data.decode("utf-8", errors="replace")
    sample = text[:4000]
    if sample and (sample.count("\x00") + sample.count("�")) > len(sample) * 0.10:
        raise ValueError("Unsupported file type. Supported formats: PDF, DOCX, XLSX, CSV, "
                         "TXT, MD.")
    return text.replace("\x00", "")


def _pdf_text(data: bytes) -> str:
    return "\n\n".join(pdf_pages(data))


def pdf_pages(data: bytes) -> list[str]:
    """Each page's text, in order. `kb_scan` reads pages separately to find running headers,
    sentences cut at a page end and pages with no text layer."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "") for page in reader.pages]


def _docx_text(data: bytes) -> str:
    """Body text AND tables, in document order.

    `document.paragraphs` alone silently DROPS every table — and real customer documents
    (tariffs, product terms, SLA sheets) keep their load-bearing facts in tables. Verified
    with a real installment-terms document: paragraphs-only extraction lost the amount,
    term and rate rows entirely. Table rows are flattened to "cell | cell" lines, which
    both embeds and reads back well.
    """
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    parts: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag
        if tag.endswith('}p'):
            t = Paragraph(child, document).text
            if t.strip():
                parts.append(t)
        elif tag.endswith('}tbl'):
            for row in Table(child, document).rows:
                cells = [c.text.strip() for c in row.cells]
                line = " | ".join(dict.fromkeys(c for c in cells if c))  # dedupe merged cells
                if line:
                    parts.append(line)
    return "\n".join(parts)


def _xlsx_text(data: bytes) -> str:
    """Every sheet, flattened row-by-row to "cell | cell" lines — same shape as DOCX tables.

    Real spreadsheets are not clean grids: QA scorecards arrive with merged section
    banners, label/value preamble rows, spacer columns and cached formula errors
    ("#REF!"). This makes no attempt to understand the layout — it preserves every
    non-empty cell in reading order so the facts are searchable, and drops cells whose
    only content is a formula error (noise that would otherwise embed as "#REF! | #REF!").
    Merged ranges keep their value in the top-left cell only, which is exactly what we
    want: the banner text appears once.
    """
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        parts: list[str] = []
        for ws in wb.worksheets:
            sheet_parts: list[str] = []
            for row in ws.iter_rows(values_only=True):
                cells = []
                for v in row:
                    if v is None:
                        continue
                    s = str(v).strip()
                    if not s or s in _XLSX_FORMULA_ERRORS:
                        continue
                    cells.append(s)
                if cells:
                    sheet_parts.append(" | ".join(cells))
            if sheet_parts:
                # Name the sheet only in multi-sheet workbooks: a lone default "Sheet1"
                # label adds nothing, but "წონები" vs "შეფასება" disambiguates retrieval.
                if len(wb.worksheets) > 1:
                    parts.append(f"[{ws.title}]")
                parts.extend(sheet_parts)
                parts.append("")
        return "\n".join(parts).strip()
    finally:
        wb.close()


_XLSX_FORMULA_ERRORS = {"#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A", "#NULL!", "#NUM!"}


# ---- chunking --------------------------------------------------------------
def _wrap_long(paragraph: str, size: int, overlap: int) -> list[str]:
    """A block longer than one chunk, cut at the kindest place available.

    Word, PDF and Excel text arrives with single line breaks and no blank lines (there is no
    paragraph gap to split on), so the old hard cut every `size` characters sliced those
    documents mid-word. Lines are packed whole instead; only a single line longer than a chunk
    is cut by character, with the overlap, as before.
    """
    out: list[str] = []
    buf = ""
    for line in (ln.strip() for ln in paragraph.split("\n")):
        if not line:
            continue
        if len(line) > size:
            if buf:
                out.append(buf)
                buf = ""
            out.extend(line[i:i + size] for i in range(0, len(line), size - overlap))
        elif not buf:
            buf = line
        elif len(buf) + len(line) + 1 <= size:
            buf = f"{buf}\n{line}"
        else:
            out.append(buf)
            buf = line
    if buf:
        out.append(buf)
    return out


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    # A file written on Windows separates its paragraphs with CR LF CR LF, which the blank-line
    # split below would never see: the whole document became one block and was cut every
    # `size` characters, mid-sentence.
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    # Prefer paragraph boundaries, then line boundaries, and only then a hard cut.
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = f"{buf}\n\n{p}" if buf else p
        else:
            if buf:
                chunks.append(buf)
            if len(p) <= size:
                buf = p
            else:
                chunks.extend(_wrap_long(p, size, overlap))
                buf = ""
    if buf:
        chunks.append(buf)
    return chunks


def csv_to_chunks(data: bytes) -> list[tuple[str, dict]]:
    """Each CSV row -> (readable text, structured metadata).

    Two-column files are treated as key/value (or Q/A); wider files render all columns.
    """
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    out: list[tuple[str, dict]] = []
    for row in rows[1:]:
        fields = {header[i] if i < len(header) else f"col{i}": (row[i].strip() if i < len(row) else "")
                  for i in range(max(len(header), len(row)))}
        content = "\n".join(f"{k}: {v}" for k, v in fields.items() if v)
        if content:
            out.append((content, {"row": fields}))
    return out


# ---- pipeline --------------------------------------------------------------
async def _set_status(doc_id: str, status: str, **extra) -> None:
    sets = ["status = $2", "updated_at = now()"]
    vals = [doc_id, status]
    for i, (k, v) in enumerate(extra.items(), start=3):
        sets.append(f"{k} = ${i}")
        vals.append(v)
    async with pool().acquire() as conn:
        await conn.execute(f"UPDATE kb_documents SET {', '.join(sets)} WHERE id = $1", *vals)


def _checksum(text: str) -> str:
    return hashlib.md5((text or "").encode("utf-8")).hexdigest()


async def ingest_document(doc_id: str, client_id: str, source_type: str,
                          *, text: str | None = None, csv_bytes: bytes | None = None,
                          base_metadata: dict | None = None, event_id: str | None = None,
                          restructure: bool = False) -> None:
    """Background task: build chunks, embed them, store. Updates document status and,
    if given, the kb_events row (import history/audit).

    Known wart, deliberately preserved: every exception is swallowed into status='error'
    rather than raised, so a caller cannot tell success from failure from the await alone.
    Callers that need the outcome must re-read `kb_documents.status` — which is exactly what
    the curation apply path does (see docs/ADR-001-conversational-ai.md, "Stage 6 — Apply").
    """
    from . import kb_events
    base_metadata = base_metadata or {}
    started = time.monotonic()
    try:
        await _set_status(doc_id, "processing")
        if event_id:
            await kb_events.finish(event_id, "processing")
        if csv_bytes is not None:
            pairs = csv_to_chunks(csv_bytes)
            contents = [c for c, _ in pairs]
            metas = [{**base_metadata, **m} for _, m in pairs]
            full_text = "\n\n".join(contents)
        elif restructure:
            # Opt-in AI pass for files that do not follow the KB templates: Claude rewrites
            # the raw extracted text as discrete entries, which then take the CSV rows' path —
            # one entry, one chunk. Failures raise with an uploader-actionable sentence and
            # land on the document as status=error via the handler below.
            from . import kb_restructure
            pairs = await kb_restructure.restructure(text or "", client_id=client_id)
            contents = [c for c, _ in pairs]
            metas = [{**base_metadata, **m} for _, m in pairs]
            full_text = "\n\n".join(contents)
        else:
            full_text = text or ""
            # Section-aware: numbered rules and notes are kept whole, and a piece that starts
            # inside a section carries the section's title (kb_structure's docstring has the
            # document that made this necessary). Pure CPU over up to megabytes: off the loop.
            from .kb_structure import chunk_structured
            contents = await asyncio.to_thread(chunk_structured, full_text)
            metas = [dict(base_metadata) for _ in contents]

        ms = int((time.monotonic() - started) * 1000)
        if not contents:
            # No extractable text is a FAILURE the uploader must see, not a quiet "ready"
            # with zero chunks: a scanned (image-only) PDF used to import as ready while
            # contributing nothing to search, fact-check or the bot — the user believed
            # their document was in the knowledge base when it was invisible.
            msg = ("No readable text found in the file. If this is a scanned document, "
                   "run OCR or export a text-based version, then import again.")
            await _set_status(doc_id, "error", chunk_count=0, char_count=len(full_text),
                              ingest_ms=ms, error=msg)
            if event_id:
                await kb_events.finish(event_id, "error", detail=msg, duration_ms=ms)
            return

        vectors = await _embed_batched(contents)
        # Kept as the contract-level guard over the concatenated result, not just per batch.
        if len(vectors) != len(contents):
            raise IngestError(f"embedding count mismatch ({len(vectors)} != {len(contents)})")

        async with pool().acquire() as conn:
            async with conn.transaction():
                await conn.execute("DELETE FROM kb_chunks WHERE document_id = $1", doc_id)
                for i, (content, meta, vec) in enumerate(zip(contents, metas, vectors)):
                    await conn.execute(
                        """
                        INSERT INTO kb_chunks
                            (document_id, client_id, content, metadata, embedding, chunk_index, token_count)
                        VALUES ($1, $2, $3, $4::jsonb, $5::vector, $6, $7)
                        """,
                        doc_id, client_id, content, json.dumps(meta),
                        to_pgvector(vec), i, len(content) // 4,
                    )
        ms = int((time.monotonic() - started) * 1000)
        # Restructured docs checksum the ORIGINAL extracted text: the model's rewrite is not
        # deterministic, so hashing it would give the same source file a different checksum
        # on every import and quietly break checksum-based duplicate detection.
        checksum_src = (text or "") if restructure else full_text
        await _set_status(doc_id, "ready", chunk_count=len(contents), char_count=len(full_text),
                          content_text=full_text[:200000], checksum=_checksum(checksum_src),
                          ingest_ms=ms, error=None)
        if event_id:
            await kb_events.finish(event_id, "ready", chunk_count=len(contents), duration_ms=ms)
        log.info("kb ingest done: doc=%s chunks=%d", doc_id, len(contents))
    except Exception as exc:  # noqa: BLE001
        log.exception("kb ingest failed: doc=%s", doc_id)
        await _set_status(doc_id, "error", error=str(exc)[:500])
        if event_id:
            await kb_events.finish(event_id, "error", detail=str(exc)[:500])


async def reembed_document(doc_id: str, client_id: str) -> int:
    """Recompute embeddings for every chunk of a document (e.g. after model/dim change).
    Idempotent: reuses existing chunk content, only replaces vectors."""
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, content FROM kb_chunks WHERE document_id=$1 AND client_id=$2 ORDER BY chunk_index",
            doc_id, client_id)
    if not rows:
        return 0
    vectors = await _embed_batched([r["content"] for r in rows])
    if len(vectors) != len(rows):
        raise IngestError(
            f"embedding count mismatch: got {len(vectors)} vectors for {len(rows)} chunks")
    async with pool().acquire() as conn:
        async with conn.transaction():
            for r, vec in zip(rows, vectors):
                await conn.execute(
                    "UPDATE kb_chunks SET embedding=$2::vector WHERE id=$1", r["id"], to_pgvector(vec))
        await conn.execute(
            "UPDATE kb_documents SET updated_at=now() WHERE id=$1 AND client_id=$2", doc_id, client_id)
    return len(rows)


async def reembed_chunk(chunk_id: str, client_id: str, new_content: str | None = None) -> None:
    """Re-embed a single chunk, optionally after editing its content."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT content, document_id FROM kb_chunks WHERE id=$1 AND client_id=$2", chunk_id, client_id)
        if row is None:
            raise IngestError("chunk not found")
        content = new_content if new_content is not None else row["content"]
    vec = (await embeddings.embed_texts([content]))[0]
    async with pool().acquire() as conn:
        await conn.execute(
            "UPDATE kb_chunks SET content=$2, embedding=$3::vector, token_count=$4 WHERE id=$1",
            chunk_id, content, to_pgvector(vec), len(content) // 4)
        await conn.execute(
            "UPDATE kb_documents SET updated_at=now() WHERE id=$1", row["document_id"])
