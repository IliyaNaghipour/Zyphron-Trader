# Deployment Guide (Hetzner Ubuntu 24.04 · 2 GB RAM)
1. Ensure GitHub CI (`ci.yml`) is green on the target branch before deploying.
2. Upload verified source & built `webapp/dist` to `/root/pip-core-53` and `/var/www/pip-webapp/`.
3. Run `scripts/deploy_to_server.sh` (stops service, creates atomic SQLite `.backup()`, runs `uv sync`, seeds policy, runs low-RAM smoke tests, deploys static WebApp, restarts `pip-core.service`, checks `/health`).
4. Verify: `systemctl is-active pip-core.service`, `curl -sf http://127.0.0.1:8000/health`, `free -m`, and `journalctl -u pip-core.service --since '5 min ago'`.
5. Keep `LIVE` execution disabled (`PIP_ENV=DEMO`) until separate explicit authorization after Demo forward soak.
