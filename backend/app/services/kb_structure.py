"""Document structure for the knowledge-base import: page cleaning and section-aware chunking.

Pure functions, no I/O: `kb_scan` and `kb_ingest` call them, tests call them directly.

Why this exists (2026-12-01). A real Georgian procedure PDF (a two-column table: section title
on the left, numbered rules on the right, a running title and "pg. N" on every page) went
through the plain chunker like this: pages joined with a blank line, every page re-starting
with "pg. N" and the title, and pieces cut every ~1,000 characters at whatever line came next.
Rule N2 ("it is NOT allowed to hand a receipt carrying a personal number to another
customer") was cut at the page end, so one piece said "not allowed … (if the receipt" and the
next said "shows a personal number) be handed to another customer" — the second piece alone
reads as the opposite rule. Three fixes, in order:

1. `clean_pages`: running headers/footers and page-number lines are removed, and a page that
   ends mid-sentence is joined to the next one instead of being cut there.
2. `blocks`: the text is read as numbered items (1. / 3.1 / 5.1.2 / N1 - / Note:), markdown
   headings and paragraphs, and a section title ("3. …" followed by "3.1 …") is remembered.
3. `chunk_structured`: items are packed whole; one never straddles two pieces unless it alone
   is longer than a piece, and then it is cut between SENTENCES and every continuation carries
   the section and the item's own opening words, so "N2 - it is not allowed…" travels with
   the rest of rule N2.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .kb_ingest import CHUNK_OVERLAP, CHUNK_SIZE

# A context line put in front of a piece that starts inside a section. Recognisable in the
# chunk viewer and harmless to embedding; `CONTEXT_MARK` lets tests and the UI tell it apart.
CONTEXT_MARK = "§ "

# ---- line classification -------------------------------------------------------------------
# A numbered item: "3." "3.1" "5.1.2" "1)" — but not a date ("24/05/2019"), not "10-ზე", and
# not an amount that happens to open a wrapped line ("20 ქვითარი)").
_NUMBERED = re.compile(r"^(?:\d{1,3}\.){1,4}\d{0,3}\s+\S|^\d{1,3}[.)]\s+\S")
_TOP_LEVEL = re.compile(r"^(\d{1,3})\.\s+\S")
_SUB_LEVEL = re.compile(r"^(\d{1,3})\.\d{1,3}")
# "N1 -", "N 2 –", "№3." — the note numbering Georgian procedures use.
_NOTE_NUM = re.compile(r"^(?:N|№)\s?\d{1,3}\s*[-–—.:)]")
_NOTE_WORD = re.compile(
    r"^(?:შენიშვნა|შენიშვა|შენიშვნები|მნიშვნელოვანია|გამონაკლისი|Note|Notes|NB|Important|"
    r"Exception|Примечание|Важно|Исключение)\s*[:.\-–]", re.IGNORECASE)
_LETTERED = re.compile(r"^[a-zა-ჰа-я][.)]\s+\S", re.IGNORECASE)
_MD_HEADING = re.compile(r"^#{1,6}\s+\S")
_BULLET = re.compile(r"^[-•✓✔▪◦●*–]\s+\S")

# Page-number lines: "pg. 3", "Page 3 of 7", "3/7", "გვერდი 3", "стр. 3", a lone "3".
_PAGE_NUMBER = re.compile(
    r"^(?:pg\.?|p\.|page|გვ\.?|გვერდი|стр\.?|страница)?\s*\d{1,4}"
    r"(?:\s*(?:/|of|из|-დან)\s*\d{1,4})?\s*\.?$", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?:;»”\"')\]]$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+")


def is_block_start(line: str) -> bool:
    """True when a line opens a new item: a numbered rule, a note, a lettered sub-point or a
    markdown heading. Bullets are NOT block starts: they belong to the item that introduced
    them ("1.1 The users are:" + its ✓ list stay together)."""
    s = line.strip()
    return bool(s) and bool(_NUMBERED.match(s) or _NOTE_NUM.match(s) or _NOTE_WORD.match(s)
                            or _LETTERED.match(s) or _MD_HEADING.match(s))


def _norm(line: str) -> str:
    """The comparison key for header/footer detection: whitespace collapsed, digits masked
    (a running footer often carries its page number), case folded."""
    return re.sub(r"\d+", "#", " ".join(line.split())).casefold()


# ---- page cleaning ---------------------------------------------------------------------------
EDGE_LINES = 3          # how far from the top/bottom of a page a running line may sit


@dataclass
class Cleaned:
    text: str
    removed_lines: int = 0          # running header/footer and page-number lines removed
    joined_pages: int = 0           # page breaks that fell mid-sentence and were joined
    dropped_pages: list[int] = field(default_factory=list)      # 1-based


def _edge_positions(lines: list[str]) -> list[int]:
    idx = [i for i, ln in enumerate(lines) if ln.strip()]
    return sorted(set(idx[:EDGE_LINES] + idx[-EDGE_LINES:]))


def clean_pages(pages: list[str], *, drop: set[int] | None = None) -> Cleaned:
    """Pages (as extracted, in order) -> one clean text.

    `drop` names 1-based pages to leave out (the scan's document-control pages, when the
    uploader accepts that fix). A single "page" (DOCX, XLSX, text) passes through with only
    its line endings normalised.
    """
    drop = set(drop or ())
    pages = [(p or "").replace("\r\n", "\n").replace("\r", "\n") for p in pages]
    kept = [(n, p) for n, p in enumerate(pages, 1) if n not in drop]
    out = Cleaned(text="", dropped_pages=sorted(n for n in drop if 1 <= n <= len(pages)))
    if not kept:
        return out

    split = [(n, p.split("\n")) for n, p in kept]
    # A line is "running" when it sits at a page edge on at least half the pages (and on at
    # least two). Only those edge occurrences are removed; the same words in the body stay.
    running: set[str] = set()
    if len(split) >= 2:
        seen: dict[str, set[int]] = {}
        for n, lines in split:
            for i in _edge_positions(lines):
                key = _norm(lines[i])
                if key:
                    seen.setdefault(key, set()).add(n)
        need = max(2, math.ceil(len(split) * 0.5))
        running = {k for k, ns in seen.items() if len(ns) >= need}

    kept_title = False
    cleaned_pages: list[list[str]] = []
    for _, lines in split:
        edges = set(_edge_positions(lines))
        body: list[str] = []
        for i, line in enumerate(lines):
            s = line.strip()
            if i in edges and s:
                if _PAGE_NUMBER.match(s):
                    out.removed_lines += 1
                    continue
                if _norm(s) in running:
                    # The first occurrence of a running TITLE is kept once: it names the
                    # document, and it is often the only place the name appears.
                    if not kept_title and not any(ch.isdigit() for ch in s):
                        kept_title = True
                        body.append(line.rstrip())
                        continue
                    out.removed_lines += 1
                    continue
            body.append(line.rstrip())
        cleaned_pages.append(body)

    parts: list[str] = []
    for body in cleaned_pages:
        text = "\n".join(body).strip("\n")
        # Collapse runs of blank lines a table layout leaves behind ("\n \n \n").
        text = re.sub(r"\n[ \t]*(?:\n[ \t]*)+", "\n\n", text).strip()
        if not text:
            continue
        if parts:
            prev_last = parts[-1].rstrip().split("\n")[-1].strip()
            next_first = text.split("\n", 1)[0].strip()
            if prev_last and not _SENTENCE_END.search(prev_last) and not is_block_start(next_first):
                # The page ended mid-sentence: carry on as the same paragraph.
                parts[-1] = parts[-1].rstrip() + "\n" + text
                out.joined_pages += 1
                continue
        parts.append(text)
    out.text = "\n\n".join(parts).strip()
    return out


# ---- blocks ----------------------------------------------------------------------------------
@dataclass
class Block:
    text: str
    section: str = ""           # the section title in force where this block sits
    heading: bool = False       # this block opens a section
    title_only: bool = False    # ...and holds nothing but the title (its words ride along as
                                # the context line of the next piece, so it never stands alone)


HEADING_MAX = 250               # a "3. …" block longer than this is a rule, not a title


def _one_line(text: str) -> str:
    return " ".join(text.split())


def blocks(text: str) -> list[Block]:
    """Text -> items in order, each knowing its section title."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    raw: list[str] = []
    buf: list[str] = []
    for line in text.split("\n"):
        if not line.strip():
            if buf:
                raw.append("\n".join(buf))
                buf = []
            continue
        if buf and is_block_start(line):
            raw.append("\n".join(buf))
            buf = []
        # Leading spaces are layout (a PDF's hanging indent), never meaning, in KB text.
        buf.append(" ".join(line.split()) if line.startswith((" ", "\t")) else line.rstrip())
    if buf:
        raw.append("\n".join(buf))

    out: list[Block] = []
    section = ""
    for i, b in enumerate(raw):
        first = b.lstrip().split("\n", 1)[0].strip()
        heading = title_only = False
        if _MD_HEADING.match(first):
            # A markdown heading opens a section whatever follows it; the title is its own
            # line only (the paragraph under it is content).
            heading = True
            title_only = "\n" not in b.strip()
            section = _one_line(first.lstrip("#"))[:HEADING_MAX]
        else:
            top = _TOP_LEVEL.match(first)
            nxt = raw[i + 1].lstrip() if i + 1 < len(raw) else ""
            sub = _SUB_LEVEL.match(nxt)
            if top and len(b) <= HEADING_MAX and sub and sub.group(1) == top.group(1):
                heading = title_only = True
                section = _one_line(b)
        out.append(Block(text=b.strip(), section=section, heading=heading, title_only=title_only))
    return out


# ---- chunking --------------------------------------------------------------------------------
def _context(section: str, lead: str = "") -> str:
    head = section[:160]
    if lead:
        head = f"{head} › {lead}" if head else lead
    return CONTEXT_MARK + head if head else ""


def _lead(block_text: str) -> str:
    """The opening words of an item, carried by each continuation of it."""
    first = _one_line(block_text)
    return (first[:90].rsplit(" ", 1)[0] + " …") if len(first) > 90 else first


_ENDS_SENTENCE = re.compile(r"[.!?;:]\s*$")


def _units(text: str, limit: int) -> list[tuple[str, bool]]:
    """(text, starts a new line). Lines stay whole; only a line longer than `limit` is cut,
    between sentences, and a sentence longer than `limit` by character with overlap."""
    out: list[tuple[str, bool]] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        if len(line) <= limit:
            out.append((line, True))
            continue
        first = True
        for s in (s for s in _SENTENCE_SPLIT.split(line) if s.strip()):
            if len(s) <= limit:
                out.append((s, first))
            else:
                step = max(1, limit - CHUNK_OVERLAP)
                out.extend((s[i:i + limit], first and i == 0) for i in range(0, len(s), step))
            first = False
    return out


def _render(units: list[tuple[str, bool]]) -> str:
    parts: list[str] = []
    for k, (text, new_line) in enumerate(units):
        if k:
            parts.append("\n" if new_line else " ")
        parts.append(text)
    return "".join(parts)


def _sentences(text: str, limit: int) -> list[str]:
    """Cut an over-long item into <= limit pieces. Line breaks are kept; a cut falls after a
    line or sentence that ENDS a sentence whenever that still fills half a piece, so a
    continuation rarely starts mid-sentence (PDF lines wrap anywhere)."""
    out: list[str] = []
    cur: list[tuple[str, bool]] = []
    for unit in _units(text, limit):
        cur.append(unit)
        while len(cur) > 1 and len(_render(cur)) > limit:
            cut = len(cur) - 1
            for j in range(len(cur) - 1, 0, -1):
                if _ENDS_SENTENCE.search(cur[j - 1][0]) and len(_render(cur[:j])) >= limit // 2:
                    cut = j
                    break
                if len(_render(cur[:j])) < limit // 2:
                    break
            out.append(_render(cur[:cut]))
            cur = [(t, True if k == 0 else nl) for k, (t, nl) in enumerate(cur[cut:])]
    if cur:
        out.append(_render(cur))
    return [p for p in out if p.strip()]


def chunk_structured(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """Section-aware chunking: whole items packed up to `size`, a new piece at every section
    title, and section context in front of any piece that starts inside a section.

    Every piece is at most `size` characters, context line included.
    """
    items = blocks(text)
    chunks: list[str] = []
    buf = ""
    buf_section = None
    title_only = False          # the buffer holds a section title and nothing else yet

    def flush():
        nonlocal buf, title_only
        if buf.strip():
            chunks.append(buf.strip())
        buf = ""
        title_only = False

    for b in items:
        if b.heading:
            flush()
            buf_section = b.section
            buf = b.text
            title_only = b.title_only
            continue
        if buf and b.section != buf_section:
            flush()
        if buf and len(buf) + 2 + len(b.text) <= size:
            buf = f"{buf}\n\n{b.text}"
            title_only = False
            continue
        # A new piece starts with this item. A buffered bare title is not flushed as a piece
        # of its own: the context line below carries it.
        if title_only:
            buf = ""
        flush()
        buf_section = b.section
        ctx = _context(b.section)
        if ctx and len(ctx) + 1 + len(b.text) <= size:
            buf = f"{ctx}\n{b.text}"
            continue
        if len(b.text) <= size:
            buf = b.text                     # fits only without its context line
            continue
        # The item alone is longer than a piece: cut between sentences; every continuation
        # carries the section AND the item's opening words.
        lead_ctx = _context(b.section, _lead(b.text))
        room = size - (len(lead_ctx) + 1)
        parts = _sentences(b.text, max(200, room))
        for k, part in enumerate(parts):
            head = ctx if k == 0 else lead_ctx
            piece = f"{head}\n{part}" if head else part
            chunks.append(piece[:size])
    flush()
    return chunks
