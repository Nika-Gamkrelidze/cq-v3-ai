"""Interactive messages from another answer engine (Briano): the structure CQ accepts.

Contract: docs/INTERACTIVE_MESSAGES.md. The engine sends its reply text AND, beside it, a list of
`actions` — each `{"type": "choices" | "cards" | "links" | "form" | "handoff", ...}`. This module
turns that list into CQ's own, channel-neutral `reply.rich` (what Swift Chat draws) and nothing
else gets through:

  * only the types the workspace switched on (`rich_types`; `form` is off unless asked for — a
    form collects personal data), at most MAX_BLOCKS of them;
  * every string is plain text of a bounded length (no HTML is ever interpreted; a renderer must
    show it as text);
  * every URL is http(s) and passes the SAME rule as links in the reply text (the workspace's
    allowed hosts or "keep every link"); an image must be https;
  * an item that is malformed is dropped, a block with nothing left is dropped, and the reason is
    recorded in `Rich.dropped` (the operator's test chat shows it) — it never raises;
  * `handoff` is not a block: it is the engine saying a person should take over (read by
    `chat_engine.handoff_signal`), and is skipped here.

The reply TEXT stays the fallback: a client that cannot draw a block still shows the text the
engine wrote, so `fallback_text` is used only when the engine sent no text at all.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

VERSION = 1

CHOICES, CARDS, LINKS, FORM = "choices", "cards", "links", "form"
TYPES = (CHOICES, CARDS, LINKS, FORM)
# A form asks the customer for personal data: it is opt-in per workspace (`rich_types`).
DEFAULT_TYPES = (CHOICES, CARDS, LINKS)
HANDOFF = "handoff"
DEFAULT_HANDOFF_ACTIONS = (HANDOFF,)

MAX_ACTIONS = 12          # read at most this many items of the list
MAX_BLOCKS = 5            # and send at most this many blocks
MAX_OPTIONS = 10
MAX_CARDS = 10
MAX_CARD_BUTTONS = 3
MAX_LINKS = 5
MAX_FIELDS = 10
MAX_SELECT_OPTIONS = 20

LABEL = 40                # a button / option / link label
PROMPT = 200
TITLE = 80
SUBTITLE = 120
PRICE = 40                # shown as written ("from 120 ₾"); CQ never parses or converts it
DESCRIPTION = 300
VALUE = 500               # the text a tap sends back as the customer's message
URL = 2000
FIELD_LABEL = 80
PLACEHOLDER = 80
SUBMIT = 30
MAX_FIELD_LENGTH = 1000

FIELD_TYPES = ("text", "textarea", "number", "phone", "email", "date", "select", "checkbox")
LAYOUTS = ("carousel", "list")

_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]")
_HTTP_RE = re.compile(r"(?i)https?://")


@dataclass
class Rich:
    blocks: list[dict] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)     # why something was not sent
    seen: list[str] = field(default_factory=list)        # the `type` of every action the engine sent

    def payload(self) -> dict | None:
        """What goes in `reply.rich`, or None when nothing is left to draw."""
        return {"version": VERSION, "blocks": self.blocks} if self.blocks else None


# ---- small cleaners -------------------------------------------------------------------------------
def _text(value, limit: int, *, multiline: bool = False) -> str:
    """Plain text, bounded: control and bidi-override characters removed, whitespace tidied, cut
    at `limit` with an ellipsis. Not a string → ''."""
    if not isinstance(value, str):
        return ""
    s = _CTRL_RE.sub("", value.replace("\r\n", "\n").replace("\r", "\n"))
    if multiline:
        s = "\n".join(" ".join(line.split()) for line in s.split("\n")).strip()
    else:
        s = " ".join(s.split())
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _id(value) -> str | None:
    return value if isinstance(value, str) and _ID_RE.fullmatch(value) else None


def _url(value, url_ok: Callable[[str], bool], *, https_only: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or len(s) > URL or _CTRL_RE.search(s) or any(c.isspace() for c in s):
        return None
    if not _HTTP_RE.match(s) or (https_only and not s.lower().startswith("https://")):
        return None
    return s if url_ok(s) else None


def _items(value, cap: int) -> list:
    return value[:cap * 2] if isinstance(value, list) else []


# ---- one normalizer per type ----------------------------------------------------------------------
def _choices(a: dict, dropped: list[str], **_) -> dict | None:
    opts, seen = [], set()
    for o in _items(a.get("options"), MAX_OPTIONS):
        if isinstance(o, str):
            o = {"label": o}
        if not isinstance(o, dict):
            continue
        label = _text(o.get("label"), LABEL)
        if not label or label.lower() in seen:
            continue
        seen.add(label.lower())
        opt = {"label": label, "value": _text(o.get("value"), VALUE) or label}
        if oid := _id(o.get("id")):
            opt["id"] = oid
        opts.append(opt)
        if len(opts) == MAX_OPTIONS:
            break
    if not opts:
        dropped.append("choices: no usable option")
        return None
    out: dict = {"type": CHOICES, "options": opts}
    if prompt := _text(a.get("prompt"), PROMPT):
        out["prompt"] = prompt
    if bid := _id(a.get("id")):
        out["id"] = bid
    return out


def _button(b, url_ok, dropped: list[str]) -> dict | None:
    if not isinstance(b, dict):
        return None
    label = _text(b.get("label"), LABEL)
    if not label:
        return None
    if b.get("url") is not None:
        url = _url(b.get("url"), url_ok)
        if url is None:
            dropped.append(f"button '{label}': link not allowed")
            return None
        return {"label": label, "url": url}
    value = _text(b.get("value"), VALUE) or label
    return {"label": label, "value": value}


def _cards(a: dict, dropped: list[str], *, url_ok, **_) -> dict | None:
    items = []
    for it in _items(a.get("items"), MAX_CARDS):
        if not isinstance(it, dict):
            continue
        title = _text(it.get("title"), TITLE)
        if not title:
            dropped.append("cards: an item without a title")
            continue
        card: dict = {"title": title}
        for key, limit in (("subtitle", SUBTITLE), ("description", DESCRIPTION)):
            if v := _text(it.get(key), limit, multiline=key == "description"):
                card[key] = v
        if it.get("price") is not None:
            # Text, not a number: only the bot knows the currency and the wording ("from 120 ₾").
            if price := _text(it.get("price"), PRICE):
                card["price"] = price
            else:
                dropped.append(f"cards '{title}': price must be text, such as \"120 GEL\"")
        if it.get("url") is not None:
            page = _url(it.get("url"), url_ok)
            if page is None:
                dropped.append(f"cards '{title}': link not allowed")
            else:
                card["url"] = page
        if it.get("image_url") is not None:
            image = _url(it.get("image_url"), url_ok, https_only=True)
            if image is None:
                dropped.append(f"cards '{title}': image not allowed (https and an allowed host)")
            else:
                card["image_url"] = image
                if alt := _text(it.get("image_alt"), SUBTITLE):
                    card["image_alt"] = alt
        buttons = [btn for b in _items(it.get("buttons"), MAX_CARD_BUTTONS)
                   if (btn := _button(b, url_ok, dropped))][:MAX_CARD_BUTTONS]
        if buttons:
            card["buttons"] = buttons
        items.append(card)
        if len(items) == MAX_CARDS:
            break
    if not items:
        dropped.append("cards: no usable item")
        return None
    layout = a.get("layout") if a.get("layout") in LAYOUTS else "carousel"
    return {"type": CARDS, "layout": layout, "items": items}


def _links(a: dict, dropped: list[str], *, url_ok, **_) -> dict | None:
    links = []
    for lk in _items(a.get("links"), MAX_LINKS):
        if not isinstance(lk, dict):
            continue
        label, url = _text(lk.get("label"), LABEL), _url(lk.get("url"), url_ok)
        if label and url:
            links.append({"label": label, "url": url})
        else:
            dropped.append("links: a link without a label or not allowed")
        if len(links) == MAX_LINKS:
            break
    return {"type": LINKS, "links": links} if links else None


def _form(a: dict, dropped: list[str], **_) -> dict | None:
    fields, keys = [], set()
    for f in _items(a.get("fields"), MAX_FIELDS):
        if not isinstance(f, dict):
            continue
        key = f.get("key")
        label = _text(f.get("label"), FIELD_LABEL)
        ftype = str(f.get("type") or "text").lower()
        if not (isinstance(key, str) and _KEY_RE.fullmatch(key)) or key in keys or not label:
            dropped.append("form: a field without a valid key or label, or a repeated key")
            continue
        if ftype not in FIELD_TYPES:
            dropped.append(f"form: field '{key}' has an unknown type")
            continue
        field_: dict = {"key": key, "label": label, "type": ftype,
                        "required": f.get("required") is True}
        if ftype == "select":
            options = []
            for o in _items(f.get("options"), MAX_SELECT_OPTIONS):
                o = {"label": o} if isinstance(o, str) else o
                if not isinstance(o, dict):
                    continue
                ol = _text(o.get("label"), LABEL)
                if ol:
                    options.append({"label": ol, "value": _text(o.get("value"), VALUE) or ol})
                if len(options) == MAX_SELECT_OPTIONS:
                    break
            if not options:
                dropped.append(f"form: select '{key}' has no options")
                continue
            field_["options"] = options
        if ph := _text(f.get("placeholder"), PLACEHOLDER):
            field_["placeholder"] = ph
        ml = f.get("max_length")
        if isinstance(ml, int) and not isinstance(ml, bool) and 1 <= ml <= MAX_FIELD_LENGTH:
            field_["max_length"] = ml
        keys.add(key)
        fields.append(field_)
        if len(fields) == MAX_FIELDS:
            break
    if not fields:
        dropped.append("form: no usable field")
        return None
    out: dict = {"type": FORM, "fields": fields,
                 "submit_label": _text(a.get("submit_label"), SUBMIT) or "Send"}
    if title := _text(a.get("title"), TITLE):
        out["title"] = title
    if desc := _text(a.get("description"), DESCRIPTION, multiline=True):
        out["description"] = desc
    if bid := _id(a.get("id")):
        out["id"] = bid
    return out


_NORMALIZERS = {CHOICES: _choices, CARDS: _cards, LINKS: _links, FORM: _form}


def normalize(actions, *, enabled_types=DEFAULT_TYPES,
              handoff_actions=DEFAULT_HANDOFF_ACTIONS,
              url_ok: Callable[[str], bool] = lambda url: False) -> Rich:
    """The engine's `actions` → the blocks CQ will send. Never raises. See the module docstring."""
    rich = Rich()
    if not isinstance(actions, list):
        return rich
    enabled = {str(t).lower() for t in (enabled_types or ())}
    handoff = {str(t).lower() for t in (handoff_actions or ())}
    for a in actions[:MAX_ACTIONS]:
        if not isinstance(a, dict) or not isinstance(a.get("type"), str):
            rich.dropped.append("an action without a type")
            continue
        kind = a["type"].strip().lower()
        rich.seen.append(kind)
        if kind in handoff:
            continue                                  # a hand-over, not something to draw
        if kind not in TYPES:
            rich.dropped.append(f"{kind}: not a type CQ knows")
            continue
        if kind not in enabled:
            rich.dropped.append(f"{kind}: switched off for this workspace")
            continue
        if len(rich.blocks) >= MAX_BLOCKS:
            rich.dropped.append(f"{kind}: more than {MAX_BLOCKS} blocks")
            continue
        block = _NORMALIZERS[kind](a, rich.dropped, url_ok=url_ok)
        if block:
            rich.blocks.append(block)
    return rich


def fallback_text(blocks: list[dict], *, prices: bool = True) -> str:
    """Readable text for blocks, for the rare reply where the engine wrote no text at all.
    Language-neutral: only the engine's own words and links. `prices=False` leaves the cards'
    `price` out: what the commitment check reads (`chat_engine.reply_checks`)."""
    lines: list[str] = []
    for b in blocks or []:
        kind = b.get("type")
        if kind == CHOICES:
            if b.get("prompt"):
                lines.append(b["prompt"])
            lines.extend(f"• {o['label']}" for o in b.get("options", []))
        elif kind == CARDS:
            for c in b.get("items", []):
                head = [c["title"], c.get("subtitle"), c.get("price") if prices else None]
                lines.append(" — ".join(part for part in head if part))
                if c.get("url"):
                    lines.append(c["url"])
                lines.extend(f"{btn['label']}: {btn['url']}" for btn in c.get("buttons", [])
                             if btn.get("url"))
        elif kind == LINKS:
            lines.extend(f"{lk['label']}: {lk['url']}" for lk in b.get("links", []))
        elif kind == FORM:
            lines.append(b.get("title") or b.get("submit_label") or "")
            lines.extend(f"• {f['label']}" for f in b.get("fields", []))
    return "\n".join(line for line in lines if line).strip()
