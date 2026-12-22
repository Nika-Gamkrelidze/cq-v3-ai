---
name: bot-events
description: custom metadata, operator handover event and interactive answers pushed to main 2026-12-22 (e9f7d37); SwiftChat side not live; TTS per-request limit built, not pushed
metadata:
  type: project
---

Pushed to origin/main 2026-12-22 as e9f7d37 (carries a35ca45): `metadata` from SwiftChat to Briano (`chat_metadata.py`, docs/CHAT_INTEGRATION.md §5.2a), the handover `event` frame on the bot socket + `POST /v1/chat/events` + CQ's call to SwiftChat `/api/cq/inbound/events` (`bot_events.py`), interactive answers `reply.rich` (`rich_reply.py`), vendor guide docs/BOT_INTEGRATION_GUIDE.md.

**Why:** Nika wants CQ's formats to work for any integrated bot; vendors build from the docs. SwiftChat's half is on local branches (feat/bot-handover, feat/interactive-answers) and goes to main only after CQ is live.

**How to apply:** the late-event route returns 409 until the operator enters SwiftChat's address and cqi_ key in console Bot control. TTS per-request limit (100 chars, visitors and registered accounts separately) is committed as fc5f640 on feat/tts-request-limit in worktree cq-wt-tts, NOT pushed: needs its own yes. Related: [[no-push-without-nika]].
