"""The pre-import scan: read an uploaded document, clean it, and say what could mislead the KB.

Every file upload (`POST /kb/documents/upload`, and the operator's twin in kb_admin) goes
through `prepare_upload`. It always CLEANS the text (`kb_structure.clean_pages`: running
headers, page numbers, sentences cut at a page end) and always produces a report. Whether the
report can stop the import is the caller's choice:

* `check=True` (the workspace UI sends it): a STOP finding returns 409 with the report and
  stores nothing. The uploader reads the findings and either re-uploads a fixed file, presses
  "Import anyway" (`check` off), or accepts the automatic fix (`fix=True`).
* `check=False` (the default, so the B2B `/v1/kb` API keeps working unchanged): the import
  goes ahead; findings that would have stopped it are recorded on the document
  (`metadata.import_scan.forced`) and in the import's activity row.

The checks are deterministic, cost no tokens and send nothing anywhere. What they look for,
and why each one can mislead a knowledge base:

  stop  scanned_pages      pages that are images: their rules are silently missing.
  stop  garbled_text       broken font encoding: text that reads as nonsense.
  stop  legacy_font        AcadNusx and friends: Georgian stored as Latin letters.
  stop  control_pages      version history / approval sheets: names and dates, no answers;
                           FIXABLE: dropped on `fix=True`.
  stop  confidential       the document says it is confidential: keep it internal, never
                           share it with the bot (and AI restructure sends it to the AI).
  stop  personal_data      personal ID numbers, card numbers, IBANs: customer data does not
                           belong in a searchable KB.
  stop  duplicate          the same text is already in this workspace's KB.
  note  cleaned            what the cleaner did (lines removed, page breaks joined).
  note  control_removed    the pages `fix` dropped.
  note  internal_refs      file-server paths and drive letters: fine internally, not public.
  note  short              very little text.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field

from ..db import pool
from . import kb_ingest, kb_structure

STOP = "stop"
NOTE = "note"

NO_TEXT_MESSAGE = ("No readable text found in the file. If this is a scanned document, run OCR "
                   "or export a text-based version, then import again.")


# ---- reading -----------------------------------------------------------------------------------
@dataclass
class Document:
    kind: str                                   # pdf | docx | xlsx | text
    pages: list[str]
    fonts: set[str] = field(default_factory=set)
    image_pages: set[int] = field(default_factory=set)      # 1-based


def _pdf(data: bytes) -> Document:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    pages: list[str] = []
    fonts: set[str] = set()
    images: set[int] = set()
    for n, page in enumerate(reader.pages, 1):
        pages.append(page.extract_text() or "")
        try:
            res = page.get("/Resources")
            res = res.get_object() if res is not None else {}
            for f in (res.get("/Font") or {}).values():
                name = f.get_object().get("/BaseFont")
                if name:
                    fonts.add(str(name).lstrip("/"))
            for x in (res.get("/XObject") or {}).values():
                if x.get_object().get("/Subtype") == "/Image":
                    images.add(n)
        except Exception:  # noqa: BLE001 — a malformed resource dict costs a check, not the import
            pass
    return Document(kind="pdf", pages=pages, fonts=fonts, image_pages=images)


_DOCX_FONT = re.compile(r'w:(?:ascii|hAnsi|cs|eastAsia)="([^"]+)"')


def _docx_fonts(data: bytes) -> set[str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            out: set[str] = set()
            for name in ("word/document.xml", "word/styles.xml"):
                if name in z.namelist():
                    xml = z.read(name)[:5_000_000].decode("utf-8", "replace")
                    out.update(_DOCX_FONT.findall(xml))
            return out
    except Exception:  # noqa: BLE001
        return set()


def read_document(filename: str, content_type: str, data: bytes) -> Document:
    """One parse of the upload. Raises (ValueError and parser errors) exactly where
    `kb_ingest.extract_text` raises, with the same sentences."""
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    if name.endswith(".pdf") or "pdf" in ctype:
        return _pdf(data)
    text = kb_ingest.extract_text(filename, content_type, data)
    if name.endswith(".docx") or "officedocument.wordprocessingml" in ctype or "word" in ctype:
        return Document(kind="docx", pages=[text], fonts=_docx_fonts(data))
    if name.endswith((".xlsx", ".xlsm")) or "spreadsheet" in ctype:
        return Document(kind="xlsx", pages=[text])
    return Document(kind="text", pages=[text])


# ---- checks ------------------------------------------------------------------------------------
@dataclass
class Issue:
    code: str
    severity: str
    message: str                 # English, for API callers; the UI translates by `code`
    fix: str = ""
    pages: list[int] = field(default_factory=list)
    samples: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    fixable: bool = False

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message,
                "fix": self.fix, "pages": self.pages, "samples": self.samples,
                "params": self.params, "fixable": self.fixable}


def _flat(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def _line_with(text: str, needle: str) -> str:
    for line in (text or "").split("\n"):
        if needle in line.casefold():
            return " ".join(line.split())[:160]
    return ""


_CONTROL_WORDS = (
    # ka
    "დოკუმენტის ისტორია", "ვერსია", "დოკუმენტის მფლობელი", "დოკუმენტის ავტორი",
    "დამტკიცების მეთოდი", "დამტკიცების თარიღი", "ძალაში შესვლის", "შემდეგი განახლების",
    "ხელმოწერა", "თანამდებობა", "დოკუმენტის დასახელება", "შეთანხმებულია", "დამტკიცებულია",
    # en
    "document history", "revision history", "version history", "change log", "document owner",
    "approved by", "approval date", "effective date", "next review", "signature",
    "prepared by", "reviewed by", "position",
    # ru
    "история документа", "история изменений", "владелец документа", "утверждено",
    "дата утверждения", "дата вступления", "подпись", "должность", "согласовано",
)
# A sentence end after a WORD (three letters or more): "pg. 1", "ა.შ." and "1.0" are not prose.
_SENTENCE_END = re.compile(r"(?<=[^\W\d_]{3})[.!?](?=\s|$)")


def control_pages(pages: list[str]) -> list[int]:
    """1-based pages that are document control (version history, approval/signature sheets).

    A page qualifies on three or more DISTINCT control phrases AND little running prose
    (fewer than 4 sentence endings per 1,000 characters) — a procedure page that happens to
    say "signature" once is prose and stays. Never every page: a document that is all
    "control" is a register, and dropping all of it would import nothing.
    """
    if len(pages) < 2:
        return []
    out: list[int] = []
    for n, page in enumerate(pages, 1):
        flat = _flat(page)
        if not flat:
            continue
        hits = sum(1 for w in _CONTROL_WORDS if w in flat)
        density = len(_SENTENCE_END.findall(page)) * 1000 / max(len(flat), 1)
        if hits >= 3 and density < 4:
            out.append(n)
    return [] if len(out) == len(pages) else out


_CONFIDENTIAL = (
    "კონფიდენციალურ", "შიდა მოხმარებისთვის", "მხოლოდ შიდა მოხმარების",
    "confidential", "internal use only", "for internal use", "do not distribute",
    "not for distribution", "proprietary and confidential",
    "конфиденциальн", "для внутреннего использования", "коммерческая тайна",
    "не подлежит распространению",
)

_PERSONAL_ID = re.compile(r"(?<![\w\d])\d{11}(?![\w\d])")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
_INTERNAL_REF = re.compile(r"\\\\[\w.\-]+\\[^\s]*|\b[A-Z]:\\[^\s]+", re.UNICODE)
_LEGACY_FONTS = ("acadnusx", "acad nusx", "acadmtavr", "litnusx", "litmtavr", "grigolia")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    try:
        return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1
    except ValueError:
        return False


def _mask(s: str, keep: int = 2) -> str:
    s = s.replace(" ", "").replace("-", "")
    return s[:keep] + "•" * max(3, len(s) - 2 * keep) + s[-keep:]


def personal_data(text: str) -> tuple[dict, list[str]]:
    """Counts of personal IDs / card numbers / IBANs and up to three MASKED samples — the
    report never repeats a full number back."""
    counts = {"ids": 0, "cards": 0, "ibans": 0}
    samples: list[str] = []
    for m in _IBAN.finditer(text):
        if _iban_ok(m.group()):
            counts["ibans"] += 1
            samples.append(_mask(m.group(), 4))
    scrubbed = _IBAN.sub(" ", text)
    for m in _CARD.finditer(scrubbed):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn(digits):
            counts["cards"] += 1
            samples.append(_mask(digits, 4))
    for m in _PERSONAL_ID.finditer(scrubbed):
        counts["ids"] += 1
        samples.append(_mask(m.group(), 2))
    return counts, list(dict.fromkeys(samples))[:3]


MASK_ID, MASK_CARD, MASK_IBAN = "[ID]", "[CARD]", "[IBAN]"


def mask_personal(text: str) -> tuple[str, int]:
    """(text with personal IDs / card numbers / IBANs replaced by [ID] / [CARD] / [IBAN], how
    many were replaced). The same detectors as `personal_data`, so "what the scan reports" and
    "what Ask the KB never lets a model or a table see" cannot drift apart."""
    count = 0

    def _iban(m):
        nonlocal count
        if not _iban_ok(m.group()):
            return m.group()
        count += 1
        return MASK_IBAN

    def _card(m):
        nonlocal count
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn(digits):
            count += 1
            return MASK_CARD
        return m.group()

    def _pid(m):
        nonlocal count
        count += 1
        return MASK_ID

    out = _IBAN.sub(_iban, text or "")
    out = _CARD.sub(_card, out)
    out = _PERSONAL_ID.sub(_pid, out)
    return out, count


def _letters(text: str) -> tuple[int, int]:
    geo = len(re.findall(r"[Ⴀ-ჿᲐ-Ჿ]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return geo, latin


def scan(doc: Document, cleaned: kb_structure.Cleaned, *, control: list[int], fixed: bool,
         restructure: bool, duplicate: str | None) -> list[Issue]:
    text = cleaned.text
    raw = "\n\n".join(doc.pages)
    issues: list[Issue] = []

    if doc.kind == "pdf":
        scanned = [n for n, p in enumerate(doc.pages, 1)
                   if len(p.strip()) < 20 and n in doc.image_pages]
        if scanned:
            issues.append(Issue(
                "scanned_pages", STOP,
                f"{len(scanned)} page(s) are images with no text layer; their content will be "
                "missing from the knowledge base.",
                "Run OCR on the file or export it again as a text PDF, then upload it again.",
                pages=scanned))

    visible = re.sub(r"\s", "", raw)
    bad = len(re.findall(r"[�-\x00-\x08\x0b\x0c\x0e-\x1f]", raw))
    if visible and bad >= 5 and bad > len(visible) * 0.005:
        issues.append(Issue(
            "garbled_text", STOP,
            f"{bad} characters could not be read (broken font encoding); parts of the text "
            "will be nonsense.",
            "Open the file, save or export it again (PDF: 'Save as PDF' from the original "
            "document), and upload the new file.", params={"count": bad}))

    legacy = sorted(f for f in doc.fonts if any(k in f.casefold() for k in _LEGACY_FONTS))
    if legacy:
        geo, latin = _letters(raw)
        if latin > geo:
            issues.append(Issue(
                "legacy_font", STOP,
                "The document uses an old Georgian font (" + ", ".join(legacy[:3]) + "). Its "
                "Georgian text is stored as Latin letters and will import as gibberish.",
                "Convert the text to a Unicode font (for example Sylfaen) and export the file "
                "again.", params={"fonts": legacy[:3]}))

    if control:
        if fixed:
            issues.append(Issue(
                "control_removed", NOTE,
                "Removed the version-history and approval pages.", pages=list(control)))
        else:
            issues.append(Issue(
                "control_pages", STOP,
                "Version-history or approval pages were found. They hold employee names and "
                "dates, not answers, and would come up in searches.",
                "Remove those pages, or let the import remove them automatically.",
                pages=list(control), fixable=True))

    flat = _flat(raw)
    marker = next((m for m in _CONFIDENTIAL if m in flat), None)
    if marker:
        issues.append(Issue(
            "confidential", STOP,
            "The document says it is confidential. It will be imported as INTERNAL: staff and "
            "operator drafts can use it; never share it with the public bot."
            + (" AI restructuring sends its text to the AI provider." if restructure else ""),
            "If that is fine, import anyway and keep it internal. Otherwise upload a public "
            "version without internal details.",
            samples=[s for s in [_line_with(raw, marker)] if s], params={"ai": restructure}))

    counts, masked = personal_data(text)
    if any(counts.values()):
        issues.append(Issue(
            "personal_data", STOP,
            "The text contains what look like personal data: "
            f"{counts['ids']} personal ID number(s), {counts['cards']} card number(s), "
            f"{counts['ibans']} IBAN(s). Anyone searching the knowledge base would see them.",
            "Remove customers' numbers from the document and upload it again. A company's own "
            "account number for payments is fine — import anyway.",
            samples=masked, params=counts))

    if duplicate:
        issues.append(Issue(
            "duplicate", STOP,
            f'The same text is already in the knowledge base as "{duplicate}".',
            "Delete or update the existing document instead of importing a second copy.",
            params={"title": duplicate}))

    if cleaned.removed_lines or cleaned.joined_pages:
        issues.append(Issue(
            "cleaned", NOTE,
            f"Removed {cleaned.removed_lines} repeated header/footer or page-number line(s) "
            f"and joined {cleaned.joined_pages} sentence(s) cut at a page end.",
            params={"lines": cleaned.removed_lines, "joined": cleaned.joined_pages}))

    refs = list(dict.fromkeys(m.group()[:120] for m in _INTERNAL_REF.finditer(text)))
    if refs:
        issues.append(Issue(
            "internal_refs", NOTE,
            f"{len(refs)} internal file path(s) found. Fine for staff; do not share this "
            "document with the public bot.", samples=refs[:3], params={"count": len(refs)}))

    if len(text.strip()) < 300:
        issues.append(Issue(
            "short", NOTE, "The document has very little text.",
            params={"chars": len(text.strip())}))
    return issues


# ---- the upload seam ---------------------------------------------------------------------------
class ScanReject(Exception):
    """The upload cannot be imported at all (unreadable, empty, too large)."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class ScanStop(Exception):
    """`check=True` and the scan found something the uploader must decide about."""

    def __init__(self, report: dict):
        super().__init__("The document needs a decision before it is imported.")
        self.report = report


def _md5(text: str) -> str:
    return hashlib.md5((text or "").encode("utf-8")).hexdigest()


async def _duplicate(client_id: str, checksums: list[str]) -> str | None:
    async with pool().acquire() as conn:
        return await conn.fetchval(
            """
            SELECT title FROM kb_documents
             WHERE client_id = $1 AND checksum = ANY($2::text[]) AND status = 'ready'
             ORDER BY created_at DESC LIMIT 1
            """, client_id, checksums)


def _analyse(doc: Document, fix: bool) -> tuple[list[int], kb_structure.Cleaned, int]:
    control = control_pages(doc.pages) if doc.kind == "pdf" else []
    cleaned = kb_structure.clean_pages(doc.pages, drop=set(control) if fix else None)
    pieces = len(kb_structure.chunk_structured(cleaned.text)) if cleaned.text else 0
    return control, cleaned, pieces


async def prepare_upload(*, client_id: str, filename: str, content_type: str, data: bytes,
                         restructure: bool, check: bool, fix: bool,
                         max_ai_chars: int) -> tuple[str, dict]:
    """(clean text to import, report). Raises ScanReject or, with `check`, ScanStop."""
    try:
        # pypdf/python-docx parsing is synchronous and CPU-bound: off the event loop.
        doc = await asyncio.to_thread(read_document, filename, content_type, data)
    except Exception as exc:  # noqa: BLE001
        raise ScanReject(422, f"Could not read file: {exc}") from exc
    raw = "\n\n".join(doc.pages)
    if not raw.strip():
        raise ScanReject(422, NO_TEXT_MESSAGE)
    control, cleaned, pieces = await asyncio.to_thread(_analyse, doc, fix)
    if not cleaned.text.strip():
        raise ScanReject(422, NO_TEXT_MESSAGE)
    if restructure and len(cleaned.text) > max_ai_chars:
        raise ScanReject(422, kb_restructure_oversize())

    duplicate = await _duplicate(client_id, [_md5(cleaned.text), _md5(raw)])
    issues = scan(doc, cleaned, control=control, fixed=fix, restructure=restructure,
                  duplicate=duplicate)
    stops = [i for i in issues if i.severity == STOP]
    report = {
        "issues": [i.as_dict() for i in issues],
        "stops": len(stops),
        "fixable": any(i.fixable for i in stops),
        "only_fixable": bool(stops) and all(i.fixable for i in stops),
        "forced": [] if check else [i.code for i in stops],
        "pages": len(doc.pages),
        "chars": len(cleaned.text),
        "pieces": pieces,
    }
    if check and stops:
        raise ScanStop(report)
    return cleaned.text, report


def kb_restructure_oversize() -> str:
    from .kb_restructure import OVERSIZE_MESSAGE
    return OVERSIZE_MESSAGE


def summary(report: dict) -> dict:
    """What is stored on the document (`metadata.import_scan`): codes only, no samples."""
    return {"forced": list(report.get("forced") or []),
            "notes": [i["code"] for i in report.get("issues") or [] if i["severity"] == NOTE]}
