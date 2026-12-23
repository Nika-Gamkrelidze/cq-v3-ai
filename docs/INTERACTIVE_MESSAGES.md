# Interactive messages — the structure

How a bot reply can carry **buttons, cards, links and forms**, and how a chat can be handed to a
person, when the reply comes from another answer engine (today: Briano). Words as in
`GLOSSARY.md`. Written 2026-12-07.

**Status (2026-12-22).** This is CommuniQ's own format for ANY bot connected to CQ AI, not only
Briano: bot vendors build their side from `docs/BOT_INTEGRATION_GUIDE.md` (the short guide) and this
reference. CQ's side is built and tested (it reads the structure below, checks it and sends
`reply.rich` in the answer). Swift Chat's side is built on its branch `feat/interactive-answers`
(web widget draws all four kinds; other channels get the text). Until a bot sends `actions`, nothing
changes for any workspace.

## 1. The flow

```
customer ──► Swift Chat ──► CQ  POST /v1/chat/answer ──► Briano (REST + WebSocket)
                                                            │ one assistant message:
                                                            │   content : ["text …"]      ← always
                                                            │   actions : [ {type: …}, … ] ← new
                                                            ▼
customer ◄── Swift Chat ◄── CQ  answer envelope
   draws        draws         reply.text  ← Briano's text (the fallback)
   buttons      per channel   reply.rich  ← checked blocks (new, optional)
   │                          handoff     ← "a person takes over" when Briano asked
   └─ taps a button / submits a form ──► Swift Chat sends an ORDINARY message
                                          (content = the option's `value`) ──► CQ ──► Briano
```

Three rules that make it safe to roll out in any order:

1. **The text is the fallback.** `reply.text` is always what Briano wrote. A client that cannot draw
   a block shows the text, and the customer types the answer. Briano's text must therefore make sense
   without the buttons ("Which insurance: travel, health or car?").
2. **Additive.** `reply.rich` appears only when there is something to draw. An older Swift Chat
   ignores it; an ordinary CQ answer never has it.
3. **CQ decides what gets through.** Swift Chat never sees Briano's raw data, only what CQ checked.

## 2. What Briano sends to CQ

The assistant message already has an `actions` array (always empty so far). Items go there; the
text stays in `content`. The same message arrives on the WebSocket and in the thread history.

```json
{
  "role": "assistant", "status": "completed",
  "content": ["Which insurance do you need?"],
  "actions": [
    {"type": "choices", "id": "kind", "prompt": "Which insurance?",
     "options": [{"id": "travel", "label": "Travel", "value": "Travel insurance"},
                 {"id": "health", "label": "Health", "value": "Health insurance"}]}
  ]
}
```

Every item is an object with a `type`. Unknown types are ignored. At most **12** items are read and
**5** blocks are sent. All strings are **plain text** (no HTML, no Markdown in labels).

### 2.1 `choices` — follow-up options (quick replies)

```json
{"type": "choices", "id": "kind", "prompt": "Which insurance?",
 "options": [{"id": "travel", "label": "Travel", "value": "Travel insurance"}, "Health"]}
```

| Field | | Limit |
|---|---|---|
| `options[]` | required; a plain string is the same as `{"label": "…"}` | 1–10, duplicates (by label) removed |
| `options[].label` | the button text | 40 characters |
| `options[].value` | the text sent back as the customer's message when tapped; default = `label` | 500 |
| `options[].id` | optional, for your own bookkeeping | `[A-Za-z0-9_.:-]`, 64 |
| `prompt` | optional question above the buttons (leave out when `content` already asks it) | 200 |
| `id` | optional | as above |

One choice only (single select). Buttons are used once: after a tap the client shows the chosen
one and disables the rest.

### 2.2 `cards` — a carousel or a list of products

```json
{"type": "cards", "layout": "carousel", "items": [
  {"title": "GPI Exclusive", "subtitle": "Health insurance", "description": "Three packages.",
   "image_url": "https://cdn.example.ge/exclusive.png", "image_alt": "GPI Exclusive",
   "buttons": [{"label": "View", "url": "https://gpih.ge/exclusive"},
               {"label": "Tell me more", "value": "Tell me more about GPI Exclusive"}]}]}
```

| Field | | Limit |
|---|---|---|
| `layout` | `carousel` (default) or `list` | |
| `items[]` | required | 1–10 |
| `title` | required; an item without one is dropped | 80 |
| `subtitle` / `description` | optional | 120 / 300 |
| `price` | optional; text shown as written, with its currency ("from 25 ₾"); a number is refused | 40 |
| `url` | optional; the product's page, opened by the image and the title; §3 | 2000 |
| `image_url` | optional; **https** only, on a host the workspace allows (§3) | 2000 |
| `image_alt` | optional | 120 |
| `buttons[]` | `{label, url}` opens a page; `{label, value}` sends `value` back as the customer's message | 3 per item |

### 2.3 `links` — a few buttons that open pages

```json
{"type": "links", "links": [{"label": "Buy online", "url": "https://mygpi.ge/travel"}]}
```

1–5 links; `label` 40, `url` as in §3.

### 2.4 `form` — fields to fill in

```json
{"type": "form", "id": "claim", "title": "Report a claim", "submit_label": "Send",
 "fields": [
   {"key": "full_name", "label": "Full name", "type": "text", "required": true},
   {"key": "phone", "label": "Phone", "type": "phone", "required": true},
   {"key": "kind", "label": "Kind", "type": "select", "options": ["Car", "Home"]}]}
```

| Field | | Limit |
|---|---|---|
| `fields[]` | required | 1–10 |
| `fields[].key` | unique, `[a-z][a-z0-9_]*` | 40 |
| `fields[].label` | required | 80 |
| `fields[].type` | `text` `textarea` `number` `phone` `email` `date` `select` `checkbox` (default `text`) | |
| `fields[].required` | `true` / `false` | |
| `fields[].options[]` | for `select`: strings or `{label, value}` | 1–20 |
| `fields[].placeholder` / `max_length` | optional | 80 / 1000 |
| `title` / `description` / `submit_label` | optional (`submit_label` default "Send") | 80 / 300 / 30 |

**A form asks for personal data**, so it is **off** unless the workspace switches `form` on
(§7). There is no password, card-number or file field, on purpose.

### 2.5 `handoff` — "a person should take over"

```json
{"type": "handoff", "reason": "customer_requested"}
```

Not drawn. CQ treats it as the engine asking for a person: the answer carries
`handoff.recommended: true`, `handoff.reason: "engine_handoff:action"`, a written summary for the
operator, and Swift Chat does what it already does on a hand-over (the chat joins the operator queue;
the bot stops answering). Briano's `content` text is still sent, so write the customer's sentence
there ("I'm connecting you with a colleague"). If `content` is empty CQ sends its own hand-over
notice. `reason` is free text for the log (≤ 80 characters).

Which `type` values mean this is the workspace's list (`handoff_actions`, default `["handoff"]`).
The flag `"skip_ai_answer": true` on the message can also mean it, but only when the workspace
switched `handoff_on_skip` on: its meaning is unconfirmed.

## 3. What CQ checks

* **Types.** Only the types the workspace switched on (`rich_types`, default `choices`, `cards`,
  `links`). Others are dropped with a reason.
* **Text.** Control characters and right-to-left overrides are removed, whitespace is tidied, and
  strings are cut at their limit (with `…`). A `<script>` in a label stays the literal text
  `<script>`: **a renderer must show every string as text, never as HTML.**
* **URLs.** `http(s)` only (`javascript:`, `data:`, `mailto:` never), no spaces, and the SAME rule as
  links in the reply text: a host from the workspace's allowed sites, or any host when "Keep every
  link Briano sends" is on. An image must be `https` and pass the same rule. A card whose image or
  `url` is refused is kept without it; a button whose link is refused is removed.
* **Prices on cards.** A card's `price` is a list price, not a promise: the "Figures and promises"
  policy reads the bot's sentences, not this field, so a product carousel does not hand the customer
  to a person. The same figure in the bot's own text still follows the policy.
* **Malformed items** are dropped, never repaired by guessing. A block with nothing left is dropped.
* **When the reply is withheld** (the "Figures and promises" policy), its blocks go with it.
* **No text at all.** If Briano sends only items, CQ writes a plain-words version of them as
  `reply.text` (`• Travel`, `• Health`, `Buy online: https://…`) so every client has something to show.

Nothing here raises: a bad item costs that item, not the reply. The operator's **test chat** (BOT
tab) shows what was understood and what was left out and why.

## 4. What CQ sends to Swift Chat

`reply.rich` in the Turn envelope (`docs/CHAT_INTEGRATION.md` §6), beside `reply.text`:

```json
"reply": {
  "text": "Which insurance do you need?\n\nThis is an AI assistant.",
  "citations": [], "answered_from_kb": false,
  "rich": {"version": 1, "blocks": [
    {"type": "choices", "id": "kind", "prompt": "Which insurance?",
     "options": [{"label": "Travel", "value": "Travel insurance", "id": "travel"},
                 {"label": "Health", "value": "Health insurance", "id": "health"}]}
  ]}
}
```

Blocks are the checked versions of §2 (same field names; every optional field present only when it
has a value; `cards.layout` always set; `form.submit_label` always set; `choices.options[].value`
always set). `blocks` keeps Briano's order — draw them in that order, after the text.
`handoff` items never appear in `rich`.

## 5. What a tap sends back

An **ordinary customer message** to `POST /v1/chat/answer`, so Briano sees plain text as if the
customer had typed it:

| The customer | Swift Chat sends as `content` |
|---|---|
| taps a `choices` option, or a card's reply button | that item's `value` |
| taps a link / a card's link button | nothing — it opens the page |
| submits a `form` | one line per field, `Label: value`, in field order; empty optional fields left out |

The channel shows the customer's tap as their message (the `label`, or the `value` — Swift Chat's
choice). CQ needs nothing else in v1: no extra request field.

## 6. How Swift Chat draws it, per channel

CQ sends one channel-neutral structure; Swift Chat's channel adapters know their platform's limits.
Anything a channel cannot draw falls back to the text.

| Block | Web widget | WhatsApp | Messenger / Instagram |
|---|---|---|---|
| `choices` | chips under the message; one tap, then disabled | ≤ 3 options: reply buttons (title ≤ 20); ≤ 10: a list message; more: text | quick replies (title ≤ 20) |
| `cards` | carousel / list, image, title, buttons | one message per card: image, title, a link button; reply buttons as text | generic template carousel (≤ 10 cards, ≤ 3 buttons) |
| `links` | link buttons | a link-button message (one) or the URLs in the text | URL buttons |
| `form` | an inline form, validated, one submit | not as a form: ask the fields one at a time, or send the web link | the same as WhatsApp |
| `handoff` | CQ's existing hand-over | the same | the same |

Telegram and TikTok are not used with any AI.

## 7. Settings (per workspace, Answer engine card / API)

| Setting | Default | |
|---|---|---|
| `rich_types` | `["choices","cards","links"]` | which block types reach the customer; add `"form"` to allow forms |
| `handoff_actions` | `["handoff"]` | action types that hand the chat to a person |
| `handoff_on_skip` | `false` | whether `skip_ai_answer: true` hands over |
| `allow_all_links` / `allowed_url_hosts` | off / empty | the link rule used for text, buttons and images |
| `handoff_mode` | `cq` | `engine`: only the engine's signals (this one included) hand over |

## 8. Who does what

1. **Briano:** put the items in `actions` as above; keep `content` readable on its own; send
   `{"type": "handoff"}` when a person should take over; give us a test conversation on the dev
   server for each type.
2. **CQ** (done): read, check, pass on, log what was dropped, show it in the test chat.
3. **Swift Chat server:** accept `reply.rich`; keep it on the stored message; send it to the widget
   and, per §6, to each channel; read taps and form submits as ordinary customer messages.
4. **Swift Chat widget:** draw the blocks (§6), disable used choices, validate forms, escape all text.

Suggested order: `choices` and `handoff` first (they need no images, no new data), then `links` and
`cards`, then `form` (only after GPI decides it may collect personal data in the chat).

## 9. Open points

* Kinds beyond the four (a rating scale, a multi-select, a date picker, a table) are not defined:
  `choices` covers yes/no and ratings today, and a new kind needs Swift Chat's widget first.
* `skip_ai_answer` (§2.5) is kept for Briano; the documented hand-over for any bot is the
  `handover` event (`docs/BOT_INTEGRATION_GUIDE.md` §2).
* Image hosting: https, stable URLs, sizes.
