# Prompt for the TBC Pay project: connect the operator page to CQ "Ask the KB"

Paste everything below the line into the Claude Code session of the TBC Pay project. It is
self-contained: that session does not need access to the CQ repository.

---

You are working in the TBC Pay project (Yii2, PHP). CommuniQ's AI service (CQ, a separate
system at https://ai.communiq.ge) has a new, live feature called **Ask the KB**. Build the TBC
Pay side of it. The CQ side is done and deployed; its developer session is called `v3-ai` —
send it a message (SendMessage, `to: "v3-ai"`) with questions, and when you are done.

## What it is for

An operator on TBC Pay's `/operator` page pastes a customer's question (from a chat, or one
they heard on a call) and gets, from TBC Pay's own knowledge base in CQ:

* **Reply** — text the operator copies to the customer or reads aloud on a call, in the
  question's language (mostly Georgian);
* **Operator steps** — what the operator must do or check (never sent to the customer);
* up to 3 **Sources** — which document and passage the answer came from.

It answers only from TBC Pay's knowledge base. If nothing matches it says so; it never guesses.

## Hard requirements (agreed with the owner)

1. **Do not break or slow the current `/operator` page.** Add the feature as a small,
   self-contained panel opened from one button; load its JS/CSS lazily (only when opened);
   no global CSS changes; no change to the page's existing behaviour, events or polling.
2. **Very fast.** Use the streaming mode (below) and relay it to the browser as it arrives:
   sources appear in under a second, the Reply grows word by word.
3. **The CQ key never reaches a browser.** The browser calls a TBC Pay endpoint; the TBC Pay
   SERVER calls CQ with the key.
4. **You decide where the credentials live** in this Yii2 project (the owner asked you to:
   you know how this project stores secrets). Two values: `baseUrl`
   (`https://ai.communiq.ge/api`) and `key` (secret). The key names TBC Pay's CQ workspace by
   itself — no workspace id is needed. The key must not be committed
   to git (e.g. a `*-local.php` params file or an environment variable — whatever this project
   already does for secrets). Tell `v3-ai` which file and param names you chose.
   The key itself is NOT in this message: the owner copies it from CQ (workspace page → Knowledge
   Base → Ask the KB → Generate / Regenerate key) into the place you choose.

## The CQ API

All requests: `POST`, JSON, headers

```
X-CQ-Key: <key>
Content-Type: application/json
```

(`X-CQ-Tenant` is optional for this key and should be left out. If it is sent, it must be TBC
Pay's own workspace id, or CQ answers 401.)

### Ask: `POST {baseUrl}/v1/ask`

```json
{
  "question": "როგორ მივიღო ქვითარი ტერმინალით გადახდაზე?",
  "history": [{"question": "previous question", "reply": "previous Reply"}],
  "operator_ref": "1042",
  "stream": true
}
```

* `question`: required, 1–4000 characters.
* `history`: optional, the last exchanges of this operator's panel, oldest first (CQ uses the
  last 3). CQ stores no conversation: keep it in the browser panel, clear it when the panel is
  closed.
* `operator_ref`: the operator's id in TBC Pay (an id, never a name). CQ hashes it; it is used
  for usage per operator and a 20-questions-a-minute limit per operator.
* `stream`: default `true`.

**Streaming response** (`text/event-stream`, Server-Sent Events), always in this order:

```
event: sources
data: {"sources":[{"n":1,"document_id":"…","title":"…","snippet":"…"}],"masked":0}

event: reply
data: {"delta":"ქვითარს "}          ← zero or more; append them

event: done
data: {"id":"<question id>","outcome":"answered","reply":"…","steps":["…"],
       "sources_used":[1],"language":"ka","conflict_note":"","latency_ms":2840}
```

* Show `sources` at once. Append each `reply.delta`. `done` is authoritative: replace the
  streamed text with `done.reply`, then show `done.steps`. `done` is always the last event.
* Relay it from the Yii2 server to the browser **without buffering** (disable output
  buffering for that action, flush after each chunk; if nginx/Apache sits in front of TBC Pay,
  make sure it does not buffer this response: `X-Accel-Buffering: no` / `proxy_buffering off`).
  A read timeout of about 60 seconds is enough.
* `stream: false` returns the `done` object plus `sources` as one JSON — a fallback only.

`outcome` values and what to show:

| outcome | show |
|---|---|
| `answered` | Reply with a **Copy** button, steps, sources |
| `not_found` | "Not found in the knowledge base" + the sources, if any |
| `conflict` | no Reply; show `steps` and `conflict_note` (two documents disagree — ask a supervisor) |
| `truncated` | the Reply so far, marked as cut off |
| `passages` | the workspace switched its AI summary off (`done.summary` is `false`): no Reply, no steps — show `sources[].text` (the found passages, up to 5) instead; nothing to Copy as a Reply |
| `error` | "Try again" (`reason`: `llm_error` / `llm_busy`) |

### Feedback: `POST {baseUrl}/v1/ask/{id}/feedback`

`{"vote": 1}` 👍, `{"vote": -1}` 👎, `{"vote": 0}` clears, `{"copied": true}` when the operator
presses Copy. `{id}` is `done.id`.

### Errors

`{"detail": "<sentence>", "code": "<code>"}`

| status | code | meaning |
|---|---|---|
| 401 | — | wrong/missing key, or Ask the KB switched off for TBC Pay |
| 422 | — | invalid body |
| 429 | `rate_limited_workspace` | over 60 questions a minute for TBC Pay |
| 429 | `rate_limited_operator` | over 20 a minute for one operator |
| 429 | `llm_busy` | (non-stream) AI busy — retry in a few seconds |

Never show the key or CQ's raw error body to the operator; log server-side, show a short
message.

## What to build (suggested)

1. A server-side action (e.g. `OperatorKbController::actionAsk` / `actionFeedback`), behind
   the same login/permission as `/operator`, that takes `{question, history}` from the
   browser, adds `operator_ref` from the logged-in operator, calls CQ, and streams the events
   through unchanged. CSRF as the project already does it.
2. The panel on `/operator`: a button ("Ask the KB" / "ჰკითხე ცოდნის ბაზას"), a textarea
   (paste), Ask (Ctrl+Enter), then sources → the growing Reply → steps; Copy on the Reply
   (sends `copied`), 👍/👎 (sends `vote`); the last 3 exchanges sent back as `history`; closing
   clears it. Georgian UI text (and the project's other languages if it has them).
3. Read the streamed response with `fetch()` + a `ReadableStream` reader (EventSource cannot
   POST).
4. Tests for the server action (CQ mocked), including: no key in any response, 401/429
   mapped to a short message, the stream relayed piece by piece.

## Before you start

Look at how `/operator` is built and where a panel fits without disturbing it, and how this
project stores secrets. Then send `v3-ai` a short plan: where the panel goes, which file and
param names hold the three values, and how the server relays the stream. Ask the owner (Nika —
short, plain sentences, numbered steps) anything that is a product decision.
