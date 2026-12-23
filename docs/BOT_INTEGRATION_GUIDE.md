# Bot integration guide — interactive answers and the hand-over to a person

[Georgian version: BOT_INTEGRATION_GUIDE.ka.md](BOT_INTEGRATION_GUIDE.ka.md)

For the team that builds an AI bot connected to CQ AI. CQ is the middleware between the customer's
chat (Swift Chat) and your bot. CQ defines the formats below; your bot only has to produce them.
Words as in `GLOSSARY.md`. Written 2026-12-22, product cards (price, page) added 2026-12-23.

```
customer ──► Swift Chat ──► CQ AI ──► your bot (REST + WebSocket)
customer ◄── Swift Chat ◄── CQ AI ◄── your bot
```

CQ checks everything your bot sends before a customer sees it, and nothing you send can break a
chat: an item CQ does not understand is dropped, the rest goes through, and the plain text of the
reply is always delivered.

You can use any of the three features alone.

| Feature | What your bot does | Section |
|---|---|---|
| Interactive answers | adds `actions` to the assistant message | 1 |
| Hand over to a person | sends one `handover` event | 2 |
| The customer's parameters | reads `metadata` given at thread creation | 3 |

The exact message shapes of the wire between CQ and your bot are the ones in this guide. Today CQ
speaks them over the same REST + WebSocket exchange it uses with Briano (one assistant message per
answer on the thread's socket). A bot with another transport tells CQ's team and gets an adapter
that maps it onto these shapes; the shapes themselves do not change.

---

## 1. Interactive answers

An answer can carry, besides its text, **buttons, cards, links and forms**. Your bot sends them as
an array called `actions` in the same assistant message. The text stays in `content` and must make
sense without the items, because some channels cannot draw them (the customer then answers by
typing).

```json
{
  "role": "assistant", "status": "completed",
  "content": ["Which insurance do you need?"],
  "actions": [
    {"type": "choices", "prompt": "Pick one",
     "options": [{"label": "Travel", "value": "Travel insurance"},
                 {"label": "Health", "value": "Health insurance"}]}
  ]
}
```

The array holds up to 12 items; CQ reads them in order and sends at most 5 blocks. Every item is an
object with a `type`. Unknown types are ignored. All strings are **plain text**: no HTML, no
Markdown. A label such as `<b>Buy</b>` is shown literally.

### 1.1 `choices` — pre-built options (quick replies, suggested answers, yes/no)

```json
{"type": "choices", "id": "kind", "prompt": "Which insurance?",
 "options": [{"id": "travel", "label": "Travel", "value": "Travel insurance"}, "Health"]}
```

* `options`: 1 to 10. A plain string is the same as `{"label": "…"}`. `label` is the button text
  (40 characters). `value` is the text CQ sends to your bot as the customer's message when the
  button is tapped (500 characters; default = `label`). `id` is yours, for bookkeeping.
* `prompt`: an optional question above the buttons (200). Leave it out when `content` already asks.
* One choice only. After a tap the client shows the chosen button and disables the others.
* A button for a person: an option such as `{"label": "Talk to an operator"}`. When its `value` comes
  back as the customer's message, answer it with the hand-over of section 2.
* A yes/no question is two options. A rating is five options ("1" to "5").

### 1.2 `cards` — a product list or a carousel

One item is one product. Send them all in **one** `cards` block, not a block per product:

```json
{"type": "cards", "layout": "carousel", "items": [
  {"title": "Travel Europe", "subtitle": "Travel insurance", "price": "from 25 ₾",
   "description": "Up to 30 days.", "url": "https://example.com/travel",
   "image_url": "https://cdn.example.com/travel.png", "image_alt": "A suitcase",
   "buttons": [{"label": "View", "url": "https://example.com/travel"},
               {"label": "Choose", "value": "I choose Travel Europe"}]},
  {"title": "Health Plus", "subtitle": "Health insurance", "price": "80 ₾ a month",
   "url": "https://example.com/health",
   "image_url": "https://cdn.example.com/health.png",
   "buttons": [{"label": "Choose", "value": "I choose Health Plus"}]}]}
```

* `layout`: `carousel` (default: cards side by side, swiped on a phone, moved with arrows on a
  computer) or `list` (one under another). `items`: 1 to 10.
* `title`: the product's name, required (80). `subtitle` 120, `description` 300.
* `price`: **text**, shown exactly as you write it, with the currency (40). A number is refused.
* `url`: the product's page (2000). The picture and the title open it.
* `image_url`: `https` only (2000). Shown 110 pixels high and cropped to fill, so a wide picture with
  the product in the middle looks best. `image_alt`: the picture in words (120). A picture that does
  not load is left out and the card stays.
* `buttons`: up to 3 per card. `{label, url}` opens a page. `{label, value}` sends `value` back as
  the customer's message and can be tapped again.

### 1.3 `links` — buttons that open pages

```json
{"type": "links", "links": [{"label": "Buy online", "url": "https://example.com/travel"}]}
```

1 to 5 links; `label` 40.

### 1.4 `form` — fields to fill in

```json
{"type": "form", "id": "claim", "title": "Report a claim", "submit_label": "Send",
 "fields": [
   {"key": "full_name", "label": "Full name", "type": "text", "required": true},
   {"key": "phone", "label": "Phone", "type": "phone", "required": true},
   {"key": "kind", "label": "Kind", "type": "select", "options": ["Car", "Home"]}]}
```

* `fields`: 1 to 10. `key` is unique, `[a-z][a-z0-9_]*`, 40. `label` 80. `type`: `text`, `textarea`,
  `number`, `phone`, `email`, `date`, `select`, `checkbox` (default `text`). `required`: true/false.
  `options` (for `select`): 1 to 20 strings or `{label, value}`. `placeholder` 80, `max_length` 1000.
* `title` 80, `description` 300, `submit_label` 30 (default "Send").
* A form asks for personal data, so each workspace switches it on separately (**off by default**).
  There is no password, card-number or file field, on purpose.

### 1.5 Links and images

Only `http(s)` links. A link or an image must be on a site the workspace allows (or the workspace
allows every site): tell the workspace every domain you use, **the pictures' domain included**. Images
must be `https`. A card whose image or `url` is refused is kept without it; a button whose link is
refused is removed.

### 1.6 What happens when the customer taps

The tap comes back to your bot as an **ordinary customer message** on the same thread, as if the
customer had typed it:

| The customer | The message your bot receives |
|---|---|
| taps a `choices` option or a card's reply button | that item's `value` |
| taps a link, or a card's picture or title | nothing (the page opens) |
| submits a `form` | one line per field, `Label: value`, in field order; empty optional fields left out; a ticked checkbox is `Yes` |

So make `value` the sentence you want to read.

### 1.7 Where each channel shows them

The web chat widget draws all four. WhatsApp, Messenger and Instagram show the text only, for now.

---

## 2. Handing the chat to a person

When your bot decides the conversation should end and an operator should take over, it sends **one
event**. The bot then stops receiving the chat: Swift Chat puts the chat in the operator queue, the
operator sees a summary, and CQ never sends your bot another message of it.

### 2.1 On the answer socket (while answering a message)

Send this frame on the thread's WebSocket, **before** the assistant message or instead of it:

```json
{"event": "handover", "reason": "customer_requested", "message": "I'm connecting you with a colleague.", "goal": "Cancel a policy"}
```

* `event` is exactly `handover`. All other fields are optional.
* `message`: your closing words to the customer (2000). If the assistant message that follows has
  text, that text is shown and `message` is ignored. If nothing follows within 3 seconds, `message`
  is the reply. If both are empty CQ sends its own standard hand-over notice.
* `reason`: free text for the log (200). `goal`: what the customer wanted (200).
* CQ writes the operator's summary itself from the conversation.

An event sent after the assistant message was delivered is not seen on the socket. Use 2.2.

### 2.2 At any time, over HTTP

For a hand-over that is not tied to a message you are answering:

```
POST {CQ}/v1/chat/events
X-CQ-Key: cqi_…          the integration key CQ gave the bot (scope chat:answer)
X-CQ-Tenant: <workspace id>
X-CQ-Expect-Tenant: <workspace id>
```
```json
{"type": "handover", "conversation_ref": "<the chat's reference>", "reason": "…", "message": "…",
 "summary": "…", "goal": "…"}
```

* `conversation_ref` is the reference CQ gave your bot for the chat. Required. `summary` is
  optional: when it is absent CQ writes one.
* `200 {"ok": true, "result": "handed_off"}`: the chat is with the operators now.
  `{"result": "noop"}`: it was already with a person; nothing was sent twice.
* `404 conversation_not_found`, `400 unsupported_event`, `409 callback_not_configured` (CQ's operator
  has not yet entered the chat service's address), `502 callback_failed` (retry later).
* Safe to retry on a network error or 5xx.

---

## 3. The customer's parameters

The customer's website can pass values to the chat (for example the logged-in user's token or ID).
CQ gives your bot the ones the workspace maps, **once, when it creates the thread**:

```json
{"provider": "…", "metadata": {"token": "<the user's token>"}}
```

If the user logs in, logs out or changes, CQ opens a **new thread** with the new values (the old one
is left alone). The values come from the customer's browser, so **your bot must validate the token
itself**; CQ does not know whether it is genuine.

---

## 4. Checklist for your side

1. Keep `content` readable on its own. Put buttons in `actions`. Make each option's `value` the
   sentence you want the customer's tap to say.
2. Send `{"event": "handover"}` when a person should take over, and give a closing `message`.
3. Test each item type on a test workspace. CQ's operators can try your bot in the workspace's
   **Test chat** (BOT tab): it shows what CQ understood and what it dropped, and why.
4. Do not send secrets in `actions` or `message`. Everything you send reaches the customer.
