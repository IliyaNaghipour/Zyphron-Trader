#!/usr/bin/env bash
set -euo pipefail

DOMAIN="${1:-zafroon.zyphron.ir}"
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

sed "1s/^[^ {]*/${DOMAIN}/" "${SRC_DIR}/deploy/Caddyfile" > /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
echo "Caddy configured for ${DOMAIN}"
