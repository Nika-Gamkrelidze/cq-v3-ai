---
name: no-push-without-nika
description: "Never git push (any repo — cq-v3-ai, irao-web, gpi-web, …) without Nika's explicit go-ahead for that push"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 643ca626-34ea-486b-87bc-f82e8022ca9e
  modified: 2026-12-09T08:48:58.115Z
---

Never run `git push` in any repository unless Nika says so for that specific push. Committing locally is fine; then stop and ask.

**Why:** 2026-12-09, while porting the CQ nightly sender to GPI (gpinew / gpi-web), Nika said "Just don't push on git without me" after I announced I would commit and push "the same way as IRAO". An earlier "push both" for IRAO does not carry over to later work. A push to cq-v3-ai main also auto-deploys production ([[prod-deploy]]).

**How to apply:** finish, test, commit locally, then report the commit hash and ask "push?". Push only after a clear yes in chat for that commit.

**GPI and IRAO are never pushed by me at all** (Nika, 2026-12-09: "you are pushing only v3 AI project, and never push GPI's session project or Irao's session project. I am uploading them manually"). Leave their changes uncommitted for him. A "fix it, then push and deploy" for a CQ problem is a yes for that CQ push only (pushed 3b4ad34..97b12a2 that day).
