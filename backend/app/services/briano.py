"""Briano Chat AI client: the REST + WebSocket transport, and nothing else.

Briano (briano.ai) is an insurer's customer-service agent with its own knowledge base. A
workspace whose answer engine is Briano (`chat_engines.engine = 'briano'`) has its public bot's
answers written by Briano instead of by CQ's retrieval and model; everything CQ does in front of
and behind the answer (off switches, escalation, disclosure, hand-over summary, output checks,
metering) stays in `chat.run_answer` / `chat_engine.py`. This module only speaks Briano's API.
Their reference is in the chat workspace, `docs/specs/briano/BRIANO-CHAT-API.md`.

The flow per customer message (Briano's own words: "send the next message only after the
previous answer arrives"):

    POST /{locale}/threads                    once per conversation -> data.id = thread_id
    POST /{locale}/threads/messages           {text, thread_id}     -> echoes the user message
    WS   /{locale}/threads/ws/{thread_id}?token=…                   -> one assistant message, close
    GET  /{locale}/threads/messages/{id}      history, used here only to recover an answer the
                                              socket did not deliver

Rules this module keeps, each because Briano's API makes it easy to get wrong:

* **The token never leaves in an error.** REST sends it in `Authorization`, but the WebSocket
  takes it in the QUERY STRING, so every exception text that could carry the URL is passed
  through `redact()` before it becomes a `BrianoError`, and no URL is ever put in a message.
* **Errors can arrive inside HTTP 200** (`errors` field), so every body is checked for one.
* **One clock.** Every call takes a timeout and `ask()` takes a monotonic deadline, so the whole
  exchange — post, socket, recovery read — fits inside the budget the caller chose (CQ Chat gives
  up on `/v1/chat/answer` at 45 s; Briano itself waits up to ~2 min).
* **Stable error codes.** `BrianoError.code` is a fixed word (`timeout`, `unauthorized`,
  `thread_gone`, …) that the caller turns into a hand-over reason; the message is for logs.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

log = logging.getLogger("cq")

# --- error codes (stable: they become hand-over reasons `engine_<code>`) -------------------------
TIMEOUT = "timeout"            # our deadline passed before an answer arrived
EXPIRED = "expired"            # Briano's own wait (~2 min) ran out: {"status": "expired"}
FAILED = "failed"              # Briano reported an error ({"errors": …}, a 400 or a 5xx)
UNAUTHORIZED = "unauthorized"  # 401: wrong token, or a provider that does not match it
BAD_LOCALE = "bad_locale"      # 404 "invalid locale"
THREAD_GONE = "thread_gone"    # 400 "thread do not have provider": unknown or expired thread
RATE_LIMITED = "rate_limited"  # 429
BAD_REQUEST = "bad_request"    # 422: we sent something Briano could not read
BAD_RESPONSE = "bad_response"  # a body that is not the JSON Briano documents
NETWORK = "network"            # could not reach Briano at all
WS_REJECTED = "ws_rejected"    # the WebSocket handshake was refused (token, thread or locale)
NO_ANSWER = "no_answer"        # the socket closed and the history holds no answer either

MAX_DETAIL_CHARS = 200
# Briano's wait is ~2 min; ours is the caller's. A single REST call never needs more than this.
REST_TIMEOUT_CAP_S = 15.0
# The recovery read after a socket that closed without an answer.
HISTORY_TIMEOUT_CAP_S = 5.0
WS_MAX_MESSAGE_BYTES = 1 << 20
# After a hand-over event, how long to wait for the assistant message that may follow it: short when
# the event brought its own closing words, longer when it did not (the bot is likely still writing).
EVENT_GRACE_S = 3.0
EVENT_NO_WORDS_GRACE_S = 10.0
# After the assistant message, how long to look for a hand-over event sent behind it. Briano closes
# the socket right after its message, which ends this at once; only a socket left open costs it.
AFTER_ANSWER_GRACE_S = 0.3
EVENT_NAME = "handover"

_TOKEN_QS = re.compile(r"(token=)[^&\s'\"<>]+", re.IGNORECASE)
_BEARER = re.compile(r"(bearer\s+)[^\s'\"<>]+", re.IGNORECASE)
_THREAD_GONE_TEXT = re.compile(r"thread\s+do(?:es)?\s+not\s+have\s+provider", re.IGNORECASE)


class BrianoError(Exception):
    """A Briano exchange that produced no answer. `code` is one of the constants above;
    `str(exc)` is already redacted and never contains a URL."""

    def __init__(self, code: str, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class BrianoConfig:
    base_url: str                      # REST base, no trailing slash
    ws_base_url: str                   # WebSocket base, no trailing slash
    token: str
    provider: str | None = None        # bound to the token by Briano; default "briano"
    search_type: str | None = None     # "vector_search" (Briano's default) | "assistant"
    thread_type: str | None = None     # "chat" (Briano's default) | "assistant"


@dataclass
class BrianoAnswer:
    text: str
    tool_calls: list = field(default_factory=list)
    via: str = "ws"                    # "ws" | "history" — how the answer reached us
    # Beside the text (docs/INTERACTIVE_MESSAGES.md): interactive items and the hand-over signal.
    # Briano's own reference does not document them; the messages carry both fields.
    actions: list = field(default_factory=list)
    skip_ai_answer: bool = False
    # The bot's hand-over event on the answer socket (docs/BOT_HANDOVER_GUIDE.md):
    # {"reason": str, "message": str, "goal": str, "summary": str} or None.
    handover: dict | None = None


def redact(text: str, token: str | None = None) -> str:
    """`text` with the token removed in every form it can appear: verbatim, URL-quoted, as a
    `token=` query parameter and after `Bearer`. Applied to every message this module raises."""
    out = str(text or "")
    if token:
        for form in {token, quote(token, safe=""), quote(token)}:
            if form:
                out = out.replace(form, "***")
    out = _TOKEN_QS.sub(r"\1***", out)
    return _BEARER.sub(r"\1***", out)


def _detail(payload, token: str) -> str:
    """Briano's own words for an error, clipped and redacted."""
    if isinstance(payload, dict):
        value = payload.get("errors") or payload.get("detail") or payload.get("message") or ""
    else:
        value = payload or ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, default=str)
    return redact(value, token)[:MAX_DETAIL_CHARS]


def parse_handover_event(payload) -> dict | None:
    """The documented hand-over frame `{"event": "handover", "reason"?, "message"?, "goal"?,
    "summary"?}` as those four bounded plain strings, else None. A `message` that is an object is
    the assistant message sharing the frame (`_read_frame` reads it), not closing words."""
    if not isinstance(payload, dict) or str(payload.get("event") or "").lower() != EVENT_NAME:
        return None
    def _s(key: str, limit: int) -> str:
        value = payload.get(key)
        return " ".join(value.split())[:limit] if isinstance(value, str) else ""
    msg = payload.get("message")
    return {"reason": _s("reason", 200) or "bot_handover",
            "message": msg.strip()[:2000] if isinstance(msg, str) else "",
            "goal": _s("goal", 200), "summary": _s("summary", 2000)}


def _with_event(answer: BrianoAnswer | None, event: dict | None) -> BrianoAnswer:
    answer = answer or BrianoAnswer(text="", via="ws")
    if event is not None:
        answer.handover = event
    return answer


def _event_of(raw) -> dict | None:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    try:
        return parse_handover_event(json.loads(raw))
    except (TypeError, ValueError):
        return None


def _actions(message: dict) -> list:
    """`message.actions` when it is a list (anything else is no actions)."""
    actions = message.get("actions")
    return actions if isinstance(actions, list) else []


def _content_text(message: dict) -> str:
    """`message.content` is an array of strings to be joined in order (a bare string is
    tolerated). Anything else in the array is skipped rather than stringified."""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(str(p) for p in content if isinstance(p, str) and p.strip()).strip()
    return ""


def _default_ws_connect(url: str, open_timeout: float):
    """The real WebSocket client (websockets >= 13, the asyncio implementation). Imported late so
    this module loads, and its tests run, without it. Its logger is quietened: at DEBUG it would
    print the handshake request line, which carries the token."""
    from websockets.asyncio.client import connect

    return connect(url, open_timeout=open_timeout, close_timeout=2, ping_interval=20,
                   max_size=WS_MAX_MESSAGE_BYTES, logger=_WS_LOG)


_WS_LOG = logging.getLogger("cq.briano.ws")
_WS_LOG.setLevel(logging.WARNING)


def _remaining(deadline: float) -> float:
    return deadline - time.monotonic()


class BrianoClient:
    """One workspace's Briano connection. Cheap to build; holds no connection between calls.

    `transport` (an httpx transport) and `ws_connect` (a callable `(url, open_timeout)` returning
    an async context manager with `recv()`) exist for tests; production passes neither.
    """

    def __init__(self, cfg: BrianoConfig, *, transport: httpx.AsyncBaseTransport | None = None,
                 ws_connect: Callable | None = None) -> None:
        self.cfg = cfg
        self._transport = transport
        self._ws_connect = ws_connect or _default_ws_connect

    # --- REST ------------------------------------------------------------------------------------
    def _rest_url(self, locale: str, path: str) -> str:
        return f"{self.cfg.base_url}/{quote(locale, safe='')}/{path}"

    async def _request(self, method: str, url: str, *, body: dict | None,
                       timeout: float) -> dict:
        """One REST call, over in `timeout` seconds IN TOTAL. httpx's own timeout is per phase
        (connect, write, each read), so a slow handshake followed by a slow body could take twice
        what is left; the outer `asyncio.timeout` is the real bound. No time left = no request:
        a message posted after the deadline would leave Briano answering nobody."""
        timeout = min(timeout, REST_TIMEOUT_CAP_S)
        if timeout <= 0:
            raise BrianoError(TIMEOUT, "No time left for a Briano request.")
        headers = {"Authorization": f"Bearer {self.cfg.token}", "Accept": "application/json"}
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(transport=self._transport, timeout=timeout,
                                             follow_redirects=False) as http:
                    resp = await http.request(method, url, json=body, headers=headers)
        except (TimeoutError, httpx.TimeoutException):
            raise BrianoError(TIMEOUT, "Briano did not respond in time.") from None
        except httpx.HTTPError as exc:
            # The exception text can name the URL (no token in a REST URL, but redact anyway).
            raise BrianoError(NETWORK, "Could not reach Briano: "
                              + redact(type(exc).__name__, self.cfg.token)) from None

        try:
            payload = resp.json()
        except ValueError:
            payload = None
        status = resp.status_code
        if status == 401:
            raise BrianoError(UNAUTHORIZED, "Briano refused the token or provider: "
                              + _detail(payload, self.cfg.token), status=status)
        if status == 404:
            raise BrianoError(BAD_LOCALE, "Briano does not accept this locale: "
                              + _detail(payload, self.cfg.token), status=status)
        if status == 422:
            raise BrianoError(BAD_REQUEST, "Briano could not read the request: "
                              + _detail(payload, self.cfg.token), status=status)
        if status == 429:
            raise BrianoError(RATE_LIMITED, "Briano rate limit reached.", status=status)
        if status == 400 or (200 <= status < 300 and isinstance(payload, dict)
                             and payload.get("errors")):
            detail = _detail(payload, self.cfg.token)
            code = THREAD_GONE if _THREAD_GONE_TEXT.search(detail) else FAILED
            raise BrianoError(code, f"Briano reported an error: {detail}", status=status)
        if status >= 500:
            raise BrianoError(FAILED, f"Briano server error (HTTP {status}).", status=status)
        if not 200 <= status < 300:
            raise BrianoError(FAILED, f"Unexpected Briano response (HTTP {status}).",
                              status=status)
        if not isinstance(payload, dict):
            raise BrianoError(BAD_RESPONSE, "Briano answered with something that is not JSON.",
                              status=status)
        return payload

    async def create_thread(self, locale: str, *, timeout: float,
                            metadata: dict | None = None) -> str:
        """POST /{locale}/threads -> the new thread id. `metadata` (the customer's own token,
        mapped by the workspace) goes as Briano's `metadata` object, unchanged."""
        body: dict = {}
        config = {k: v for k, v in (("search_type", self.cfg.search_type),
                                     ("type", self.cfg.thread_type)) if v}
        if config:
            body["config"] = config
        if self.cfg.provider:
            body["provider"] = self.cfg.provider
        if metadata:
            body["metadata"] = metadata
        payload = await self._request("POST", self._rest_url(locale, "threads"), body=body,
                                      timeout=timeout)
        data = payload.get("data")
        thread_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise BrianoError(BAD_RESPONSE, "Briano created a thread but returned no id.")
        return thread_id.strip()

    async def send_message(self, locale: str, thread_id: str, text: str, *,
                           timeout: float) -> None:
        """POST /{locale}/threads/messages. The response echoes the user message only."""
        await self._request("POST", self._rest_url(locale, "threads/messages"),
                            body={"text": text, "thread_id": thread_id}, timeout=timeout)

    async def history(self, locale: str, thread_id: str, *, timeout: float) -> list[dict]:
        payload = await self._request(
            "GET", self._rest_url(locale, f"threads/messages/{quote(thread_id, safe='')}"),
            body=None, timeout=timeout)
        messages = payload.get("messages")
        return [m for m in messages if isinstance(m, dict)] if isinstance(messages, list) else []

    # --- WebSocket -------------------------------------------------------------------------------
    def _ws_url(self, locale: str, thread_id: str) -> str:
        return (f"{self.cfg.ws_base_url}/{quote(locale, safe='')}/threads/ws/"
                f"{quote(thread_id, safe='')}?token={quote(self.cfg.token, safe='')}")

    async def receive_answer(self, locale: str, thread_id: str, *, timeout: float) -> BrianoAnswer:
        """Open the socket for the latest user message and wait for its one assistant message.

        Frames that are not a completed assistant message are ignored (Briano documents none, but
        a progress frame must not end the wait). `{"errors": …, "status": "expired" | "failed"}`
        ends it with that code.

        A hand-over event counts wherever it stands: before the assistant message, in the same
        frame, right behind it, or on its own. Once it has arrived nothing that goes wrong
        afterwards (an error frame, a close that times out) may lose it.
        """
        if timeout <= 0:
            raise BrianoError(TIMEOUT, "No time left to wait for Briano.")
        url = self._ws_url(locale, thread_id)
        connected = False
        answer: BrianoAnswer | None = None
        event: dict | None = None
        try:
            # The bound covers connecting, waiting AND closing; an answer already in hand is kept
            # even if the close handshake is what runs out of time or fails (see the excepts).
            async with asyncio.timeout(timeout):
                async with self._ws_connect(url, min(timeout, 10.0)) as ws:
                    connected = True
                    while answer is None:
                        try:
                            if event is None:
                                raw = await ws.recv()
                            else:
                                # A hand-over event came first: its assistant message, if any,
                                # follows. Without one the event stands on its own.
                                raw = await asyncio.wait_for(
                                    ws.recv(), EVENT_GRACE_S if event["message"]
                                    else EVENT_NO_WORDS_GRACE_S)
                        except asyncio.CancelledError:
                            raise
                        except Exception:  # noqa: BLE001 — any end of the socket is "closed"
                            if event is not None:
                                answer = BrianoAnswer(text="", via="ws")
                                break
                            raise BrianoError(NO_ANSWER,
                                              "Briano closed the socket without an answer.")
                        event = _event_of(raw) or event
                        try:
                            answer = self._read_frame(raw)
                        except BrianoError:
                            if event is None:
                                raise
                            answer = BrianoAnswer(text="", via="ws")
                    if event is None:
                        event = await self._event_behind(ws)
            return _with_event(answer, event)
        except TimeoutError:
            if answer is not None or event is not None:
                return _with_event(answer, event)
            raise BrianoError(TIMEOUT, "No answer from Briano in time.") from None
        except BrianoError:
            raise
        except Exception as exc:  # noqa: BLE001 — every library error is mapped, redacted
            if answer is not None or event is not None:
                return _with_event(answer, event)
            code = NO_ANSWER if connected else WS_REJECTED
            raise BrianoError(code, "Briano socket error: "
                              + redact(f"{type(exc).__name__}: {exc}", self.cfg.token)
                              [:MAX_DETAIL_CHARS]) from None

    async def _event_behind(self, ws) -> dict | None:
        """A hand-over event sent just after the assistant message, if there is one."""
        try:
            async with asyncio.timeout(AFTER_ANSWER_GRACE_S):
                while True:
                    got = _event_of(await ws.recv())
                    if got is not None:
                        return got
        except Exception:  # noqa: BLE001 — closed or silent: the answer stands as it is
            return None

    async def check_socket(self, locale: str, thread_id: str, *, timeout: float) -> None:
        """Open a thread's answer socket and close it again: the connection test's second half.

        Returning means the WebSocket address answered and Briano accepted the handshake with
        this token. No message was sent, so nothing is read: it does not prove an answer arrives.
        A close that fails or runs out of time after a successful handshake is not a failure.
        """
        if timeout <= 0:
            raise BrianoError(TIMEOUT, "No time left to open the Briano WebSocket.")
        url = self._ws_url(locale, thread_id)
        connected = False
        try:
            async with asyncio.timeout(timeout):
                async with self._ws_connect(url, min(timeout, 10.0)):
                    connected = True
        except TimeoutError:
            if not connected:
                raise BrianoError(TIMEOUT,
                                  "The Briano WebSocket did not open in time.") from None
        except Exception as exc:  # noqa: BLE001 — every library error is mapped, redacted
            if not connected:
                raise BrianoError(WS_REJECTED, "Briano socket error: "
                                  + redact(f"{type(exc).__name__}: {exc}", self.cfg.token)
                                  [:MAX_DETAIL_CHARS]) from None

    def _read_frame(self, raw) -> BrianoAnswer | None:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        if payload.get("errors"):
            status = str(payload.get("status") or "").lower()
            raise BrianoError(EXPIRED if status == "expired" else FAILED,
                              "Briano could not answer: " + _detail(payload, self.cfg.token))
        message = payload.get("message")
        if not isinstance(message, dict) or str(message.get("role") or "") != "assistant":
            return None
        status = str(payload.get("status") or message.get("status") or "").lower()
        if status != "completed":
            return None
        tool_calls = message.get("tool_calls")
        return BrianoAnswer(text=_content_text(message),
                            tool_calls=tool_calls if isinstance(tool_calls, list) else [],
                            actions=_actions(message),
                            skip_ai_answer=message.get("skip_ai_answer") is True,
                            via="ws")

    # --- one exchange ----------------------------------------------------------------------------
    async def ask(self, locale: str, thread_id: str, text: str, *,
                  deadline: float) -> BrianoAnswer:
        """Post one customer message and return Briano's answer, all before `deadline`
        (a `time.monotonic()` value).

        If the socket closes or is refused without an answer, the thread's history is read once:
        the answer may already be there (a socket opened after a fast answer finished, which
        Briano's documentation does not rule out). Our own timeout is NOT recovered that way —
        the budget is gone.
        """
        if _remaining(deadline) <= 0:
            raise BrianoError(TIMEOUT, "No time left to ask Briano.")
        await self.send_message(locale, thread_id, text, timeout=_remaining(deadline))
        try:
            return await self.receive_answer(locale, thread_id, timeout=_remaining(deadline))
        except BrianoError as exc:
            if exc.code not in (NO_ANSWER, WS_REJECTED) or _remaining(deadline) <= 0.5:
                raise
            first = exc
        try:
            messages = await self.history(
                locale, thread_id,
                timeout=min(HISTORY_TIMEOUT_CAP_S, _remaining(deadline)))
        except BrianoError:
            raise first from None
        answer = answer_after_last_user(messages, text)
        if answer is None:
            raise first
        return answer


def answer_after_last_user(messages: list[dict], text: str) -> BrianoAnswer | None:
    """The completed assistant reply that follows the thread's LAST user message, provided that
    message is the one we just sent.

    Every Briano message carries the same id (`chat_message`), so position is the only key. If
    the last user message is not ours (someone else wrote to the thread, or Briano merged it),
    nothing is returned: answering a customer with the reply to a different question is worse
    than handing them to a person.
    """
    last_user = None
    for i, m in enumerate(messages or []):
        if str(m.get("role") or "") == "user":
            last_user = i
    if last_user is None:
        return None
    if _squash(_content_text(messages[last_user])) != _squash(text):
        return None
    for m in messages[last_user + 1:]:
        if (str(m.get("role") or "") == "assistant"
                and str(m.get("status") or "completed").lower() == "completed"):
            body = _content_text(m)
            actions = _actions(m)
            if body or actions:
                tool_calls = m.get("tool_calls")
                return BrianoAnswer(text=body,
                                    tool_calls=tool_calls if isinstance(tool_calls, list) else [],
                                    actions=actions,
                                    skip_ai_answer=m.get("skip_ai_answer") is True,
                                    via="history")
    return None


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()
