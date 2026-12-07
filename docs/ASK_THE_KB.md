# Ask the KB — integration contract

For the team (or Claude Code session) adding Ask the KB to a contact-centre application, e.g.
TBC Pay's `/operator` page. Words as in `GLOSSARY.md`.

An **operator** pastes a customer's question (or writes their own) and gets, from the
workspace's knowledge base:

* a **Reply** — text to paste into the chat or read aloud on a call, in the question's language;
* **Operator steps** — what the operator must do or check (never sent to the customer);
* up to 3 **Sources** — the document and passage the answer came from.

CQ answers only from the knowledge base. Nothing found → "not found", and no AI cost.

The **Reply** and the **Operator steps** are the *AI summary*. The workspace owner can switch it
off (KB tab → Ask the KB → AI summary). Then no AI is called and the operator gets only the found
passages — see §2.4. `done.summary` tells which one you got.

## 1. Who calls CQ

Your **server** calls CQ. The operator's browser talks only to your server. The CQ key must never
reach a browser.

```
operator's browser ──► your server ──► https://ai.communiq.ge/api/v1/ask
                   ◄── (relay the stream) ◄──
```

Credential: the workspace's **Ask the KB key** — a chat connection whose only permission is
`kb:ask` and whose only workspace is this one. The CQ superadmin generates it on the workspace's
page (**AI Services → Knowledge Base → Ask the KB → Generate key**). The key is shown once,
together with the base URL; CQ keeps only its hash. **Two values are all your server needs: the
base URL and the key.** The key names its workspace by itself.

* **Regenerate key** makes a new key; the old one keeps working for **24 hours**, so the
  contact-centre server's settings can be updated without downtime.
* **Stop the old key now** revokes every key but the newest (for a leaked key).
* Where the contact-centre system keeps the two values (for a Yii2 project: which params
  file) is decided on its side; never in committed code, never in a browser.

Every request carries:

| Header | Value |
|---|---|
| `X-CQ-Key` | `cqi_<key_id>.<secret>` |
| `Content-Type` | `application/json` |
| `X-CQ-Tenant` | *optional.* The workspace's CQ id (lower-case uuid). Leave it out. If you send it, it must be the key's own workspace, or the request is refused (401). |

Why the header exists at all: the same kind of key also serves the CQ Chat bot, where ONE key works
for many workspaces and every request must say which. An Ask the KB key has exactly one workspace,
so CQ reads it from the key (since 2026-12-02). If the CQ superadmin ever grants the key a second
workspace, requests without `X-CQ-Tenant` start failing with 401 — then send it.

Removing `kb:ask` from the connection switches Ask the KB off (401). The public bot's emergency
stop does not affect it.

## 2. Ask: `POST /api/v1/ask`

```json
{
  "question": "როგორ მივიღო ქვითარი ტერმინალით გადახდაზე?",
  "history": [
    {"question": "previous question", "reply": "previous Reply"}
  ],
  "operator_ref": "op-1042",
  "stream": true
}
```

| Field | |
|---|---|
| `question` | required, 1–4000 characters. Paste it as the customer wrote it. |
| `history` | optional, the last exchanges of this panel, oldest first. CQ uses the last 3. CQ stores no conversation: keep it in the browser, clear it when the panel closes. |
| `operator_ref` | optional but recommended: an **anonymous** operator id (no name). Usage per operator, and the 20-a-minute operator limit. CQ stores it hashed. |
| `stream` | default `true`. |

ID numbers, card numbers and IBANs in `question` / `history` are masked by CQ before the AI or
the question log sees them.

### 2.1 `stream: true` — Server-Sent Events (recommended)

`Content-Type: text/event-stream`. Events, in order:

```
event: sources
data: {"sources":[{"n":1,"document_id":"…","title":"ქვითრის პროცედურა","snippet":"…"}],"masked":0}

event: reply
data: {"delta":"ქვითარს "}

event: reply
data: {"delta":"გამოგიგზავნით ელფოსტით…"}

event: done
data: {"id":"…","outcome":"answered","reply":"…","steps":["…"],"sources_used":[1],
       "language":"ka","conflict_note":"","latency_ms":9840,"first_reply_ms":1450}
```

* `sources` arrives in well under a second (before any AI call). Show the sources at once.
* `reply` pieces arrive while the AI writes; append them. There may be none (not found, conflict).
  The first piece usually arrives within 1–2 seconds; the whole answer takes as long as the AI
  needs to write it (Georgian: roughly 40–60 tokens a second, so a long answer can take 10 s).
  Show the pieces as they come — that is what makes the panel fast.
* `done.latency_ms` is the whole answer, `done.first_reply_ms` when its first words went out
  (`null` when no Reply was written).
* `done` is **authoritative**: replace the streamed text with `done.reply`, then show
  `done.steps`. Always the last event.

Relay it to the browser as it arrives. Do not buffer the whole response: a proxy in front of your
server must not buffer either (nginx: `proxy_buffering off;` or the `X-Accel-Buffering: no`
header CQ already sends).

### 2.2 `stream: false` — one JSON

The `done` object plus `sources`. Simpler, but the operator waits for the whole answer.

### 2.3 `outcome`

| outcome | show |
|---|---|
| `answered` | Reply (with a **Copy** button), steps, sources |
| `passages` | The AI summary is switched off for this workspace (`done.summary` is `false`): no Reply, no steps. Show `sources[].text` — the found passages — see §2.4 |
| `not_found` | "Not found in the knowledge base" + the closest sources (if any). `reason`: `no_match` or `kb_empty` |
| `conflict` | No Reply. Show `steps` and `conflict_note`: two documents disagree — check with a supervisor |
| `truncated` | The Reply so far, marked as cut off |
| `error` | "Try again". `reason`: `llm_error` or `llm_busy` |

### 2.4 The AI summary is off (`done.summary: false`)

The workspace owner can turn the AI summary off. Then CQ calls **no AI**: there is no `reply`
event, no waiting, no tokens. The events are only:

```
event: sources
data: {"sources":[{"n":1,"document_id":"…","title":"ქვითრის პროცედურა","snippet":"…",
                    "text":"§ 5. … the whole passage …"}],"masked":0}

event: done
data: {"id":"…","outcome":"passages","summary":false,"reply":"","steps":[],
       "sources_used":[1,2,3],"language":"ka","latency_ms":420}
```

* Up to **5** sources, each with `text`: the passage as written in the knowledge base (cut at
  1,500 characters), with its `§ section` line first when it has one. `snippet` is still there.
* Show the passages instead of the Reply: title, then `text`. There is **nothing to Copy** as a
  Reply; the operator reads and writes their own words. No Operator steps and no conflict check.
* Nothing found is still `not_found`. 👍/👎 and `copied` work as before.
* `done.summary` is `true` when the AI summary is on (the normal case), so a client does not
  have to guess: branch on `done.summary` (or on `outcome === "passages"`).
* The owner can switch it back on at any time; the next question uses the new setting.

## 3. Feedback: `POST /api/v1/ask/{id}/feedback`

Same headers. `{"vote": 1}` 👍, `{"vote": -1}` 👎, `{"vote": 0}` clears, `{"copied": true}` when
the operator presses Copy. A 👎 puts the question on the workspace's *Unanswered questions* list
in CQ. 404 for an id of another workspace.

## 4. Errors

| Status | `code` | Meaning |
|---|---|---|
| 401 | — | wrong key, no `kb:ask`, or Ask the KB switched off for this workspace |
| 422 | — | invalid body (empty question, too long) |
| 429 | `rate_limited_workspace` | more than 60 questions a minute for the workspace |
| 429 | `rate_limited_operator` | more than 20 a minute for one `operator_ref` |
| 429 | `llm_busy` | (JSON mode) the AI is busy; retry in a few seconds |

Errors are `{"detail": "<sentence>", "code": "<code>"}`.

## 5. The operator panel — what we agreed

* It must not change or slow the rest of the operator page: load it lazily, open it from one
  small button, keep its state to itself.
* A text box (paste), Ask, then: sources at once, the Reply growing, the steps, the sources.
* **Copy** on the Reply (send `copied`), 👍/👎 (send `vote`).
* The last 3 exchanges go back as `history`; closing the panel starts fresh.
* Never show the CQ key, never call CQ from the browser.
