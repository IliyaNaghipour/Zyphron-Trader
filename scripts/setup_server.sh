#!/usr/bin/env bash
set -euo pipefail

# 0. Note: sshd_config is untouched, so password-based root SSH remains intact
if [ ! -s /root/.ssh/authorized_keys ]; then
  echo "WARN: /root/.ssh/authorized_keys is empty; continuing with password auth (sshd_config is not modified)." >&2
fi

# 1. Timezone UTC (critical for sessions, candles and economic calendar)
timedatectl set-timezone UTC
apt-get update && apt-get upgrade -y
apt-get install -y git curl wget jq sqlite3 ufw fail2ban build-essential ca-certificates gnupg \
    debian-keyring debian-archive-keyring apt-transport-https

# 2. Firewall UFW (SSH, HTTP, HTTPS only)
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

# 3. 2GB Swap + low swappiness
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
cat <<'EOF' > /etc/sysctl.d/99-pip-core.conf
vm.swappiness=10
vm.vfs_cache_pressure=50
EOF
sysctl --system

# 4. Cap journald RAM usage (critical on a 2GB server)
mkdir -p /etc/systemd/journald.conf.d
cat <<'EOF' > /etc/systemd/journald.conf.d/99-pip-cap.conf
[Journal]
RuntimeMaxUse=64M
RuntimeMaxFileSize=10M
SystemMaxUse=200M
SystemMaxFileSize=20M
MaxRetentionSec=14day
EOF
systemctl restart systemd-journald

# 5. Install Caddy v2 (chmod o+r on keyring/source list is required)
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | tee /etc/apt/sources.list.d/caddy-stable.list
chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
chmod o+r /etc/apt/sources.list.d/caddy-stable.list
apt-get update && apt-get install -y caddy

# 5b. Static webroot readable by the 'caddy' user (Caddy cannot read /root, which is mode 700)
mkdir -p /var/www/pip-webapp
chown -R caddy:caddy /var/www/pip-webapp

# 6. Install uv + Python 3.12 (no apt python needed)
if [ ! -x /root/.local/bin/uv ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="/root/.local/bin:$PATH"
grep -q '/root/.local/bin' /root/.bashrc || echo 'export PATH="/root/.local/bin:$PATH"' >> /root/.bashrc
uv python install 3.12

# 7. Create project directories
mkdir -p /root/pip-core-53/{data,reports,logs} /root/backups/pip-core
echo "Phase 0 server setup complete."
