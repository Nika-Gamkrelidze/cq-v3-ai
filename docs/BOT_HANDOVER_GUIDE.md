# Handing a chat to an operator: guide for bot developers

[ქართული ვერსია: BOT_HANDOVER_GUIDE.ka.md](BOT_HANDOVER_GUIDE.ka.md)

Your bot decides when a person should take over, and tells CQ AI with **one event**. The customer
then reads the bot's closing words, the bot stops receiving the chat, and the chat goes to the
operators with a summary. Updated 2026-12-23.

There are two ways to send the event. They do the same thing, and one is enough.

| | When to use it | What you send |
|---|---|---|
| **A. On the socket** | your bot decides while it is answering a message | one extra frame on the thread's WebSocket |
| **B. Over HTTP** | your bot calls an endpoint as a tool, or decides later, outside an answer | one `POST` to CQ AI |

## A. On the socket

The customer's message arrives, CQ AI opens the thread's WebSocket as always, and your bot sends
this frame before the server closes the socket:

```json
{"event": "handover", "message": "I'm connecting you with a colleague.", "reason": "customer_requested", "goal": "Cancel a policy", "summary": "Has car insurance and wants to cancel it from January."}
```

Only `event` is required. Then send your usual assistant message, or nothing.

* The best order is the event first, then the assistant message. The same frame may carry both
  (`"event": "handover"` beside the usual `message` object). An event sent right after the assistant
  message is also read, if it follows within 0.3 seconds.
* If your assistant message has text, the customer reads that text and the event's `message` is not
  shown. If no assistant message follows, the customer reads the event's `message`.
* CQ AI waits up to 3 seconds for the assistant message when the event has a `message`, and up to 10
  seconds when it has none. Closing the socket ends the wait at once.

## B. Over HTTP

```
POST {CQ_URL}/v1/chat/events
X-CQ-Key: {EVENT_KEY}
X-CQ-Tenant: {WORKSPACE_ID}
X-CQ-Expect-Tenant: {WORKSPACE_ID}
Content-Type: application/json
```
```json
{"type": "handover", "thread_id": "{THREAD_ID}", "message": "I'm connecting you with a colleague.", "reason": "customer_requested"}
```

`{CQ_URL}`, `{EVENT_KEY}` and `{WORKSPACE_ID}` come from CommuniQ. The key can only hand chats over.
Keep it on your server. `{THREAD_ID}` is the id your own API returned when CQ AI created the thread.

* You can call this **in the middle of your answer**, for example as a tool of your agent. CQ AI
  replies `accepted` straight away. Finish your answer as usual: the customer reads it, and then the
  chat goes to the operators.
* Outside an answer, CQ AI first writes the operator's summary if you sent none, so allow up to 40
  seconds for the call. Send `summary` yourself to make it faster.

| Answer | Meaning |
|---|---|
| `200 {"ok": true, "result": "accepted"}` | your answer in progress will end with the hand-over |
| `200 {"ok": true, "result": "handed_off"}` | the chat is with the operators now |
| `200 {"ok": true, "result": "noop"}` | a person already had it, or the chat is closed; nothing was sent twice |
| `400 missing_conversation` | `thread_id` is missing |
| `400 unsupported_event` | `type` is not `handover` |
| `401` | wrong key or workspace |
| `404 conversation_not_found` | unknown thread, or an old one: CQ AI opens a new thread when the customer signs in or out, and after a failed answer |
| `409 callback_not_configured` | CommuniQ has not finished the setup; tell us |
| `502 callback_failed` | try again |

Repeating the call after a network error or a 5xx is safe.

## The fields

| Field | Limit | Who reads it |
|---|---|---|
| `message` | 2000 characters | the customer. Plain text. Links follow the workspace's rules. Without it and without an answer, CQ AI sends its own standard sentence |
| `summary` | 2000 | the operator. Without it CQ AI writes one from the conversation |
| `goal` | 200 | the operator: what the customer wanted |
| `reason` | 200 | the log, and the operator when the event comes outside an answer |

## What happens after

The hand-over is one-way: CQ AI sends your bot nothing more from this chat. If your bot does not
answer in time or fails, CQ AI hands the chat to an operator by itself.

## Check it on your side

1. Ask the test bot for a person. It sends the event and a closing sentence.
2. Ask an ordinary question. No event is sent, and the bot keeps the chat.
3. Way A can be tried in CommuniQ's own test chat, which shows whether the hand-over was read. Way B
   needs a real chat on a test workspace: ask CommuniQ for one.
