---
name: prod-deploy
description: "Production deployment location, host, and compose project name for cq-v3-ai"
metadata: 
  node_type: memory
  type: project
  originSessionId: d768cf51-da76-468b-b035-a83639c67473
---

cq-v3-ai runs in production on the user's Rocky Linux 8 server at **217.147.236.219**, live on HTTPS at **https://ai.communiq.ge** (Let's Encrypt in `cq-web`; port 80 redirects).

- SSH: `ssh -i C:\Users\NIKA\.ssh\cq_deploy cqdeploy@217.147.236.219` (user `cqdeploy`, full passwordless sudo). Port 22 is firewalled to the CQ VPN: with the VPN off, ssh **times out** (confirmed again 2026-11-03).
- App lives at **/home/cqdeploy/cq-v3-ai** (cqdeploy-owned). Docker Compose **project name = `cqv3`** (pinned via `COMPOSE_PROJECT_NAME=cqv3` in `.env`) → volumes `cqv3_pgdata` (DB) and `cqv3_hf_cache` (the ~2.3GB BGE-M3 model — do NOT delete or it re-downloads).
- Runs base `docker-compose.yml` only (nginx `web` on :80 reverse-proxies `/api/`). The dev `docker-compose.override.yml` is intentionally NOT on the server (it would publish api on public :8000). api/db bound to 127.0.0.1 only.
- Secrets in `/home/cqdeploy/cq-v3-ai/.env` (chmod 600): freshly generated SERVICE_API_KEY/ADMIN_TOKEN/JWT_SECRET; Anthropic + ElevenLabs keys reused from the local DB `app_settings.integrations`; superadmin/123asdASD.
- **Push to `main` auto-deploys** via the registered GitHub webhook (`deploy/webhook.py`), so never push unreviewed work to main.
- Orphan volumes from the retired old root stack remain: `cq-v3-ai_pgdata`, `cq-v3-ai_caddy_config`, `cq-v3-ai_caddy_data` (safe to `docker volume rm` once confirmed unneeded).
