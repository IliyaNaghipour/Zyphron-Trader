#!/usr/bin/env bash
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Usage: $0 app.your-domain.com" >&2
  exit 1
fi
DOMAIN="$1"
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

sed "s/app\.YOUR_DOMAIN\.com/${DOMAIN}/g" "${SRC_DIR}/deploy/Caddyfile" > /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
echo "Caddy configured for ${DOMAIN}"
