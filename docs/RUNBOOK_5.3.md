# PIP Core 5.3 — Master Production Specification & Agent Execution Runbook

> **نسخه سند:** `5.3.0-FINAL-VERIFIED` (یکپارچه‌سازی و بازبینی دوگانه کامل — بدون تناقض داخلی)  
> **مخاطب سند:** AI Coding Agent (Claude Code / Cursor / Codex)  
> **محیط هدف:** Hetzner US Linux VPS — Ubuntu 24.04 LTS | 2 GB RAM | 40 GB SSD | 1 TB Bandwidth | کاربر اجرایی: `root`  
> **استک نهایی:** Python 3.12 (`uv`) + SQLite WAL + cTrader Open API (Twisted TCP/SSL Protobuf) + FastAPI + `aiogram` v3 Webhook + Telegram Mini App / PWA (`Lightweight Charts v5`) + Caddy v2 HTTPS

---

## ۰. قرارداد اجرایی ایجنت (Agent System Contract — قوانین غیرقابل‌نقض)

پیش از نوشتن حتی یک خط کد، کل این سند را کامل بخوان. این فایل **تنها منبع حقیقت (Single Source of Truth)** پروژه است و رعایت قواعد زیر اجباری است:

1. **اجرای مستقیم روی کاربر `root`:** تمامی پوشه‌ها، محیط مجازی، دیتابیس‌ها، اسکریپت‌ها و سرویس `systemd` منحصراً تحت کاربر `root` در مسیر `/root/pip-core-53` ایجاد و اجرا می‌شوند. هیچ کاربر غیر-root ساخته نشود.
2. **عبور سخت گیت‌به‌گیت (Phase-by-Phase Gate Discipline):** پیاده‌سازی منحصراً به ترتیب **Phase 0 تا Phase 7** انجام می‌شود. ورود به Phase بعدی پیش از اجرای واقعی دستورات `Exit Gate` و پاس‌شدن ۱۰۰٪ تست‌های همان Phase ممنوع است.
3. **اصل تک‌مغزی (Single Brain Invariant):** پکیج‌های `core/` و `fundamental/` مطلقاً هیچ وابستگی به `ctrader_open_api`، `FastAPI` یا `aiogram` ندارند. جابه‌جایی میان بک‌تست، حساب دمو، Shadow-Live و حساب واقعی منحصراً با تعویض `BrokerAdapter` انجام می‌شود.
4. **صداقت اجرایی و ضدتوهم:** هرگز بدون اجرای واقعی دستور/تست ادعای موفقیت نکن. هر جا به نام فیلد Protobuf یا ثابت نماد در `dukascopy_python` نیاز داری، ابتدا آن را مستقیماً از پکیج نصب‌شده داخل `/root/pip-core-53/.venv` بازرسی کن (`inspect` / `dir`) و هرگز حدس نزن.
5. **ممنوعیت ابزارهای سنگین رم:** روی این سرور ۲ گیگابایتی نصب Playwright، Chromium، Selenium، PostgreSQL، Redis یا مدل‌های NLP/LLM محلی مطلقاً ممنوع است. رندر عکس چارت تلگرام منحصراً با `mplfinance` (بک‌اند `Agg`) و بستن فوری شکل‌ها (`plt.close('all')`) انجام می‌شود.
6. **ممنوعیت مطلق Lookahead و Repainting:** تمام شاخص‌های تکنیکال روی کندل بسته‌شده محاسبه می‌شوند و هر کوئری به داده‌های فاندامنتال/کلان باید قید `available_at_utc <= current_event_utc` را رعایت کند.
7. **ایمنی مالی در لایو:** هیچ سفارشی بدون `clientOrderId` یکتا (حداکثر ۵۰ کاراکتر) و بدون `relativeStopLoss` سمت سرور ارسال نمی‌شود؛ پیش از تکمیل `Startup Reconciliation` دروازه معاملات قفل (`TRADING_ENABLED=False`) می‌ماند؛ و تغییر ریسک یا اجرای `FLATTEN_ALL` منحصراً با تأییدیه دومرحله‌ای ۳۰ثانیه‌ای در تلگرام ممکن است.

---

## ۱. بودجه منابع سرور و ساختار استاندارد مخزن

### ۱.۱ بودجه سخت منابع روی Hetzner US (2 GB RAM / 40 GB SSD / 1 TB BW)

| جزء سیستم | برآورد رم | سقف سخت سیستم‌عامل | برآورد دیسک | دلیل مهندسی |
| :--- | :--- | :--- | :--- | :--- |
| Ubuntu 24.04 + Caddy v2 + `journald` | 150–180 MB | `RuntimeMaxUse=64M` در `journald` | 4.5 GB | پیش‌فرض `journald` تا 4 GB از `/run` در رم اشغال می‌کند |
| `pip-core.service` (Uvicorn 1 worker + Twisted + aiogram) | 220–280 MB | `MemoryHigh=750M`, `MemoryMax=1024M` | 350 MB | تک‌فرایند بدون دیمون‌های اضافه و بدون مرورگر Headless |
| SQLite WAL (`demo_ledger.db` / `live_ledger.db`) | 0 MB دیمون + 16 MB کش | درون سقف فرایند اصلی | 100–400 MB | حذف ~120 MB رم PostgreSQL + تأخیر 0.012–0.045 ms |
| آرشیو تیک Dukascopy (Parquet هفتگی Zstd) | Chunked (< 450 MB موقت) | اجرای آفلاین با `nice -n 15` | 2.0–4.0 GB | حدود 300–350 MB به ازای هر سال XAUUSD |
| فایل Swap اضطراری (`/swapfile`) | 2048 MB روی دیسک | `vm.swappiness=10` | 2.0 GB | ضربه‌گیر OOM Kill هنگام Walk-Forward |
| **جمع کل عملیاتی ۲۴/۷** | **~400–470 MB (~22% رم)** | **حاشیه امن > 1.5 GB** | **~9–12 GB** | مصرف پهنای باند ماهانه برآوردشده < 40 GB (< 4% سقف 1 TB) |

### ۱.۲ درخت قطعی پوشه‌های پروژه (`/root/pip-core-53`)

```text
/root/pip-core-53/
├── .env                                # chmod 600 (در .gitignore)
├── .env.example                        # الگوی کامل متغیرهای محیطی
├── pyproject.toml                      # وابستگی‌های Python 3.12 مدیریت‌شده با uv
├── config/
│   ├── settings.py                     # Pydantic v2 BaseSettings + اعتبارسنجی سخت
│   └── strategies.yaml                 # ماتریس کانونیک رژیم <-> استراتژی و پارامترها
├── core/                               # مغز استراتژی — صفر وابستگی I/O، بروکر یا تلگرام
│   ├── models.py                       # Bar, Tick, PositionRecord, OBZone, FVGZone, SwingPoint, Signal
│   ├── indicators.py                   # tv_tr, tv_rma, tv_ema, tv_pivothigh/low, CHOP, ADX, KER, Resampler 7TF
│   ├── sessions.py                     # ZoneInfo DST-aware: Asia, London, NY, KZ, Rollover, Weekend
│   ├── market_structure.py             # Swing Lifecycle (ACTIVE->SWEPT->BROKEN->EXPIRED), BOS/CHoCH, EQH/EQL
│   ├── ob_fvg_engine.py                # OB/FVG Lifecycle، امتیاز 0..100، فلگ Parity و A/B
│   ├── patterns.py                     # الگوی 1-2-3 (تفکیک pivot/confirm) + Flag بازنویسی‌شده (ایزوله)
│   ├── regime_engine.py                # طبقه‌بند رژیم 4حالته با هیسترزیس 2کندله
│   ├── strategies/
│   │   ├── base.py                     # BaseStrategy ABC
│   │   ├── s1_pip_smc.py               # پورت 1به‌1 هسته PIP Core 5.2 / 5.3 SMC + 1-2-3
│   │   ├── s2_asian_breakout.py        # شکست رنج آسیا (00:00-06:00 UTC) + ریتست M5 + فیلتر Judas
│   │   ├── s3_mean_reversion.py        # بازگشت به میانگین در رژیم RANGING
│   │   └── s4_trend_pullback.py        # روندگیر پولبک EMA20 / Donchian + Chandelier Trail
│   ├── microstructure.py               # Dynamic Spread Guard, Rollover Blackout, Triple Swap, Weekend Guard
│   ├── portfolio_risk.py               # Risk Engine 2.0، Portfolio Heat، سقف USD، همبستگی، رفع تعارض
│   ├── derisking_drift.py              # Stepped De-risking + PageHinkleyDown + Execution Drift Monitor
│   ├── execution_fsm.py                # ماشین حالت 5مرحله‌ای + گروه‌بندی دوپله TP1/TP2/SL
│   └── analytics.py                    # TradeStats (مبنای Net P/L), DrawdownState, MAE/MFE, Attribution
├── fundamental/                        # موتور اخبار و اقتصاد کلان بدون Lookahead
│   ├── models.py                       # EconomicEvent, MacroObservation, NewsGuardState, MacroBias
│   ├── calendar_client.py              # FinanceCalendar Build + Fallback (ForexFactory JSON / Sifting.io)
│   ├── fred_alfred.py                  # FRED/ALFRED Point-in-Time (output_type=4 + release dates)
│   ├── macro_proxies.py                # DXY ترکیبی زنده از فارکس + ΔDGS2 / pyfedwatch
│   ├── shock_feeds.py                  # GDELT 2.0 DOC API (15m, fail-open) + Fed Press RSS (60s, ETag)
│   └── macro_scorer.py                 # News Guard Windows + Surprise Z-Score + MacroBiasScore (-100..+100)
├── storage/
│   ├── schema.sql                      # DDL یکپارچه SQLite WAL
│   ├── db.py                           # Single-Writer Lock، PRAGMAها، Checkpoint ایمن و Backup آنلاین
│   └── repositories.py                 # CRUD اتمیک: positions, legs, executions, zones, oauth, macro, state
├── brokers/
│   ├── base.py                         # BrokerAdapter ABC
│   ├── replay_adapter.py               # شبیه‌ساز تیک‌به‌تیک Bid/Ask هم‌ارز با لایو
│   ├── ctrader_scaling.py              # تبدیل‌های خالص volume cents، moneyDigits، price/1e5، commission
│   ├── ctrader_oauth.py                # OAuth 2.0 Callback + تمدید خودکار اتمیک 20روزه
│   └── ctrader_adapter.py              # ترد Twisted + callFromThread + Heartbeat 8s + Rate Limit + Reconcile
├── backtest/
│   ├── dukascopy_loader.py             # dukascopy-python 7.0.0 -> فایل‌های هفتگی Parquet (Zstd)
│   ├── parity_check.py                 # گیت هم‌ترازی عددی S1 با CSV چارت TradingView (CP1-r2)
│   ├── walk_forward.py                 # 8-12 پنجره لغزان (3:1 IS/OOS) + WFE + Holdout تک‌لمسی
│   └── monte_carlo.py                  # Block Bootstrap (2000 تکرار، بلوک 5-10 روزه) + کالیبراسیون Drift
├── bot/
│   ├── handlers.py                     # aiogram v3: قفل ADMIN_ID، ماتریس 7TF، آمار، Kill Switch 2مرحله‌ای
│   ├── notifier.py                     # ارسال تفکیک‌شده Signal / Submitted / Broker Fill / Drift / Health
│   └── chart_snapshot.py               # mplfinance (Agg) در BytesIO + آزادسازی فوری حافظه
├── api/
│   ├── auth_tma.py                     # اعتبارسنجی HMAC-SHA256 رشته initData (سازگار با Bot API 8.0+) + JWT
│   └── server.py                       # FastAPI lifespan یکپارچه (Webhook تلگرام + WebSocket + sd_notify)
├── webapp/                             # Telegram Mini App + PWA (Vite + TypeScript + LWC v5)
│   ├── tsconfig.json                   # moduleResolution: "bundler"
│   ├── package.json                    # lightweight-charts@^5.2.1 + @tradingview/lwc-toolkit
│   └── src/
│       ├── main.ts                     # tg.ready(), requestFullscreen(), addToHomeScreen()
│       ├── chart/
│       │   ├── chartManager.ts         # Multi-Pane LWC v5 + addSeries + createSeriesMarkers
│       │   └── zonePrimitive.ts        # ISeriesPrimitive برای OB/FVG/Asian/SL-TP (HiDPI Safe)
│       └── ui/drawer.ts                # منوی کشویی لمسی 7TF، استراتژی‌ها، تقویم و ژورنال
├── scripts/
│   ├── setup_server.sh                 # اسکریپت خودکار Phase 0
│   ├── ctrader_oauth_init.py           # تبادل اولیه کد OAuth زیر 60 ثانیه
│   ├── audit_live_contracts.py         # ممیزی زنده ProtoOASymbol روی حساب واقعی
│   └── nightly_maintenance.py          # Checkpoint WAL + بکاپ آنلاین + ارسال به کانال خصوصی تلگرام
├── deploy/
│   ├── Caddyfile
│   └── pip-core.service
└── tests/                              # pytest کامل تمام فازها
```

---

## PHASE 0: زیرساخت DevOps روی سرور هتزنر آمریکا (`root`)

### ۰.۱ اسکریپت آماده‌سازی سرور (`scripts/setup_server.sh`)

> **تله امنیتی قبل از اجرا:** پیش از هرگونه تغییر در تنظیمات SSH، وجود کلید عمومی شما در `/root/.ssh/authorized_keys` باید بررسی شود تا دسترسی قطع نگردد.

```bash
#!/usr/bin/env bash
set -euo pipefail

# 1. Timezone UTC (حیاتی برای سشن‌ها، کندل‌ها و تقویم اقتصادی)
timedatectl set-timezone UTC
apt-get update && apt-get upgrade -y
apt-get install -y git curl wget jq sqlite3 ufw fail2ban build-essential ca-certificates gnupg \
    debian-keyring debian-archive-keyring apt-transport-https

# 2. Firewall UFW (فقط SSH, HTTP, HTTPS)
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
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
cat <<'EOF' > /etc/sysctl.d/99-pip-core.conf
vm.swappiness=10
vm.vfs_cache_pressure=50
EOF
sysctl --system

# 4. Cap journald RAM usage (حیاتی در سرور ۲ گیگابایتی)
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

# 5. Install Caddy v2 (اعمال chmod o+r حیاتی برای اجرای root)
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | tee /etc/apt/sources.list.d/caddy-stable.list
chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
chmod o+r /etc/apt/sources.list.d/caddy-stable.list
apt-get update && apt-get install -y caddy

# 6. Install uv + Python 3.12 (بدون نیاز به apt python)
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="/root/.local/bin:$PATH"
grep -q '/root/.local/bin' /root/.bashrc || echo 'export PATH="/root/.local/bin:$PATH"' >> /root/.bashrc
uv python install 3.12

# 7. Create project directories
mkdir -p /root/pip-core-53/{data,reports,logs} /root/backups/pip-core
```

### ۰.۲ فایل وابستگی‌های یکپارچه (`/root/pip-core-53/pyproject.toml`)

```toml
[project]
name = "pip-core-53"
version = "5.3.0"
requires-python = ">=3.12,<3.13"
dependencies = [
    "pydantic>=2.9,<3.0",
    "pydantic-settings>=2.6,<3.0",
    "pyyaml>=6.0.2",
    "numpy>=2.1,<3.0",
    "pandas>=2.2,<3.0",
    "pyarrow>=18.0",
    "httpx>=0.28,<1.0",
    "fastapi>=0.115,<1.0",
    "uvicorn[standard]>=0.32,<1.0",
    "aiogram>=3.15,<4.0",
    "PyJWT>=2.10,<3.0",
    "mplfinance>=0.12.10b0",
    "matplotlib>=3.9,<4.0",
    "ctrader-open-api==0.9.2",
    "twisted>=24.7",
    "pyOpenSSL>=24.2",
    "service-identity>=24.1",
    "dukascopy-python>=7.0.0",
    "fredapi>=0.5.2",
    "feedparser>=6.0",
]

[project.optional-dependencies]
fedwatch = ["pyfedwatch>=1.2.0"]

[dependency-groups]
dev = [
    "pytest>=8.3",
    "pytest-asyncio>=0.24",
    "ruff>=0.8",
    "mypy>=1.13",
]
```

> **تله Python 3.12 و `protobuf`:** هرگز پوشه‌ای به نام `google/` در پروژه نساز تا پکیج `google.protobuf` را Shadow نکند. پس از `uv sync` بلافاصله ایمپورت `ctrader_open_api` و `protobuf` را تست کن.

### ۰.۳ پیکربندی Caddy (`/etc/caddy/Caddyfile`) و سرویس `systemd` (`/etc/systemd/system/pip-core.service`)

```caddyfile
app.YOUR_DOMAIN.com {
    encode zstd gzip

    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }
    handle /ws/* {
        reverse_proxy 127.0.0.1:8000
    }
    handle /tg/webhook {
        reverse_proxy 127.0.0.1:8000
    }
    handle /ctrader/callback* {
        reverse_proxy 127.0.0.1:8000
    }
    handle {
        root * /root/pip-core-53/webapp/dist
        try_files {path} /index.html
        file_server
    }
}
```

```ini
[Unit]
Description=PIP Core 5.3 Multi-Strategy Trading Engine (FastAPI + aiogram + cTrader)
After=network-online.target caddy.service
Wants=network-online.target

[Service]
Type=notify
User=root
WorkingDirectory=/root/pip-core-53
EnvironmentFile=/root/pip-core-53/.env
ExecStart=/root/pip-core-53/.venv/bin/uvicorn api.server:app --host 127.0.0.1 --port 8000 --workers 1
Restart=on-failure
RestartSec=10
StartLimitIntervalSec=300
StartLimitBurst=5
WatchdogSec=30
TimeoutStartSec=90
MemoryHigh=750M
MemoryMax=1024M
OOMPolicy=kill
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

### ۰.۴ الگوی متغیرهای محیطی (`.env.example` — فایل `.env` با `chmod 600`)

```dotenv
PIP_ENV=DEMO                          # BACKTEST | DEMO | SHADOW | LIVE
DB_PATH=/root/pip-core-53/data/demo_ledger.db
LOG_LEVEL=INFO

# cTrader Open API
CTRADER_CLIENT_ID=
CTRADER_CLIENT_SECRET=
CTRADER_REDIRECT_URI=https://app.YOUR_DOMAIN.com/ctrader/callback
CTRADER_ACCOUNT_ID=
CTRADER_ACCOUNT_MODE=HEDGING          # HEDGING | NETTING

# Telegram & Mini App
TELEGRAM_BOT_TOKEN=
TELEGRAM_ADMIN_ID=
TELEGRAM_BACKUP_CHANNEL_ID=
TELEGRAM_WEBHOOK_SECRET=              # 32-byte random hex
WEBAPP_URL=https://app.YOUR_DOMAIN.com

# Fundamental APIs
FRED_API_KEY=
FINANCECALENDAR_API_KEY=
SIFTING_API_KEY=

# Hard Safety Caps (غیرقابل نقض توسط کد استراتژی)
HARD_MAX_DAILY_LOSS_PCT=2.5
HARD_MAX_DRAWDOWN_PCT=8.0             # در مرحله Micro-Live روی 5.0 تنظیم شود
HARD_MAX_PORTFOLIO_HEAT_PCT=3.0
HARD_MAX_SYMBOL_HEAT_PCT=1.5
HARD_MAX_USD_EXPOSURE_PCT=2.0
```

### Exit Gate (PHASE 0)
- `timedatectl | grep -i UTC` ← باید `UTC` باشد.
- `free -m` ← رم مصرفی پایه `< 220 MB` و `Swap == 2048 MB`.
- `cat /etc/systemd/journald.conf.d/99-pip-cap.conf` ← تأیید `RuntimeMaxUse=64M`.
- `bash -n scripts/setup_server.sh && uv sync && uv run python -c "from ctrader_open_api import Client, Protobuf, TcpProtocol, EndPoints; import aiogram, fastapi, dukascopy_python, mplfinance"` ← خروج با کد `0`.
- `curl -I https://app.YOUR_DOMAIN.com` ← گواهی TLS معتبر از Caddy.

---

## PHASE 1: دیتابیس SQLite WAL + پورت ۱به‌۱ هسته `S1` و Parity Gate با TradingView

### ۱.۱ قوانین و اسکیمای یکپارچه SQLite WAL (`storage/schema.sql`)

**قواعد اجباری اتصال در `storage/db.py`:**
- هر اتصال در زمان بازشدن اجرا می‌کند: `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA cache_size=-16000;`.
- **معماری تک‌نویسنده (Single-Writer Lock):** تمام نوشتن‌ها و `PRAGMA wal_checkpoint(TRUNCATE)` شبانه (`22:15 UTC`) منحصراً از طریق یک قفل/صف نویسنده واحد عبور می‌کنند تا خطای `SQLITE_BUSY` ناشی از هم‌زمانی Checkpoint رخ ندهد. اتصالات خواندنی FastAPI با `PRAGMA query_only=ON; PRAGMA wal_autocheckpoint=0;` باز شده و بلافاصله بسته می‌شوند تا از **Checkpoint Starvation** جلوگیری شود.
- بکاپ شبانه ساعت `22:20 UTC` منحصراً با API آنلاین `src_conn.backup(dst_conn)` (یا `sqlite3 "$SRC" ".backup '$DST'"`) انجام می‌شود؛ هرگز از `cp` روی فایل زنده استفاده نکن.
- دیتابیس‌های `backtest.db`، `demo_ledger.db`، `shadow_live.db` و `live_ledger.db` کاملاً از هم جدا هستند.

```sql
CREATE TABLE IF NOT EXISTS positions (
    position_group_id TEXT PRIMARY KEY,      -- e.g. P53-S1-000001
    strategy_id TEXT NOT NULL,               -- S1_SMC | S2_ASIAN | S3_MR | S4_TREND
    symbol TEXT NOT NULL,
    direction INTEGER NOT NULL,              -- 1=LONG, -1=SHORT
    setup_source TEXT NOT NULL,              -- OB+ | OB- | 123 | ASIAN_BO | MR | TREND
    fsm_state TEXT NOT NULL,                 -- IDLE|ENTRY_PENDING|POSITION_OPEN|EXIT_PENDING|POSITION_CLOSED
    planned_entry REAL NOT NULL,
    actual_entry REAL,
    stop_loss REAL NOT NULL,
    tp1_price REAL NOT NULL,
    tp2_price REAL,
    planned_qty_cents INTEGER NOT NULL,
    actual_qty_cents INTEGER DEFAULT 0,
    closed_qty_cents INTEGER DEFAULT 0,
    planned_risk_acct REAL NOT NULL,
    initial_risk_acct REAL,                  -- قفل‌شده یک‌بار پس از actual_entry
    risk_locked INTEGER DEFAULT 0,
    counted_today INTEGER DEFAULT 0,         -- فقط پس از Fill واقعی و تطابق روز
    submit_ts_ms INTEGER NOT NULL,
    entry_ts_ms INTEGER,
    exit_ts_ms INTEGER,
    holding_minutes REAL DEFAULT 0.0,
    tp1_executed INTEGER DEFAULT 0,
    tp1_actual_price REAL,
    tp2_executed INTEGER DEFAULT 0,
    tp2_actual_price REAL,
    sl_executed INTEGER DEFAULT 0,
    sl_actual_price REAL,
    weighted_avg_exit REAL,
    gross_pl REAL DEFAULT 0.0,
    total_commission REAL DEFAULT 0.0,
    total_swap REAL DEFAULT 0.0,
    pnl_conv_fee REAL DEFAULT 0.0,
    net_pl REAL DEFAULT 0.0,                 -- مبنای انحصاری WinRate / PF / Expectancy / R
    final_r_multiple REAL,
    final_result TEXT DEFAULT 'OPEN',        -- OPEN | WIN | LOSS | BE
    exit_reason TEXT DEFAULT '',             -- TP1+TP2 | TP1+SL | SL | MAXHOLD | KILL_SWITCH
    mae_r REAL DEFAULT 0.0,
    mfe_r REAL DEFAULT 0.0,
    regime_at_entry TEXT,
    chop_at_entry REAL,
    adx_at_entry REAL,
    session_name TEXT,
    weekday_utc INTEGER,                     -- 0=Mon..6=Sun
    macro_bias_score REAL,
    mins_to_tier1_news INTEGER,
    spread_at_entry REAL,
    entry_slippage_pts REAL,
    ob_score REAL,
    fvg_confluence INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS position_legs (
    client_order_id TEXT PRIMARY KEY,        -- max 50 chars: P53-S1-000001-L1
    position_group_id TEXT NOT NULL REFERENCES positions(position_group_id),
    leg_tag TEXT NOT NULL,                   -- L1_TP1 | L2_TP2 | SINGLE
    broker_order_id INTEGER,
    broker_position_id INTEGER,
    target_qty_cents INTEGER NOT NULL,
    filled_qty_cents INTEGER DEFAULT 0,
    target_tp REAL,
    target_sl REAL NOT NULL,
    status TEXT NOT NULL,                    -- SUBMITTED|OPEN|CLOSED|REJECTED|CANCELLED
    reject_reason TEXT
);

CREATE TABLE IF NOT EXISTS executions (
    broker_deal_id INTEGER PRIMARY KEY,      -- ProtoOADeal.dealId (ضدتکرار قطعی)
    position_group_id TEXT REFERENCES positions(position_group_id),
    broker_position_id INTEGER,
    client_order_id TEXT,
    leg_tag TEXT,
    trade_side TEXT NOT NULL,                -- BUY | SELL
    exec_type TEXT NOT NULL,                 -- ENTRY | TP1 | TP2 | SL | MAXHOLD | MANUAL
    exec_price REAL NOT NULL,
    volume_cents INTEGER NOT NULL,
    is_closing INTEGER NOT NULL,             -- 0 | 1
    gross_profit REAL DEFAULT 0.0,
    commission REAL DEFAULT 0.0,
    swap REAL DEFAULT 0.0,
    pnl_conv_fee REAL DEFAULT 0.0,
    net_profit REAL DEFAULT 0.0,
    exec_ts_ms INTEGER NOT NULL,
    is_orphan INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS active_zones (
    zone_id TEXT PRIMARY KEY,
    zone_type TEXT NOT NULL,                 -- OB | FVG | HTF_FVG | SWING | EQ_LIQ
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction INTEGER NOT NULL,
    top REAL NOT NULL,
    bottom REAL NOT NULL,
    state TEXT NOT NULL,                     -- CREATED|ACTIVE|MITIGATED|SWEPT|BROKEN|INVALIDATED|EXPIRED
    meta_json TEXT NOT NULL,
    created_bar_ts INTEGER NOT NULL,
    updated_bar_ts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS economic_events (
    event_uid TEXT PRIMARY KEY,
    source TEXT NOT NULL,                    -- financecalendar | forexfactory | sifting | archive
    name TEXT NOT NULL,
    series_code TEXT,
    country TEXT NOT NULL,
    currency TEXT NOT NULL,
    impact TEXT NOT NULL,                    -- HIGH | MEDIUM | LOW
    tier INTEGER NOT NULL,                   -- 1 | 2 | 3
    release_at_utc INTEGER NOT NULL,
    available_at_utc INTEGER NOT NULL,       -- قفل ضدLookahead
    forecast REAL,
    previous REAL,
    revised_previous REAL,
    actual REAL,
    surprise_z REAL,
    unit TEXT
);

CREATE TABLE IF NOT EXISTS macro_observations (
    series_id TEXT NOT NULL,                 -- DFII10 | DFII5 | DGS10 | DGS2 | T10YIE | FEDFUNDS | DXY
    observation_date TEXT NOT NULL,          -- YYYY-MM-DD
    vintage_date TEXT NOT NULL,              -- YYYY-MM-DD (ALFRED)
    available_at_utc INTEGER NOT NULL,       -- قفل ضدLookahead: <= tick_utc
    value REAL NOT NULL,
    PRIMARY KEY (series_id, observation_date, vintage_date)
);

CREATE TABLE IF NOT EXISTS oauth_tokens (
    env TEXT PRIMARY KEY,                    -- DEMO | LIVE
    access_token TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    expires_at_utc INTEGER NOT NULL,
    updated_at_utc INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_ts_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS equity_snapshots (
    ts_ms INTEGER PRIMARY KEY,
    balance REAL NOT NULL,
    equity REAL NOT NULL,
    peak_equity REAL NOT NULL,
    cur_abs_dd REAL NOT NULL,
    cur_pct_dd REAL NOT NULL,
    portfolio_heat_pct REAL NOT NULL,
    regime TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exec_group ON executions(position_group_id);
CREATE INDEX IF NOT EXISTS idx_econ_release ON economic_events(release_at_utc, currency, tier);
CREATE INDEX IF NOT EXISTS idx_macro_avail ON macro_observations(series_id, available_at_utc);
```

### ۱.۲ کد مرجع دقیق اندیکاتورها (رفع ۳ تله Parity با TradingView)

> **هشدار:** از `pandas.ewm()` یا `TA-Lib` برای `ATR` و `EMA` استفاده نکن! `TA-Lib` کندل `0` را `NaN` می‌گذارد (تفاوت ۱ کندلی)، `pandas.ewm` از کندل `0` بدون SMA شروع می‌کند، و مقایسه تساوی در پیوت‌های Pine Script نامتقارن است (`>=` به چپ، `>` به راست). کد مرجع دقیق زیر را در `core/indicators.py` قرار بده:

```python
from typing import Optional

def tv_tr(highs: list[float], lows: list[float], closes: list[float]) -> list[float]:
    if not closes:
        return []
    tr = [highs[0] - lows[0]]  # دقیقاً معادل ta.tr(true) در کندل 0 تریدینگ‌ویو
    for i in range(1, len(closes)):
        tr.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        ))
    return tr

def tv_rma(src: list[float], length: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(src)
    if len(src) < length or length <= 0:
        return out
    alpha = 1.0 / length
    out[length - 1] = sum(src[:length]) / length
    for i in range(length, len(src)):
        prev = out[i - 1]
        assert prev is not None
        out[i] = alpha * src[i] + (1.0 - alpha) * prev
    return out

def tv_ema(src: list[float], length: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(src)
    if len(src) < length or length <= 0:
        return out
    alpha = 2.0 / (length + 1.0)
    out[length - 1] = sum(src[:length]) / length
    for i in range(length, len(src)):
        prev = out[i - 1]
        assert prev is not None
        out[i] = alpha * src[i] + (1.0 - alpha) * prev
    return out

def tv_pivothigh(highs: list[float], left: int, right: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(highs)
    for i in range(left + right, len(highs)):
        c = i - right
        cand = highs[c]
        if all(cand >= highs[j] for j in range(c - left, c)) and all(
            cand > highs[j] for j in range(c + 1, i + 1)
        ):
            out[i] = cand
    return out

def tv_pivotlow(lows: list[float], left: int, right: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(lows)
    for i in range(left + right, len(lows)):
        c = i - right
        cand = lows[c]
        if all(cand <= lows[j] for j in range(c - left, c)) and all(
            cand < lows[j] for j in range(c + 1, i + 1)
        ):
            out[i] = cand
    return out
```

### ۱.۳ پورت دقیق هسته `S1` (PIP 5.2 / 5.3) و Resampler هفت تایم‌فریم (`1m, 5m, 15m, 1H, 4H, 1D, 1M`)

1. **موتور ۷ تایم‌فریم بدون Repaint:** ساخت کندل‌های `1m, 5m, 15m, 1H, 4H, 1D, 1M` از روی یک جریان کندل/تیک واحد با انتشار صرفاً در بسته‌شدن کندل (`closed_bar_only`) و تشخیص صریح داده ناکافی در `1M` (زمانی که تاریخچه `< emaSlowLen`). فیلتر هم‌راستایی `use_mtf_confluence` پیش‌فرض `False` است (تست A/B در Phase 4).
2. **سشن‌های IANA (`core/sessions.py`):** با `zoneinfo.ZoneInfo`: آسیا (`00:00–06:00 Asia/Tokyo`)، لندن (`08:00–16:30 Europe/London`)، نیویورک (`09:30–16:00 America/New_York`)، KZ لندن (`07:00–09:00 Europe/London`)، KZ نیویورک (`07:00–09:00 America/New_York`). امتیاز سشن: `5.0` در KZ، `2.0` سایر سشن‌ها، `0.0` خارج از سشن.
3. **اردر بلاک (OB)، FVG و فرمول امتیاز ۱۰۰تایی:**
   - ترتیب پیش‌فرض: ارزیابی OB پیش از FVG (`ob_include_same_bar_fvg=False` — قابلیت A/B در Phase 4).
   - جابه‌جایی صعودی: `close > open` و `(close - open) > atr * 1.0` و `close > high[1]` (نزولی متقارن)؛ جستجوی آخرین کندل مخالف در `obLookback=20`.
   - فرمول امتیاز OB (کیفیت نسبی ناحیه است، نه احتمال آماری برد):
     $$\text{Score}_{\text{base}} = \min\!\left(90,\; P_{\text{HTF}} + \frac{\min(\text{disp}/\text{ATR},\, 3.0)}{3.0}\times 20 + 15\cdot\mathbb{I}_{\text{struct}} + 10\cdot\mathbb{I}_{\text{sweep}} + 15\cdot\mathbb{I}_{\text{fvg}} + B_{\text{sess}}\right)$$
     $$\text{Score}_{\text{fresh}} = 10 \cdot \max\!\left(0,\, 1 - \frac{\text{bar\_idx} - \text{ob\_bar}}{200}\right), \qquad \text{Score}_{\text{final}} = \text{Score}_{\text{base}} + \text{Score}_{\text{fresh}}$$
     با $P_{\text{HTF}} \in \{25, 10, 0\}$، مهلت ساختار و جارو `5` کندل و حداقل امتیاز ورود `minOBScore = 55`.
4. **سوئیچ‌های تفکیک حالت Parity در برابر تولید (`CORE_5_3`):**
   - حالت `PARITY_5_2` (صرفاً برای اجرای `parity_check.py`): `legacy_allow_birth_bar_touch=True`, `swing_unified_lifecycle=False`, `fvg_monotonic_fill=False`.
   - حالت `CORE_5_3` (تولید و تمام تست‌های بعدی):
     - `legacy_allow_birth_bar_touch=False` (الزام `bar_idx > ob.created_bar` برای حذف لمس کاذب در کندل تولد OB + شمارش `retest_count`).
     - `swing_unified_lifecycle=True`: چرخه عمر واحد `SwingPoint` (`ACTIVE -> SWEPT -> BROKEN -> EXPIRED`) + تشخیص `EQH/EQL` با تلرانس `eq_tol_ticks * tick_size` و تفکیک `BSL/SSL` و `Internal/External`.
     - `fvg_monotonic_fill=True`: یکنواخت‌سازی `fill_pct = max(fill_pct, current_fill)` + چرخه عمر `CREATED -> ACTIVE -> MITIGATED -> INVALIDATED` + `Consecutive FVG` و `HTF FVG`.
     - الگوی `1-2-3`: تفکیک `pivot_bar = bar_idx - fractal_len` از `confirm_bar = bar_idx` و ریست بدون اتلاف ۱ کندل.
     - الگوی `Flag`: بازنویسی با معیارهای واقعی (`pole_strength`, `retracement_pct` نسبت به بازه میله، `consolidation_bars`, `channel_bounds`, `breakout_confirm`, `volume_confirm`) با قفل سخت `flag_trade_enabled=False` تا قبولی در Phase 4.
5. **آمار `TradeStats` و `DrawdownState`:** کلیه شاخص‌های `Win Rate`, `Profit Factor`, `Expectancy`, `Avg Win/Loss`, `Avg R`, `Consec Wins/Losses` منحصراً بر مبنای `net_pl` پوزیشن‌های کامل‌شده (تفکیک `WIN > 1e-8`, `LOSS < -1e-8`, `BE` بین این دو)؛ به‌روزرسانی کاملاً مستقل `max_abs_dd` و `max_pct_dd` همراه با `max_dd_duration` و `max_recovery_bars`.

### Exit Gate (PHASE 1 — Parity Gate اجباری)
- تست واحد اندیکاتورها (`tests/test_parity_s1.py`):
  - روی بردار TR `[635.39, 1053.91, 814.65, 1185.59, 1577.59, 617.65, 752.83, 548.00]` مقدار `tv_rma(tr, 7)[6]` باید دقیقاً برابر `948.23` ($\pm 0.01$) باشد.
  - روی `[10, 12, 12, 11, 10]` با `left=2, right=2`، تابع `tv_pivothigh` باید دقیقاً در اندیس `4` مقدار `12` برگرداند.
- تست SQLite WAL: تأیید `journal_mode == 'wal'`، اجرای هم‌زمان خواننده + نویسنده + `wal_checkpoint(TRUNCATE)` بدون `SQLITE_BUSY` و تست `sqlite3.backup()`.
- تست Parity روی فایل CSV صادراتی `GOLD 15m` از TradingView در حالت `PARITY_5_2`: تطابق تعداد پوزیشن‌ها، تفکیک `OB / 123`، تعداد `TP1 / TP2 / SL` و سود خالص با گزارش تأییدشده `CP1-r2` ($\Delta \le 0.05$ دلار و `is_orphan == 0`).

---

## PHASE 2: موتور فاندامنتال و داده‌های کلان بدون Lookahead Bias (`fundamental/`)

### ۲.۱ مشخصات دقیق APIها و تله‌های واقعی (راستی‌آزمایی‌شده برای ۲۰۲۶)

| منبع | اندپوینت و احراز هویت | سقف نرخ و زمان‌بندی | تله‌های واقعی و قواعد ضدخطا |
| :--- | :--- | :--- | :--- |
| **FinanceCalendar Build ($9.99/mo)** | `GET https://www.financecalendar.com/wp-json/fc/v1/calendar` و `/changes` با هدر `X-API-Key` (هرگز در URL نباشد) | 100,000 req/day؛ هر درخواست حداکثر **۹۲ روز** و **۵۰۰ ردیف**. پولینگ عادی هر ۶ ساعت؛ پولینگ سریع هر **۱۵–۳۰ ثانیه** فقط از `T-1m` تا `T+5m` پیرامون Tier-1 | `actual/consensus/prior` ممکن است `null` یا رشته واحددار مثل `"3.7 % y/y"` باشد (استخراج عدد با Regex). روی `HTTP 409 Conflict` صفحه‌بندی را از اول شروع کن. روی `429` هدر `Retry-After` را رعایت کن. **محدودیت PIT:** اندپوینت `/history/observations` نسخه بازنگری‌شده فعلی را می‌دهد؛ پس برای بک‌تست کلان از FRED/ALFRED و برای تقویم تاریخی از آرشیو پاک‌سازی‌شده استفاده کن |
| **ForexFactory Weekly JSON ($0 — Fallback)** | `GET https://nfs.faireconomy.media/ff_calendar_thisweek.json` (بدون کلید) | **کش اجباری حداقل ۳ ساعت** (محدودیت سخت IP روی هر ۴ فرمت) | **فاقد `actual` و `event_id`** — صرفاً برای زمان‌بندی قفل قبل از خبر. قبل از `json.loads` هدر `Content-Type` و نبود `<!DOCTYPE html>` (`Request Denied`) را بررسی کن |
| **Sifting.io ($0 — Fallback US)** | `GET /v1/fnd/economic-calendar` با هدر `X-API-Key` | 30 req/min و 5,000 req/day؛ ۲۵ رویداد آمریکا با زمان RFC 3339 UTC | مکمل رایگان جهت راستی‌آزمایی زمان انتشار رویدادهای آمریکا |
| **FRED / ALFRED ($0)** | `GET https://api.stlouisfed.org/fred/series/observations?file_type=json&api_key=...` | 120 req/min؛ سری‌ها: `DFII10`, `DFII5`, `DGS10`, `DGS2`, `T10YIE`, `T10Y2Y`, `FEDFUNDS`, `CPIAUCSL` | در بک‌تست حتماً `output_type=4` (Initial Release Only) + `realtime_start=1776-07-04&realtime_end=9999-12-31` و `/fred/release/dates` استفاده شود. رشته `"."` در FRED معادل `None` است نه `0.0`. برای سری‌های روزانه خزانه، `available_at_utc` روی `22:00 UTC` همان روز قفل شود |
| **DXY زنده + انتظارات فد ($0)** | محاسبه محلی از فید cTrader + `ΔDGS2` (و اختیاری `pyfedwatch`) | لحظه‌ای روی تیک‌ها | فرمول دقیق DXY ترکیبی: $\text{DXY} = 50.14348112 \times \text{EURUSD}^{-0.576} \times \text{USDJPY}^{0.136} \times \text{GBPUSD}^{-0.119} \times \text{USDCAD}^{0.091} \times \text{USDSEK}^{0.042} \times \text{USDCHF}^{0.036}$ |
| **GDELT DOC 2.0 + Fed RSS ($0)** | `https://api.gdeltproject.org/api/v2/doc/doc` (`mode=TimelineTone`, `format=json`, `timespan=24h`) و `https://www.federalreserve.gov/feeds/press_all.xml` | GDELT هر ۱۵ دقیقه (سقف ~۱ req در ۵ ثانیه، تایم‌اوت ۵ ثانیه، **Fail-Open**)؛ Fed RSS هر ۶۰ ثانیه با `ETag` | **تله بحرانی GDELT:** گاهی خطا را با `HTTP 200` و متن غیر-JSON برمی‌گرداند؛ حتماً با `try/except JSONDecodeError` محافظت شود |

### ۲.۲ قواعد کمی همگام‌سازی فاندامنتال با موتور معاملات (`fundamental/macro_scorer.py`)

1. **پنجره‌های News Guard (روی ارزهای درگیر نماد؛ `USD` برای `XAUUSD`):**
   - **Tier-1 (`FOMC, NFP, US CPI, Core PCE`):** قفل ورود جدید از `T - 30 min`؛ پوزیشن‌های باز با سود شناور `< 0.5R` در `T - 5 min` بسته یا نصف شوند؛ بازگشایی ورود پس از `T + 15 min` منوط به عادی‌شدن اسپرد (`<= 2.0x` میانه سشن) و بسته‌شدن اولین کندل `M15`.
   - **Tier-2 (`GDP, Retail Sales, ISM Mfg/Svc PMI, PPI, Jobless Claims`):** قفل ورود از `T - 15 min` تا `T + 10 min`.
2. **غافلگیری استانداردشده (Surprise Z-Score):**
   $$S_{k,t} = \frac{A_{k,t} - F_{k,t}}{\hat{\sigma}_{k,t-1}}$$
   انحراف معیار $\hat{\sigma}_{k,t-1}$ منحصراً روی تاریخچه *پیش از* زمان $t$ (حداقل ۸ انتشار قبلی) محاسبه شود. اگر $|S_{k,t}| \ge 1.5$، وضعیت `POST_NEWS_SHOCK` به مدت ۲ تا ۴ ساعت ورودهای خلاف جهت غافلگیری را مسدود می‌کند.
3. **امتیاز سوگیری کلان (`MacroBiasScore` بین `-100` تا `+100`) — ترمز سرعت نه دیوار مطلق:**
   - به دلیل کاهش همبستگی ماهانه طلا با `DFII10` به `-0.33` در ۲۰۲۳–۲۰۲۶، امتیاز بر تغییرات کوتاه‌مدت (۵روزه/درون‌روزی) بنا می‌شود: ۴۰٪ تغییرات `DFII10` و شیب `DFII5 - DFII10` + ۳۰٪ مومنتوم درون‌روزی `DXY` + ۲۰٪ تغییر ۵روزه `DGS2`/FedWatch + ۱۰٪ جهش لحن GDELT و Fed RSS.
   - **اعمال در اجرا:** سیگنال هم‌جهت یا خنثی (`[-35, +35]`): ضریب ریسک `1.0x`. سیگنال خلاف سوگیری قوی (`|score| > 35`): مسدود نمی‌شود، بلکه ضریب ریسک **`0.5x`** شده و کف امتیاز OB در `S1` از `55` به **`70`** افزایش می‌یابد.

### Exit Gate (PHASE 2)
- `uv run pytest tests/test_fundamental_pit.py -v`: اثبات صفر نشت Lookahead (`available_at_utc <= tick_utc`)، مدیریت خطای `"."` در FRED، مدیریت HTML خطای ForexFactory و `HTTP 200` غیر-JSON در GDELT، مدیریت `409 Conflict` و صحت محاسبه `Surprise Z-Score`.

---

## PHASE 3: موتور رژیم بازار، سبد ۴ استراتژی، ریسک پورتفولیو، میکروساختار و Drift

### ۳.۱ طبقه‌بند رژیم برخط با هیسترزیس ۲کندله (`core/regime_engine.py`)

محاسبه روی کندل‌های بسته‌شده `H1` (ساختاری) و `M15` (تاکـتیکی):

$$\text{CHOP}_t(14) = 100 \times \frac{\log_{10}\!\left(\frac{\sum_{i=0}^{13} \text{TR}_{t-i}}{\max_{0\le i<14}(H_{t-i}) - \min_{0\le i<14}(L_{t-i})}\right)}{\log_{10}(14)}, \qquad \text{KER}_t(10) = \frac{|C_t - C_{t-10}|}{\sum_{i=0}^{9} |C_{t-i} - C_{t-i-1}|}$$

*(گارد مخرج صفر اجباری: اگر مخرج `CHOP` صفر بود `100.0` و اگر مخرج `KER` صفر بود `0.0` برگردانده شود.)*

- **`TRENDING`:** ورود با `ADX(14) >= 25`, `CHOP(14) <= 45`, `KER(10) >= 0.35`؛ خروج با `CHOP(14) > 55` یا `ADX(14) < 20`.
- **`RANGING`:** ورود با `CHOP(14) >= 61.8`, `ADX(14) <= 22`, `ATR_Pct_Rank(100) <= 65%`؛ خروج با `CHOP(14) < 50` یا `ATR_Pct_Rank(100) > 75%`.
- **`HIGH_VOL_BREAKOUT`:** ورود با `ATR_Pct_Rank(100) >= 80%`, `CHOP(14) <= 38.2`, `KER(10) >= 0.45`.
- **هیسترزیس:** تغییر بین سه رژیم بالا نیازمند **۲ کندل بسته‌شده پیاپی** در شرایط جدید است؛ ورود به **`BLACKOUT`** (خبر Tier-1/2، رول‌اوور، اسپرد بحرانی، گپ جمعه) **آنی و با ۰ کندل تأخیر** اعمال می‌شود.

### ۳.۲ ماتریس کانونیک فعال‌سازی سبد ۴ استراتژی (`config/strategies.yaml`)

| رژیم بازار | `S1_SMC` (`M15/H1`) | `S2_ASIAN` (`M5`) | `S3_MR` (`M15`) | `S4_TREND` (`M15/H1`) |
| :--- | :--- | :--- | :--- | :--- |
| **`TRENDING`** | Primary (`1.0x`) | Secondary (`0.5x`، هم‌جهت روزانه) | Disabled (`0.0x`) | Primary (`1.0x`) |
| **`RANGING`** | Disabled (`0.0x`) | Disabled (`0.0x`) | Primary (`1.0x`) | Disabled (`0.0x`) |
| **`HIGH_VOL_BREAKOUT`** | Secondary (`0.5x`) | Primary (`1.0x`) | Disabled (`0.0x`) | Secondary (`0.5x`) |
| **`BLACKOUT`** | Halt (`0.0x`) | Halt (`0.0x`) | Halt (`0.0x`) | Halt (`0.0x`) |

**مشخصات اجرایی `S2`، `S3` و `S4` (در کنار `S1` از Phase 1):**
- **`S2_ASIAN` (`s2_asian_breakout.py` — ویژه `XAUUSD/GBPUSD/EURUSD`):**
  1. ثبت `asia_high` و `asia_low` کامل (با سایه‌ها) در `00:00–06:00 UTC`.
  2. ۴ فیلتر پرش روزانه: نبود خبر High-Impact در آسیا/ساعت اول لندن، عرض رنج کوچک‌تر از فضای لازم برای هدف `2R` نباشد و از `5 * median_spread` کوچک‌تر نباشد، نبود مانع کلیدی روزانه بلافاصله در مسیر شکست.
  3. ورود دومرحله‌ای تا حداکثر **۹۰ دقیقه پس از گشایش لندن**: کلوز `M5` بیرون مرز حداقل `spread + 1 tick` $\rightarrow$ پولبک (Retest) به مرز $\rightarrow$ کلوز کندل ریجکشن `M5` در جهت شکست.
  4. **فیلتر Judas Swing:** حداکثر ۱ جهت در روز؛ کلوز کندل `M5` دوباره داخل محدوده آسیا، آن جهت را تا پایان روز باطل (و پوزیشن باز را فوراً خارج) می‌کند.
  5. SL به اندازه اسپرد پشت کف/سقف ریتست؛ خروج ۵۰٪ در `1R` و انتقال SL به Breakeven **صرفاً پس از لمس `1R`**؛ هدف دوم `2R` یا سطح HTF علامت‌گذاری‌شده پیش از ورود.
- **`S3_MR` (`s3_mean_reversion.py`):** منحصراً در `RANGING`؛ برخورد به باند بیرونی `Bollinger(20, 2.0)` + جاروی سقف/کف داخلی یا `RSI(14) > 70 / < 30` + کندل برگشتی تأییدشده؛ SL برابر `1.0 ATR` پشت سایه؛ خروج ۶۰٪ در `EMA(20)` و ۴۰٪ در باند مقابل؛ Time Stop پس از ۱۶ کندل `M15` یا خروج از `RANGING`.
- **`S4_TREND` (`s4_trend_pullback.py`):** هم‌راستایی `H1+H4` با `ADX > 28`، `CHOP < 38.2` و نبود خلاف‌جهت شدید `MacroBias`؛ پولبک کم‌عمق به `EMA(20)` یا شکست `Donchian(20)` پس از فشردگی؛ SL برابر `1.5 ATR` یا آخرین سوئینگ؛ خروج ۵۰٪ در `1.5R` و ۵۰٪ با Chandelier Trailing (`2.5 ATR`).

### ۳.۳ ریسک پورتفولیو، ۴ قفل میکروساختار، Stepped De-risking و Page-Hinkley Drift

1. **سقف‌های پورتفولیو (`core/portfolio_risk.py`):**
   - بودجه پایه استراتژی‌ها: `S1: 35%`, `S2: 25%`, `S4: 25%`, `S3: 15%`، تعدیل‌شده با نسبت معکوس `ATR(14) / ATR_avg(60)` محدود به `[0.6, 1.25]`.
   - `Portfolio Heat <= 3.0%`؛ `Symbol Heat <= 1.5%`؛ **سقف مواجهه خالص یک‌طرفه `USD <= 2.0%`** (`+XAU/-USD` و `+EUR/-USD` هر دو `-USD` جمع می‌شوند).
   - ماتریس همبستگی لغزان ۶۰کندله `H1`: در صورت $|\rho| > 0.70$ در جهت هم‌ارز ریسک، حجم سیگنال دوم در $(1 - 0.5|\rho|)$ ضرب می‌شود.
   - رفع تعارض روی یک نماد: دو سیگنال هم‌زمان متضاد $\rightarrow$ `cancel_both`. سیگنال مخالف هنگام بازبودن پوزیشن $\rightarrow$ بدون هج، ولی اگر پوزیشن باز در سود `>= 0.8R` است، انتقال SL به Breakeven.
2. **۴ قفل میکروساختار (`core/microstructure.py`):**
   - **Dynamic Spread Guard:** مسدودسازی اگر `spread > 2.5 * session_median_60bar` یا `spread > 0.12 * sl_dist` یا (روی `XAUUSD`) `spread > 0.50 USD`.
   - **Rollover Blackout:** قفل کامل از `16:45` تا `18:30 America/New_York` (توقف `17:00–18:00 ET` و گشایش اسپرد طلا در `21:00–23:00 UTC`).
   - **Triple Swap Guard:** خواندن `swapLong`, `swapShort`, `swapRollover3Days` از `ProtoOASymbol` (چهارشنبه برای `XAUUSD`/اصلی‌های T+2؛ پنج‌شنبه برای `USDCAD` با T+1). از `15:00 ET` روز سه‌برابر، تعویق ورودهای خرید با هزینه ۳برابری `> 0.15R` و گزینه کاهش ۵۰٪ حجم خریدهای سوئینگ کم‌سود در `16:50 ET`.
   - **Weekend Gap Guard:** جمعه `19:30 UTC` قفل ورود جدید؛ `20:30 UTC` بستن کامل `S2/S3`؛ `21:45 UTC` بستن یا نصف‌کردن `S1/S4` با سود `< 1.5R`.
3. **Stepped De-risking (کاهش ریسک پلکانی با هیسترزیس بازگشت):**
   - افت `0.0%..3.0%` $\rightarrow$ `1.00x` (`Heat <= 3.0%`).
   - افت `3.0%..5.0%` $\rightarrow$ `0.70x` (`Heat <= 2.0%`, کف OB `65`)؛ بازگشت فقط زیر `2.0%` + ۳ معامله متوالی بدون نقض.
   - افت `5.0%..8.0%` $\rightarrow$ `0.40x` (`Heat <= 1.0%`, منع خلاف `MacroBias`)؛ بازگشت فقط زیر `3.5%` یا بازیابی ۵۰٪ افت در `>= 10` معامله.
   - افت `>= 8.0%` (یا `>= 5.0%` در Micro-Live، یا افت روزانه `>= 2.5%`) $\rightarrow$ `0.00x (SAFE_HALT)`؛ **بازگشت خودکار ممنوع** (صرفاً دستی دومرحله‌ای در تلگرام).
4. **پایشگر فرسودگی Page-Hinkley (`core/derisking_drift.py`):**
   اجرای مستقل به ازای هر `strategy_id` روی جریان `final_r_multiple`:

   $$\bar{x}_n = \bar{x}_{n-1} + \frac{x_n - \bar{x}_{n-1}}{n}, \qquad U_n = \max\!\left(0,\; \alpha U_{n-1} + (\bar{x}_n - x_n - \delta)\right)$$

   ```python
   class PageHinkleyDown:
       """تشخیص افت ساختاری میانگین R-Multiple یک استراتژی."""
       def __init__(self, min_instances: int = 30, delta: float = 0.05, threshold: float = 8.0, alpha: float = 0.9999) -> None:
           self.min_instances = min_instances
           self.delta = delta
           self.threshold = threshold   # در Phase 4 برای هر استراتژی با Block Bootstrap کالیبره شود
           self.alpha = alpha
           self.reset()

       def reset(self) -> None:
           self.n: int = 0
           self.mean: float = 0.0
           self.sum_down: float = 0.0
           self.drift_detected: bool = False

       def update(self, r_multiple: float) -> bool:
           self.n += 1
           self.mean += (r_multiple - self.mean) / self.n
           self.sum_down = max(0.0, self.alpha * self.sum_down + (self.mean - r_multiple - self.delta))
           self.drift_detected = (self.n >= self.min_instances) and (self.sum_down > self.threshold)
           return self.drift_detected
   ```

   با تشخیص Drift، فقط همان `strategy_id` به `SHADOW_ONLY` می‌رود. هم‌زمان `ExecutionDriftMonitor` میانگین لغزش و اسپرد ۲۰ معامله اخیر لایو را می‌سنجد و در صورت عبور از `1.8x` بک‌تست هشدار فوری صادر می‌کند.

### Exit Gate (PHASE 3)
- `uv run pytest tests/test_regime_and_portfolio.py -v`: پوشش ۱۰۰٪ بازپخش شکست/چرخش `CHOP+ADX`، فیلتر Judas در `S2`، نقض‌نشدن سقف `3.0%` Heat و `2.0%` USD، قفل رول‌اوور/سواپ چهارشنبه و تشخیص افت مصنوعی با `PageHinkleyDown`.

---

## PHASE 4: بک‌تست تیک‌به‌تیک Dukascopy، Walk-Forward و Block Bootstrap

1. **دریافت تیک واقعی (`backtest/dukascopy_loader.py`):** استفاده از `dukascopy-python>=7.0.0` (MIT) با `duka.fetch_ticks(instrument=..., start=..., end=..., version=2)` پس از بازرسی ثابت‌های `I_XAU_USD, I_EUR_USD, I_GBP_USD, I_USD_JPY` درون پکیج نصب‌شده. ذخیره به صورت فایل‌های هفتگی Parquet فشرده Zstd در `/root/pip-core-53/data/ticks/{symbol}/{year}_w{week:02d}.parquet` با ستون‌های `ts_ms, bid, ask, bid_vol, ask_vol`. خواندن منحصراً استریمی (`ParquetFile.iter_batches`) تا رم زیر `500 MB` بماند.
2. **شبیه‌سازی واقعی (`brokers/replay_adapter.py`):** خرید روی `ask`، فروش روی `bid`؛ حل دقیق برخورد هم‌زمان SL و TP1/TP2 بر پایه ترتیب میلی‌ثانیه‌ای تیک‌ها؛ اعمال کمیسیون، لغزش افزوده در خبرها، گپ دوشنبه، سواپ شبانه + ۳برابری چهارشنبه و فیلتر Point-in-Time اخبار/کلان (`available_at_utc <= tick_utc`).
3. **Walk-Forward و Block Bootstrap (`walk_forward.py`, `monte_carlo.py`):**
   - **۸ تا ۱۲ پنجره لغزان** با نسبت **۳:۱ (۷۵٪ IS / ۲۵٪ OOS)** و حداقل **۳۰ معامله IS به‌ازای هر پارامتر آزاد**.
   - رزرو ۶ ماه آخر به‌عنوان **Holdout تک‌لمسی** (ممنوعیت هرگونه تغییر پارامتر پس از دیدن Holdout).
   - شاخص کارایی:
     $$\text{WFE} = \frac{\text{Annualized OOS Return}}{\text{Annualized IS Return}}$$
   - **Block Bootstrap Monte Carlo:** ۲٬۰۰۰ بازنمونه‌گیری با بلوک‌های ۵ تا ۱۰ روزه (حفظ خوشه‌بندی نوسان و دنباله ضرر) برای محاسبه `MC_95_MaxDD` و کالیبراسیون آستانه $\lambda$ در `PageHinkleyDown` (نرخ هشدار کاذب `< 5%`).
   - اجرای تست A/B برای تصمیم‌گیری علمی درباره `ob_include_same_bar_fvg`، `use_mtf_confluence` و `flag_trade_enabled`.

### Exit Gate (PHASE 4)
- اجرای `nice -n 15 uv run python -m backtest.walk_forward --symbols XAUUSD,EURUSD,GBPUSD,USDJPY` با پیک رم `< 650 MB`.
- **شرط قبولی هر استراتژی:** `WFE >= 0.50`، سودآوری خالص مثبت پس از کمیسیون و سواپ در OOS و Holdout، و `MC_95_MaxDD < 15%`. استراتژی مردود در `config/strategies.yaml` غیرفعال می‌ماند.

---

## PHASE 5: FastAPI + ربات تلگرام (`aiogram` v3 Webhook) + Telegram Mini App (LWC v5)

### ۵.۱ یکپارچه‌سازی FastAPI + `aiogram` v3 + `sd_notify` در یک فرایند (`api/server.py`)

به جای `start_polling()` از **Webhook درون FastAPI `lifespan`** استفاده کن:
- `lifespan`: راه‌اندازی SQLite WAL $\rightarrow$ استارت ترد Twisted cTrader و اجرای کامل `Startup Reconciliation` $\rightarrow$ ثبت Webhook با `secret_token=TELEGRAM_WEBHOOK_SECRET` و `drop_pending_updates=False` $\rightarrow$ ارسال `READY=1` روی `NOTIFY_SOCKET` و تسک پینگ ۱۵ثانیه‌ای `WATCHDOG=1`.
- اندپوینت `POST /tg/webhook`: بررسی هدر `X-Telegram-Bot-Api-Secret-Token` با `secrets.compare_digest`، پارس `Update.model_validate(payload, context={"bot": bot})` و فراخوانی `await dp.feed_update(bot, update)`.
- اندپوینت‌های سلامت: `GET /health` و `GET /ready` (تا پایان Reconcile کد `503` برمی‌گرداند).
- **ربات تلگرام (`bot/handlers.py`, `bot/chart_snapshot.py`):**
  - Middleware قفل‌شده روی `TELEGRAM_ADMIN_ID`.
  - بازکردن Mini App منحصراً از طریق **Inline Button (`WebAppInfo`) یا Menu Button** (هرگز Custom Reply Keyboard `sendData`) تا `initData` ارسال شود.
  - عکس چارت با `matplotlib.use("Agg")` + `mplfinance` در ترد کمکی (`anyio.to_thread.run_sync`) و `plt.close("all")` در بلوک `finally`.
  - کنترل‌های ایمنی (`PAUSE_NEW_ENTRIES`، `SHADOW_ONLY`، تغییر ریسک و `FLATTEN_ALL`) همگی دارای **تأییدیه دومرحله‌ای ۳۰ثانیه‌ای**.

### ۵.۲ احراز هویت امن `initData` (سازگار با Bot API 8.0+ در `api/auth_tma.py`)

> **تله بحرانی Bot API 8.0+:** هرگز به `initDataUnsafe` اعتماد نکن و هنگام محاسبه هش HMAC-SHA256 **فقط کلید `"hash"`** را حذف کن (کلید `"signature"` باید در `data_check_string` باقی بماند!). استفاده از `parse_qsl(..., keep_blank_values=True)` برای حفظ کاراکترهای `&` و `\/` الزامی است.

```python
import hashlib, hmac, json, time
from urllib.parse import parse_qsl

def verify_telegram_init_data(init_data: str, bot_token: str, admin_id: int, max_age_sec: int = 300) -> dict:
    pairs = parse_qsl(init_data, keep_blank_values=True)
    data = dict(pairs)
    received_hash = data.pop("hash", None)  # فقط hash حذف شود؛ signature حفظ گردد
    if not received_hash:
        raise ValueError("Missing hash")

    auth_date = int(data.get("auth_date", "0"))
    if abs(time.time() - auth_date) > max_age_sec:
        raise ValueError("Expired initData")

    data_check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        raise ValueError("Invalid HMAC signature")

    user = json.loads(data.get("user", "{}"))
    if int(user.get("id", 0)) != admin_id:
        raise PermissionError("Unauthorized Telegram user")
    return user
```

### ۵.۳ مشخصات دقیق فرانت‌اند Telegram Mini App (`webapp/` با `lightweight-charts@^5.2.1`)

1. در `tsconfig.json` مقدار `"moduleResolution": "bundler"` (یا `"nodenext"`) تنظیم شود تا sub-path exportهای `@tradingview/lwc-toolkit` حل شوند.
2. **تغییرات ناسازگار v5:** ایجاد سری منحصراً با `chart.addSeries(CandlestickSeries, opts)` و `chart.addSeries(LineSeries, opts)`؛ نشانگرها منحصراً با `createSeriesMarkers(series, markers)`.
3. **چارت دوطبقه (`Multi-Pane`):** پنل ۰ (~۷۲٪) کندل‌ها و نواحی؛ پنل ۱ (`chart.addPane()` + `setStretchFactor`) برای `Equity Curve`، `Drawdown %` یا `CHOP/ADX`.
4. **پلاگین نواحی (`zonePrimitive.ts`):** ارث‌بری از `PluginBase` در `@tradingview/lwc-toolkit/plugin-base` و ایمپورت `positionsBox, positionsLine` از `@tradingview/lwc-toolkit/dimensions/positions`:
   - رسم مستطیل‌ها/خطوط فقط داخل `target.useBitmapCoordinateSpace(scope => ...)`.
   - رسم متن برچسب‌ها فقط داخل `target.useMediaCoordinateSpace(...)`.
   - `ctx.save()` در ابتدا و `ctx.restore()` در انتهای هر رسم؛ چک صریح `null` روی `priceToCoordinate()` / `timeToCoordinate()`؛ پیمایش فقط روی `visibleRange`؛ پاک‌سازی کامل در `detached()`؛ فراخوانی `this.requestUpdate()` پس از آپدیت WebSocket؛ و حفظ فایل `NOTICE` و لوگوی اعتباردهی Apache-2.0 (`attributionLogo: true`).
5. **موبایل و پهنای باند:** فراخوانی ایمن `tg?.ready?.()`, `tg?.requestFullscreen?.()` و دکمه `tg?.addToHomeScreen?.()`. بارگذاری اولیه ۵۰۰ کندل آخر (`setData`) و آپدیت تفاضلی زنده (`update`) روی WebSocket احرازهویت‌شده با JWT ۱۵دقیقه‌ای. منوی کشویی شناور (Slide-out Drawer) جهت آزاد ماندن `> 95%` صفحه گوشی.

### Exit Gate (PHASE 5)
- `uv run pytest tests/test_telegram_auth.py -v` (قبول امضای معتبر دارای `signature` و `&` و `\/`؛ رد امضای جعلی، منقضی و کاربر غیرمجاز).
- تست `chart_snapshot.py` روی ۵۰ عکس پیاپی بدون رشد رم.
- `cd /root/pip-core-53/webapp && npm run build` بدون خطای TypeScript و اندازه باندل فشرده `< 250 KB`.
- بازکردن واقعی Mini App روی گوشی از دکمه ربات تلگرام، نمایش روان کندل‌ها/نواحی/Drawer و تست `PAUSE_NEW_ENTRIES` و `FLATTEN_ALL`.

---

## PHASE 6: آداپتور cTrader Open API (Twisted/Protobuf) و Chaos Testing روی دمو

### ۶.۱ معماری پل Twisted ↔ `asyncio` (`brokers/ctrader_adapter.py`)

- پکیج `ctrader-open-api==0.9.2` منحصراً از **TCP + SSL (پورت `5035`)** پشتیبانی می‌کند (`Client(host, EndPoints.PROTOBUF_PORT, TcpProtocol, numberOfMessagesToSendPerSecond=40)`).
- اجرای `reactor.run(installSignalHandlers=False)` در یک ترد اختصاصی `ctrader-twisted`.
- **قاعده Thread-Safety:** تمام ارسال‌ها از `asyncio` منحصراً از طریق **`reactor.callFromThread(client.send, proto_msg)`** و تمام دریافت‌ها از کالبک Twisted منحصراً از طریق **`main_loop.call_soon_threadsafe(queue.put_nowait, msg)`** عبور کنند.
- **Heartbeat و Rate Limiter دوگانه:** ارسال `ProtoHeartbeatEvent` هر **۸ ثانیه** (سقف سرور: ۱۰ ثانیه)؛ Token Bucket با سقف **40 req/s** غیرتاریخی (سقف سخت ۵۰) و **4 req/s** تاریخی (سقف سخت ۵).

### ۶.۲ توالی اجباری نشست، مقیاس‌های دقیق Protobuf و خروج دوپله

1. **ثبت اپلیکیشن OAuth (`https://openapi.ctrader.com/apps`):** ردیف اول Redirect URI متعلق به Playground است؛ حتماً با `+ Add redirect URL` آدرس `https://app.YOUR_DOMAIN.com/ctrader/callback` را در **ردیف دوم** ثبت کن و منتظر وضعیت `Active` بمان. کد بازگشتی فقط **۶۰ ثانیه** اعتبار دارد و باید فوری به `GET https://openapi.ctrader.com/apps/token` ارسال شود (`accessToken` معتبر به مدت `2,628,000s` ≈ ۳۰ روز). هر **۲۰ روز** یک‌بار `ProtoOARefreshTokenReq` ارسال کرده و **هر دو توکن جدید** را اتمیک در جدول `oauth_tokens` ذخیره کن (هر دو توکن قبلی فوراً باطل می‌شوند).
2. **ترتیب اجباری Handshake و داده:**
   `ProtoOAApplicationAuthReq` $\rightarrow$ `ProtoOAGetAccountListByAccessTokenReq` $\rightarrow$ `ProtoOAAccountAuthReq` $\rightarrow$ `ProtoOASymbolsListReq` / `ProtoOASymbolByIdReq` $\rightarrow$ `ProtoOAReconcileReq` + `ProtoOADealListReq` $\rightarrow$ `ProtoOAGetTrendbarsReq` (تکه‌بندی‌شده به پنجره‌های **$\le 7$ روزه** = `604,800,000 ms`) $\rightarrow$ **`ProtoOASubscribeSpotsReq(subscribeToSpotTimestamp=True)`** $\rightarrow$ سپس **`ProtoOASubscribeLiveTrendbarReq`**.
   *(کندل‌های زنده هر ۷ تایم‌فریم به‌صورت قطعی از تیک‌های `ProtoOASpotEvent` ساخته و در بسته شدن کندل منتشر شوند.)*
3. **فرمول‌های قطعی مقیاس (`brokers/ctrader_scaling.py`):**
   - قیمت Spot/Trendbar: تقسیم بر `100000.0` و گردکردن به `symbol.digits` (`open = low + deltaOpen`، `utc_sec = utcTimestampInMinutes * 60`).
   - مبالغ پولی (`balance`, `grossProfit`, `commission`, `swap`, `pnlConversionFee`, `usedMargin`): تقسیم بر $10^{\text{moneyDigits}}$.
   - کمیسیون (`ProtoOASymbol`): برای `UsdPerMillionUsd (1)`, `UsdPerLot (2)`, `QuoteCcyPerLot (4)` و `preciseMinCommission` تقسیم بر $10^8$؛ برای `PercentageOfValue (3)` تقسیم بر $10^5$.
   - حجم پروتکل (`int64` بر حسب `0.01` واحد = cents):
     $$V_{\text{raw\_cents}} = \frac{\text{Equity} \times r}{\Delta P_{\text{SL}} \times \text{FX}_{\text{quote}\to\text{acct}}} \times 100, \qquad V_{\text{protocol}} = \left\lfloor \frac{\min(V_{\text{raw\_cents}}, V_{\text{margin}}, V_{\text{max}})}{\text{stepVolume}} \right\rfloor \times \text{stepVolume}$$
   - **تست‌های واحد عددی الزامی (`tests/test_ctrader_scaling.py`):**
     - `XAUUSD` (`$10,000`, `1%`, `SL=$12.50`, `fx=1.0`, `stepVolume=100`) $\Rightarrow$ حجم کل دقیقاً `800` (`0.08 lot`)، دو پله `400 + 400`.
     - `USDJPY` (`$10,000`, `1%`, `SL=0.30 JPY`, `fx=1/150`, `stepVolume=100000`) $\Rightarrow$ حجم کل دقیقاً `5,000,000` (`0.50 lot`)، دو پله `2,500,000 + 2,500,000`.
4. **سفارش `MARKET` و خروج دوپله ضدقطعی:**
   - روی سفارش `MARKET` هرگز `stopLoss`/`takeProfit` مطلق نفرست (توسط سرور رد می‌شود)؛ حتماً `relativeStopLoss = int(round(sl_dist * 100000))` و `relativeTakeProfit = int(round(tp_dist * 100000))` همراه با `clientOrderId` یکتا (`<= 50 chars`) و `label = strategy_id` ارسال کن. پس از `ORDER_FILLED (3)` در صورت لغزش بیش از `2 * tick_size` با `ProtoOAAmendPositionSLTPReq` سطوح مطلق را تراز کن.
   - در حساب **Hedging (پیش‌فرض):** ارسال دو سفارش هم‌زمان ۵۰٪ (`...-L1` با `TP1/SL` و `...-L2` با `TP2/SL` سمت سرور) زیر یک `position_group_id`. در حساب **Netting:** یک سفارش با `SL/TP2` و بستن ۵۰٪ با `ProtoOAClosePositionReq` در `TP1`.

### ۶.۳ چهار آزمون اجباری آشوب روی Demo (Chaos Testing — مدت ۲ تا ۴ هفته)

1. **Chaos 1 (`kill -9` وسط پوزیشن دوپله):** `kill -9 $(systemctl show -p MainPID --value pip-core)` $\Rightarrow$ ریستارت خودکار توسط `systemd` طی `<= 30s`، بازیابی کامل هر دو پله از `ProtoOAReconcileReq`، ارسال **۰** سفارش تکراری.
2. **Chaos 2 (خوردن TP1/SL هنگام قطعی شبکه):** بستن موقت خروجی پورت `5035` در UFW تا اجرای یک پله روی سرور بروکر، سپس بازگشایی $\Rightarrow$ تسویه کامل `demo_ledger.db` از `ProtoOADealListReq` و ارسال دقیق `POSITION_CLOSED` به تلگرام.
3. **Chaos 3 (چرخش توکن OAuth):** اجرای دستی `ProtoOARefreshTokenReq` $\Rightarrow$ ذخیره اتمیک توکن جدید بدون خطای `ProtoOAAccountsTokenInvalidatedEvent`.
4. **Chaos 4 (Watchdog و Kill Switch):** شبیه‌سازی فریز `asyncio` (ریستارت خودکار زیر ۳۰ ثانیه) + اجرای `FLATTEN_ALL` دومرحله‌ای از تلگرام و تأیید صفرشدن کامل در اپ رسمی cTrader Mobile.

### Exit Gate (PHASE 6)
- پاس‌شدن `tests/test_ctrader_scaling.py` و هر ۴ آزمون Chaos.
- حداقل **۲ تا ۴ هفته** اجرای پیوسته روی cTrader Demo با آپتایم `>= 99.9%`، رم پایدار `< 500 MB`، صفر `is_orphan`، صفر سفارش تکراری، و تطابق `Δ = 0.00` دفترکل `demo_ledger.db` با صورت‌حساب رسمی دمو.

---

## PHASE 7: پروتکل نهایی اتصال به بروکر و Go-Live روی حساب واقعی

### ۷.۱ اسکریپت ممیزی قرارداد واقعی (`scripts/audit_live_contracts.py`)
اتصال صرفاً خواندنی به `EndPoints.PROTOBUF_LIVE_HOST` (پورت `5035`) و استخراج جدول واقعی `ProtoOASymbol` برای تمام نمادهای فعال (`digits`, `pipPosition`, `lotSize`, `minVolume`, `stepVolume`, `slDistance`, `commissionType`, `preciseTradingCommissionRate`, `swapLong`, `swapShort`, `swapRollover3Days`, `leverageId`, نوع حساب `Hedging/Netting`) و اندازه‌گیری اسپرد واقعی `XAUUSD` در سشن لندن، نیویورک و پنجره `21:00–23:00 UTC`.

### ۷.۲ نگهداری و بکاپ شبانه (`scripts/nightly_maintenance.py` — Cron `22:15 UTC`)
1. اجرای `PRAGMA wal_checkpoint(TRUNCATE);` از طریق قفل نویسنده واحد در `22:15 UTC`.
2. بکاپ آنلاین با `sqlite3 "$DB_PATH" ".backup '$DST'"`، فشرده‌سازی با `gzip -9`، نگهداری ۳۰ روزه محلی و ارسال نسخه رمزنگاری‌شده/فشرده به `TELEGRAM_BACKUP_CHANNEL_ID`.

### ۷.۳ مسیر گذار سه‌پله‌ای به سرمایه واقعی (Zero-Shortcuts Rollout)

| پله گذار | محیط و دیتابیس | تنظیمات ریسک و قفل سخت | شرط کمی عبور (Go / No-Go Gate) |
| :--- | :--- | :--- | :--- |
| **پله ۱: Shadow-Live (۲ هفته)** | `PIP_ENV=SHADOW` متصل به `PROTOBUF_LIVE_HOST` (`shadow_live.db`) | ریسک واقعی `0%` (صفر ارسال سفارش) | تطابق اسپرد/تیک فید واقعی با مدل بک‌تست؛ آپتایم `>= 99.9%` |
| **پله ۲: Micro-Live / قناری (۳۰ معامله اول)** | `PIP_ENV=LIVE` با دیتابیس کاملاً مجزای `live_ledger.db` | ریسک پایه **`0.25%`** (یا کف `0.01` لات)، `Portfolio Heat <= 1.0%`، `HARD_MAX_DRAWDOWN_PCT = 5.0%`، ضرر روزانه `<= 1.5%` | (۱) صفر `is_orphan` و صفر سفارش تکراری؛ (۲) میانگین لغزش واقعی `< 1.5x` مدل بک‌تست؛ (۳) صفر هشدار `PageHinkleyDown`؛ (۴) تطابق ۱۰۰٪ `live_ledger.db` با صورت‌حساب بروکر |
| **پله ۳: Scale-Up پلکانی** | همان `live_ledger.db` | افزایش ریسک به `0.50%` (۳۰ معامله بعد) و سپس به `1.00%` (`Heat <= 3.0%`، `MaxDD = 8.0%`) | پایداری Expectancy خالص پس از کمیسیون و سواپ در انطباق با Walk-Forward |

---

## چک‌لیست بازبینی نهایی ایجنت (۱۲ تله واقعی — Self-Audit قبل از هر تحویل)

1. آیا `chmod o+r` روی فایل‌های keyring و source list سرویس Caddy در اجرای `root` اعمال شد؟
2. آیا `RuntimeMaxUse=64M` برای `journald` اعمال و ریستارت شد و `/swapfile` دو گیگابایتی فعال است؟
3. آیا `ATR(14)` با `tv_rma(tv_tr(...))`، `EMA` با مقداردهی اولیه SMA و `tv_pivothigh/low` با تساوی نامتقارن پیاده‌سازی و تست شدند؟
4. آیا `legacy_allow_birth_bar_touch` صرفاً در `PARITY_5_2` روشن و در `CORE_5_3` روی `False` قفل شده است؟
5. آیا تمام نوشتن‌های SQLite WAL و Checkpoint شبانه از Single-Writer Lock عبور کرده و بکاپ منحصراً با `.backup` انجام می‌شود؟
6. آیا تمام کوئری‌های FRED/ALFRED از `output_type=4` و `available_at_utc <= tick_utc` استفاده کرده و خطای HTML فید ForexFactory و `HTTP 200` غیر-JSON فید GDELT مهار شده‌اند؟
7. آیا ۱۰۰٪ پیام‌های خروجی Twisted از طریق `reactor.callFromThread()` و دریافت‌ها از طریق `loop.call_soon_threadsafe()` عبور می‌کنند و Heartbeat هر ۸ ثانیه ارسال می‌شود؟
8. آیا `ProtoOASubscribeSpotsReq` پیش از `ProtoOASubscribeLiveTrendbarReq` ارسال می‌شود و درخواست‌های تاریخی `ProtoOAGetTrendbarsReq` به پنجره‌های $\le 7$ روزه تقسیم شده‌اند؟
9. آیا سفارش‌های `MARKET` منحصراً با `relativeStopLoss` و `relativeTakeProfit` (مقیاس `1e5`) ارسال شده و تمام مقادیر پولی بر $10^{\text{moneyDigits}}$ تقسیم می‌شوند؟
10. آیا Redirect URI تولید در **ردیف دوم** پورتال cTrader ثبت شده و چرخش ۲۰روزه توکن OAuth هر دو توکن جدید را اتمیک ذخیره می‌کند؟
11. آیا اعتبارسنجی `initData` تلگرام فقط کلید `"hash"` را حذف کرده (و `"signature"` را حفظ می‌کند)، از `parse_qsl` و `hmac.compare_digest` استفاده کرده و `user.id == TELEGRAM_ADMIN_ID` را می‌سنجد؟
12. آیا `Lightweight Charts v5` از `addSeries(CandlestickSeries)`، `createSeriesMarkers`، `moduleResolution: "bundler"`، `useBitmapCoordinateSpace` + `positionsBox`، گارد `null` برای `priceToCoordinate` و `ctx.save()/restore()` استفاده می‌کند؟