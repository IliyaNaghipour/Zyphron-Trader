#!/usr/bin/env bash
set -euo pipefail

cd /root/pip-core-53
sed -i 's/\r$//' scripts/*.sh

export PATH="/root/.local/bin:$PATH"

trap 'systemctl start pip-core.service || true' EXIT
systemctl stop pip-core.service || true

# Atomic SQLite backup before updating dependencies or seeding V4 policy
mkdir -p /root/pip-core-53/data/backups
python3 - <<'PY' || true
import pathlib, sqlite3, time
stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
data_dir = pathlib.Path("/root/pip-core-53/data")
bdir = data_dir / "backups"
bdir.mkdir(parents=True, exist_ok=True)
for dbp in data_dir.glob("*.db"):
    if dbp.stat().st_size == 0:
        continue
    dst = bdir / f"{dbp.stem}_pre_deploy_{stamp}.db"
    s = sqlite3.connect(str(dbp), timeout=15.0)
    d = sqlite3.connect(str(dst), timeout=15.0)
    try:
        s.backup(d)
        print(f"Backed up {dbp.name} -> {dst.name}")
    finally:
        d.close()
        s.close()
PY

uv sync

# Fast low-RAM smoke verification on 2 GB VPS (full 302-test suite runs locally before upload)
uv run pytest -q tests/test_pip_core_53_upgrade.py tests/test_structure_analyzer.py tests/test_safe_defaults.py tests/test_secret_failfast.py tests/test_daily_profit_target.py tests/test_unified_orchestrator.py tests/test_shadow_2027_protocol.py

# Seed tamper-verified 2027_FORWARD_SHADOW_ONLY protocol into active SQLite DB (fallback to V5.1/V4)
if [ -f config/shadow_2027_protocol.json ]; then
  uv run python scripts/shadow_2027_monitor.py --db /root/pip-core-53/data/demo_ledger.db --seed --check
elif [ -f config/calibrated_v5_1_policy.json ]; then
  uv run python -m scripts.seed_v4_policy --policy config/calibrated_v5_1_policy.json
else
  uv run python -m scripts.seed_v4_policy --policy config/calibrated_v4_policy.json
fi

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

sleep 4
systemctl is-active pip-core.service
curl -sf http://127.0.0.1:8000/health
echo ""
curl -sfI https://zafroon.zyphron.ir | head -n 5
