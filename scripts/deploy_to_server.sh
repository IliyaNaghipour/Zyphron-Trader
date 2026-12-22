#!/usr/bin/env bash
set -euo pipefail

cd /root/pip-core-53
sed -i 's/\r$//' scripts/*.sh

export PATH="/root/.local/bin:$PATH"

trap 'systemctl start pip-core.service || true' EXIT
systemctl stop pip-core.service || true

uv sync
uv run pytest -q -k "not test_mplfinance_memory_stability"

mkdir -p /var/www/pip-webapp/assets
rm -rf /var/www/pip-webapp/assets/*
cp -r webapp/dist/* /var/www/pip-webapp/
chown -R caddy:caddy /var/www/pip-webapp || true

if [ -d webapp-public ]; then
  mkdir -p /var/www/pip-downloads/download /var/www/pip-downloads/downloads /var/www/pip-downloads/app-auth
  cp -r webapp-public/download/* /var/www/pip-downloads/download/
  cp -r webapp-public/app-auth/* /var/www/pip-downloads/app-auth/
  chown -R caddy:caddy /var/www/pip-downloads || true
fi

systemctl daemon-reload
systemctl restart pip-core.service
trap - EXIT

sleep 3
systemctl is-active pip-core.service
curl -sf http://127.0.0.1:8000/health
echo ""
curl -sfI https://zafroon.zyphron.ir | head -n 5
