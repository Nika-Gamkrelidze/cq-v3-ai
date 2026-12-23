"""Another answer engine for a workspace's public bot — today Briano — one exchange per message.

`chat.run_answer` calls `answer()` AFTER CQ's own front steps (kill switch, the workspace's
autopilot switch, "get me a human" escalation) and in place of retrieval, triage and CQ's answer
model. What comes back is a plain `EngineResult`; the caller builds the envelope, appends the AI
disclosure, and applies the output checks with the helpers at the bottom of this module. So the
safety rules that make CQ's bot safe to put in front of the public apply to the other engine too,
and CQ Chat cannot tell the two apart (the contract, `docs/CHAT_INTEGRATION.md`, is unchanged).

Rules kept here:

* **Never the shared model semaphore.** A Briano wait is up to `timeout_s` of mostly idle time; it
  does not go through `llm.py`, whose 8-slot admission would let one slow insurer block every
  other workspace's AI calls.
* **One clock.** `timeout_s` (default 35 s, at most 40) covers the wait for an earlier message of
  the same conversation, the post, the socket and the recovery read. CQ Chat gives up on
  `/v1/chat/answer` at 45 s; an engine failure is reported as a result, never raised, so the
  caller answers 200 with a hand-over instead of a timeout or a 5xx (either of which would open
  CQ Chat's circuit for the workspace and stop the operators' drafts as well).
* **One message at a time per conversation.** Briano: "send the next message only after the
  previous answer arrives"; messages within ~5 s may be merged. An in-process lock per
  conversation serialises them — correct because the API runs ONE uvicorn worker (the same
  constraint as `routers/chat._INFLIGHT`).
* **Threads.** One Briano thread per conversation, stored in the conversation's metadata, renewed
  after `thread_ttl_hours` and once on "thread do not have provider". A renewed thread starts
  without the earlier messages; that is Briano's retention, not ours.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import briano, chat_engine_store, chat_metadata, chat_safety, llm, rich_reply

log = logging.getLogger("cq")

# Failure codes beyond briano.py's own (all become hand-over reasons `engine_<code>`).
BUSY = "busy"          # an earlier message of this conversation held the engine past our deadline
CONFIG = "config"      # the workspace's engine is incomplete or its token cannot be read
ERROR = "error"        # anything else (a storage failure, an unexpected exception)

TEST_TIMEOUT_S = 10.0


@dataclass
class EngineResult:
    ok: bool
    text: str = ""
    code: str | None = None
    message: str = ""
    tool_calls: list = field(default_factory=list)
    via: str | None = None
    latency_ms: int = 0
    new_thread: bool = False
    # Interactive items and the flag that came with the text (docs/INTERACTIVE_MESSAGES.md).
    actions: list = field(default_factory=list)
    skip_ai_answer: bool = False
    handover: dict | None = None        # the bot's hand-over event (briano.parse_handover_event)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def path_locale(settings: dict, locale: str | None) -> str:
    """The `{locale}` path segment for a CQ locale: `locale_map`, else `default_locale`."""
    loc = str(locale or "").strip().lower()[:2]
    mapping = settings.get("locale_map") or {}
    return str(mapping.get(loc) or settings.get("default_locale") or "en")


def _briano_client(engine: dict) -> briano.BrianoClient:
    s = engine.get("settings") or {}
    return briano.BrianoClient(briano.BrianoConfig(
        base_url=str(engine.get("base_url") or "").rstrip("/"),
        ws_base_url=str(engine.get("ws_base_url") or "").rstrip("/"),
        token=str(engine.get("token") or ""),
        provider=engine.get("provider") or None,
        search_type=s.get("search_type") or None,
        thread_type=s.get("thread_type") or None))


# Replaced in tests; production builds a real client per exchange (it holds no connection).
client_factory: Callable[[dict], briano.BrianoClient] = _briano_client


# --- one message at a time per conversation --------------------------------------------------------
# key -> [lock, users]; an entry lives only while someone holds or waits for it.
_LOCKS: dict[tuple[str, str], list] = {}
# key -> {} or {"event": …}, only while a message of that conversation is WITH the engine: where a
# hand-over that comes in over HTTP in the meantime is left (`note_handover`).
_ANSWERING: dict[tuple[str, str], dict] = {}


def note_handover(client_id: str, conversation_id: str, event: dict) -> bool:
    """Attach `event` to the answer being written for this conversation; False when none is.

    An agent that calls CQ's `POST /v1/chat/events` as a tool does so in the middle of its own
    answer. Passed on to Swift Chat at that moment, the chat would leave the bot and the reply on
    its way would be thrown away there. Kept here it leaves WITH the reply, exactly like the event
    on the socket, and needs no callback address. In-process on purpose: the API runs one uvicorn
    worker (the same constraint as `_LOCKS`)."""
    box = _ANSWERING.get((str(client_id), str(conversation_id)))
    if box is None:
        return False
    box["event"] = event
    return True


@contextlib.asynccontextmanager
async def _one_at_a_time(key: tuple[str, str], timeout: float):
    entry = _LOCKS.get(key)
    if entry is None:
        entry = _LOCKS[key] = [asyncio.Lock(), 0]
    entry[1] += 1
    try:
        try:
            await asyncio.wait_for(entry[0].acquire(), timeout=max(0.01, timeout))
        except TimeoutError:
            raise briano.BrianoError(
                BUSY, "An earlier message of this conversation is still with the engine.") from None
        box = _ANSWERING[key] = {}
        try:
            yield box
        finally:
            _ANSWERING.pop(key, None)
            entry[0].release()
    finally:
        entry[1] -= 1
        if entry[1] <= 0 and _LOCKS.get(key) is entry:
            _LOCKS.pop(key, None)


def _thread_usable(thread: dict | None, engine: dict, now: datetime) -> bool:
    if not thread or thread.get("name") != engine.get("name") or not thread.get("thread_id"):
        return False
    at = thread.get("thread_at")
    if at is None:
        return False
    ttl = float((engine.get("settings") or {}).get("thread_ttl_hours") or 23)
    return now - at < timedelta(hours=ttl)


async def _new_thread(client: briano.BrianoClient, engine: dict, client_id: str,
                      conversation_id: str, locale: str, deadline: float, *,
                      metadata: dict | None = None, meta: str = "") -> tuple[str, str]:
    """Create and record a thread; returns (thread_id, locale used). A locale Briano refuses is
    retried once with `default_locale`. `metadata` is what Briano gets at creation (the
    customer's mapped values); `meta` is its fingerprint, stored so a change retires the thread."""
    settings = engine.get("settings") or {}
    try:
        thread_id = await client.create_thread(locale, timeout=deadline - time.monotonic(),
                                               metadata=metadata)
    except briano.BrianoError as exc:
        fallback = str(settings.get("default_locale") or "en")
        if exc.code != briano.BAD_LOCALE or fallback == locale:
            raise
        log.warning("engine %s refused locale %r for client=%s; using %r",
                    engine.get("name"), locale, client_id, fallback)
        locale = fallback
        thread_id = await client.create_thread(locale, timeout=deadline - time.monotonic(),
                                               metadata=metadata)
    try:
        await chat_engine_store.save_thread(client_id, conversation_id, name=engine["name"],
                                            thread_id=thread_id, locale=locale, meta=meta)
    except Exception as exc:  # noqa: BLE001 — the answer still works; the next message re-creates
        log.warning("could not store engine thread conversation=%s: %s", conversation_id, exc)
    return thread_id, locale


async def answer(engine: dict, *, client_id: str, conversation_id: str, text: str,
                 locale: str | None, integration_id: str | None = None,
                 turn_id: str | None = None, suggest_ref: str | None = None,
                 metadata: dict | None = None) -> EngineResult:
    """One customer message through the workspace's engine. Never raises.

    `metadata` is the customer's current custom parameters as the website passed them (None =
    none). The workspace's `metadata_map` picks what goes to Briano when a thread is created; a
    thread created for other values is retired and a new one opened, so a person who logs in
    or out mid-chat never talks on the previous identity's thread.

    After a failure the conversation is marked as served by the engine (the curation miner's
    signal), and — unless the failure proves the message never reached Briano — its thread is
    retired, so a late answer to this message cannot arrive on the next message's socket.
    """
    started = time.monotonic()
    settings = engine.get("settings") or {}
    deadline = started + float(settings.get("timeout_s") or 35)

    if engine.get("error") or engine.get("name") != chat_engine_store.ENGINE_BRIANO:
        result = EngineResult(False, code=CONFIG,
                              message=f"engine configuration: {engine.get('error') or 'unknown'}")
        await _mark(engine, client_id, conversation_id, result)
        return result

    client = client_factory(engine)
    token = str(engine.get("token") or "")
    sent = chat_metadata.briano_payload(metadata, settings.get("metadata_map"))
    fp = chat_metadata.fingerprint(sent)
    hidden = chat_metadata.secrets_of(sent)

    def _scrub(text: str) -> str:
        text = briano.redact(text, token)
        for s in hidden:
            text = text.replace(s, "***")
        return text
    result: EngineResult
    called = False
    noted: dict = {}
    try:
        async with _one_at_a_time((str(client_id), str(conversation_id)),
                                  deadline - time.monotonic()) as noted:
            called = True
            thread = await chat_engine_store.get_thread(client_id, conversation_id)
            new = False
            if _thread_usable(thread, engine, _now()) and str(thread.get("meta") or "") == fp:
                thread_id = thread["thread_id"]
                loc = str(thread.get("locale") or path_locale(settings, locale))
            else:
                names = chat_metadata.unmapped_names(metadata, settings.get("metadata_map"))
                if names:
                    # Otherwise invisible: Briano answers, but does not know who is writing.
                    log.warning("briano thread without the user's token: client=%s "
                                "conversation=%s the website passed %r, the workspace sends %r",
                                client_id, conversation_id, names,
                                sorted((settings.get("metadata_map") or {}).values()))
                thread_id, loc = await _new_thread(client, engine, client_id, conversation_id,
                                                   path_locale(settings, locale), deadline,
                                                   metadata=sent, meta=fp)
                new = True
            try:
                got = await client.ask(loc, thread_id, text, deadline=deadline)
            except briano.BrianoError as exc:
                if exc.code != briano.THREAD_GONE or new:
                    raise
                log.info("engine thread gone; starting a new one conversation=%s",
                         conversation_id)
                thread_id, loc = await _new_thread(client, engine, client_id, conversation_id,
                                                   loc, deadline, metadata=sent, meta=fp)
                new = True
                got = await client.ask(loc, thread_id, text, deadline=deadline)
        result = EngineResult(True, text=got.text, tool_calls=got.tool_calls, via=got.via,
                              new_thread=new, actions=got.actions,
                              skip_ai_answer=got.skip_ai_answer,
                              handover=got.handover)
    except briano.BrianoError as exc:
        result = EngineResult(False, code=exc.code, message=_scrub(str(exc)))
        called = called and exc.code != BUSY
    except Exception as exc:  # noqa: BLE001 — see the docstring: an engine failure is a result
        result = EngineResult(False, code=ERROR, message=_scrub(
            f"{type(exc).__name__}: {exc}")[:briano.MAX_DETAIL_CHARS])
    result.latency_ms = int((time.monotonic() - started) * 1000)

    if called:
        llm.record_usage(
            feature="autopilot", client_id=client_id,
            model=str(settings.get("model_label") or engine.get("name")), capability="llm",
            latency_ms=result.latency_ms, ok=result.ok,
            characters=len(result.text) if result.ok else None,
            provider=str(engine.get("name")), integration_id=integration_id,
            conversation_id=conversation_id, turn_id=turn_id, suggest_ref=suggest_ref)
    if not result.ok:
        await _mark(engine, client_id, conversation_id, result)
    event = noted.get("event")
    if event and not result.handover:
        if not result.ok:
            # It asked for a person and then failed to finish its answer: that is a hand-over with
            # the event's own words, not an engine failure.
            log.info("engine %s asked for a person, then failed (%s) conversation=%s",
                     engine.get("name"), result.code, conversation_id)
            result.ok, result.code, result.message = True, None, ""
        result.handover = event
    return result


# Failures that prove Briano never took the message (it refused the request, or we never sent
# one): the thread has no pending answer and can be kept. Anything else — our timeout, a socket
# that closed, Briano's own error after the post — may leave an answer in flight.
_NOT_POSTED = frozenset({briano.UNAUTHORIZED, briano.BAD_LOCALE, briano.BAD_REQUEST,
                         briano.RATE_LIMITED, BUSY, CONFIG})


async def _mark(engine: dict, client_id: str, conversation_id: str,
                result: EngineResult) -> None:
    try:
        await chat_engine_store.mark_engine(
            client_id, conversation_id, name=str(engine.get("name") or "engine"),
            drop_thread=result.code not in _NOT_POSTED)
    except Exception as exc:  # noqa: BLE001 — bookkeeping must not replace the hand-over
        log.warning("could not mark engine conversation=%s: %s", conversation_id, exc)


async def test_connection(engine: dict | None) -> dict:
    """Create one thread with the stored settings, then open its answer socket — proves both
    URLs, the token, provider and locale without sending a customer message.
    `{"ok": bool, "step"?, "code"?, "detail"?, "latency_ms"}`; `step` says which half failed:
    "rest" or "websocket"."""
    started = time.monotonic()
    if not engine:
        return {"ok": False, "code": CONFIG, "detail": "No Briano engine is configured.",
                "latency_ms": 0}
    if engine.get("error"):
        return {"ok": False, "code": CONFIG,
                "detail": {"incomplete": "The REST URL, WebSocket URL or token is missing.",
                           "token_unreadable": "The stored token cannot be decrypted with this "
                                               "server's SECRETS_KEY."}.get(engine["error"],
                                                                            engine["error"]),
                "latency_ms": 0}
    client = client_factory(engine)
    settings = engine.get("settings") or {}
    locale = str(settings.get("default_locale") or "en")
    step = "rest"
    try:
        thread_id = await client.create_thread(locale, timeout=TEST_TIMEOUT_S)
        step = "websocket"
        await client.check_socket(locale, thread_id, timeout=TEST_TIMEOUT_S)
    except briano.BrianoError as exc:
        return {"ok": False, "step": step, "code": exc.code, "detail": str(exc),
                "latency_ms": int((time.monotonic() - started) * 1000)}
    return {"ok": True, "latency_ms": int((time.monotonic() - started) * 1000)}


# --- output checks on the engine's reply (pure) ---------------------------------------------------
_MD_IMAGE_RE = re.compile(r"!\[[^\]\n]*\]\((?:[^)\n]*)\)")
_MD_LINK_RE = re.compile(r"\[([^\]\n]*)\]\(([^)\s\n]*)[^)\n]*\)")
_URL_RE = re.compile(r"https?://[^\s<>()\[\]]+|www\.[^\s<>()\[\]]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}'\""


def _allowed(url: str, hosts: list[str], any_host: bool = False) -> bool:
    """True when `url` may reach the customer: a plain http(s) address with no credentials, on
    one of `hosts` (or a subdomain) — or on any real host when `any_host`. A javascript:, data:
    or mailto: target never passes, whatever the setting."""
    if not hosts and not any_host:
        return False
    if any_host and not re.match(r"(?i)(?:https?://|www\.)", url):
        return False
    candidate = url if re.match(r"(?i)https?://", url) else f"https://{url}"
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https") or parts.username or parts.password:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if any_host:
        return "." in host
    return any(host == h or host.endswith("." + h) for h in hosts)


def _links(text: str, hosts: list[str], any_host: bool = False) -> str:
    """Markdown images removed; markdown links unwrapped to their anchor, with the URL kept in
    brackets only for an allowed host; bare URLs kept only for an allowed host. With no host
    listed (and `any_host` off) this is CQ's own rule for a reply written without passages:
    every URL goes."""
    out = _MD_IMAGE_RE.sub("", text)

    def _md(m: re.Match) -> str:
        anchor, url = m.group(1).strip(), m.group(2).strip()
        if url and _allowed(url, hosts, any_host):
            return f"{anchor} ({url})" if anchor and anchor != url else url
        return anchor

    out = _MD_LINK_RE.sub(_md, out)

    def _bare(m: re.Match) -> str:
        raw = m.group(0)
        url = raw.rstrip(_TRAILING)
        tail = raw[len(url):]
        return (url if _allowed(url, hosts, any_host) else "") + tail

    out = _URL_RE.sub(_bare, out)
    out = re.sub(r"\(\s*\)", "", out)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def clean_reply(text: str, *, allowed_hosts: list[str], max_chars: int,
                allow_all_links: bool = False) -> str:
    """The engine's text, made fit for a customer channel the way CQ's own answers are:
    links per the allowlist (or every http(s) link with `allow_all_links`), length enforced,
    and any `[n]` marker removed (there is no CQ passage for it to cite)."""
    text = _links(text or "", list(allowed_hosts or []), bool(allow_all_links))
    text = chat_safety.enforce_length(text, max_chars)
    text, _ = chat_safety.resolve_citations(text, [])
    return text.strip()


def commitment_labels(text: str) -> list[str]:
    """Every commitment kind in `text` (money, percentage, …, assurance), in pattern order.
    No passages: CQ never saw what the engine read, so nothing here is "backed"."""
    return [label for label, pattern in chat_safety.COMMITMENT_PATTERNS
            if pattern.search(text or "")]


def tool_names(tool_calls) -> list[str]:
    """The names of the tools in an engine reply's `tool_calls`, lower case."""
    names: list[str] = []
    for call in tool_calls or []:
        if isinstance(call, str):
            names.append(call)
        elif isinstance(call, dict):
            fn = call.get("function")
            name = call.get("name") or (fn.get("name") if isinstance(fn, dict) else None)
            if isinstance(name, str):
                names.append(name)
    return [n.strip().lower() for n in names if n.strip()]


def handoff_signal(text: str, tool_calls, settings: dict, actions=None,
                   skip_ai_answer: bool = False, handover: dict | None = None) -> str | None:
    """'phrase' | 'tool' | 'action' | 'skip' when the engine's reply says a person should take
    over, else None. An `action` is an item of the reply's `actions` whose type the workspace
    lists in `handoff_actions` (default `handoff`, docs/INTERACTIVE_MESSAGES.md); `skip` is the
    flag `skip_ai_answer: true`, honoured only when the workspace set `handoff_on_skip`. The
    workspace also lists the phrases and tool names that mean it, for an engine that has no
    such field."""
    if handover:
        return "event"          # the bot's own hand-over event: always honoured
    low = (text or "").lower()
    for phrase in settings.get("handoff_phrases") or []:
        if phrase and phrase.lower() in low:
            return "phrase"
    wanted = {str(t).strip().lower() for t in settings.get("handoff_tools") or [] if str(t).strip()}
    if wanted and wanted.intersection(tool_names(tool_calls)):
        return "tool"
    kinds = {str(k).strip().lower() for k in (settings.get("handoff_actions")
                                              or rich_reply.DEFAULT_HANDOFF_ACTIONS)}
    for a in actions or []:
        if isinstance(a, dict) and str(a.get("type") or "").strip().lower() in kinds:
            return "action"
    if skip_ai_answer and settings.get("handoff_on_skip"):
        return "skip"
    return None


def engine_decides(settings: dict | None) -> bool:
    """True when only the engine hands a chat to a person (`handoff_mode: engine`)."""
    return str((settings or {}).get("handoff_mode") or "cq") == "engine"


@dataclass
class ReplyVerdict:
    """What CQ does with one engine reply: the text that goes out (before the disclosure line),
    whether it counts as answered, and the hand-over reason (None = the bot keeps the chat)."""
    text: str
    answered: bool
    hand_reason: str | None
    empty: bool = False
    # `reply.rich` ({"version": 1, "blocks": [...]}) or None; `dropped` says why something the
    # engine sent was not passed on, `seen` the types it sent (the operator's test chat shows both).
    rich: dict | None = None
    dropped: list = field(default_factory=list)
    seen: list = field(default_factory=list)


def reply_checks(raw: str, tool_calls, settings: dict, *, max_chars: int,
                 notice: str, actions=None, skip_ai_answer: bool = False,
                 handover: dict | None = None) -> ReplyVerdict:
    """CQ's checks on an engine reply — links, length, hand-over phrases/tools, commitments under
    the workspace's `commitment_policy` (an assurance hands off under every policy). The ONE
    place the rule lives: the public bot (`chat._engine_answer`) and the operator's test chat
    (`chat.preview_engine`) both call it, so the test shows what a customer would get."""
    hosts = list(settings.get("allowed_url_hosts") or [])
    any_link = bool(settings.get("allow_all_links"))
    if handover and not (raw or "").strip():
        raw = str(handover.get("message") or "")     # the bot's closing words to the customer
    rich = rich_reply.normalize(
        actions, enabled_types=settings.get("rich_types", rich_reply.DEFAULT_TYPES),
        handoff_actions=settings.get("handoff_actions", rich_reply.DEFAULT_HANDOFF_ACTIONS),
        url_ok=lambda url: _allowed(url, hosts, any_link))
    text = clean_reply(raw, allowed_hosts=hosts, max_chars=max_chars, allow_all_links=any_link)
    # What the commitment rule reads: the engine's sentences. A product card's `price` is a list
    # price, not a promise, and must not hand a customer over whether or not the engine wrote a
    # sentence beside the cards.
    promised = text
    if not text and rich.blocks:
        promised = rich_reply.fallback_text(rich.blocks, prices=False)
        # The engine sent only items: say them in words so every client has something to show.
        text = clean_reply(rich_reply.fallback_text(rich.blocks), allowed_hosts=hosts,
                           max_chars=max_chars, allow_all_links=any_link)
    signal = handoff_signal(text, tool_calls, settings, actions, skip_ai_answer, handover)
    if not text:
        # Nothing to say: a person takes over when the engine asked for one, else it is a failure.
        return ReplyVerdict(notice, False,
                            f"engine_handoff:{signal}" if signal else "engine_empty",
                            empty=not signal, dropped=rich.dropped, seen=rich.seen)
    hand_reason = None
    answered = True
    if signal:
        hand_reason = f"engine_handoff:{signal}"
    if engine_decides(settings):
        # The insurer's own agent decides when a person takes over: CQ's figure and promise
        # rules do not hand over (nor withhold) — only the engine's own signals.
        return ReplyVerdict(text, answered, hand_reason, rich=rich.payload(),
                            dropped=rich.dropped, seen=rich.seen)
    labels = commitment_labels(promised)
    policy = str(settings.get("commitment_policy") or "handoff")
    flagged = ([lb for lb in labels if lb in chat_safety.NEVER_FROM_KB]
               if policy == "allow" else labels)
    if flagged:
        hand_reason = hand_reason or f"commitment:{flagged[0]}"
        if policy == "withhold":
            text, answered = notice, False
    return ReplyVerdict(text, answered, hand_reason, rich=rich.payload() if answered else None,
                        dropped=rich.dropped, seen=rich.seen)


# --- the operator's test chat (no customer, no stored conversation) --------------------------------
async def try_answer(engine: dict, *, thread_id: str | None, text: str,
                     locale: str | None) -> tuple[EngineResult, str | None]:
    """One message to the engine for the BOT tab's test chat, with the same clock and thread
    rules as `answer` — but the thread lives in the operator's browser (returned, sent back),
    nothing is written to the conversation tables and no usage row is recorded. Never raises.
    Returns (result, thread_id to send with the next message)."""
    started = time.monotonic()
    settings = engine.get("settings") or {}
    deadline = started + float(settings.get("timeout_s") or 35)
    if engine.get("error") or engine.get("name") != chat_engine_store.ENGINE_BRIANO:
        return EngineResult(False, code=CONFIG, message=f"engine configuration: "
                            f"{engine.get('error') or 'unknown'}"), thread_id
    client = client_factory(engine)
    token = str(engine.get("token") or "")
    loc = path_locale(settings, locale)
    new = False
    try:
        if not thread_id:
            thread_id = await client.create_thread(loc, timeout=deadline - time.monotonic())
            new = True
        try:
            got = await client.ask(loc, thread_id, text, deadline=deadline)
        except briano.BrianoError as exc:
            if exc.code != briano.THREAD_GONE or new:
                raise
            thread_id = await client.create_thread(loc, timeout=deadline - time.monotonic())
            new = True
            got = await client.ask(loc, thread_id, text, deadline=deadline)
        result = EngineResult(True, text=got.text, tool_calls=got.tool_calls, via=got.via,
                              new_thread=new, actions=got.actions,
                              skip_ai_answer=got.skip_ai_answer,
                              handover=got.handover)
    except briano.BrianoError as exc:
        result = EngineResult(False, code=exc.code, message=briano.redact(str(exc), token))
        if exc.code not in _NOT_POSTED:
            thread_id = None     # an answer may still be in flight: start clean next time
    except Exception as exc:  # noqa: BLE001 — a failed test is a result, not a 500
        result = EngineResult(False, code=ERROR, message=briano.redact(
            f"{type(exc).__name__}: {exc}", token)[:briano.MAX_DETAIL_CHARS])
        thread_id = None
    result.latency_ms = int((time.monotonic() - started) * 1000)
    return result, thread_id
