# راهنمای استقرار روی سرور (Phase 0 تا 1)

۱. در DNS یک رکورد A بسازید: `zafroon.zyphron.ir` ← `5.78.61.83` (در Cloudflare روی **DNS Only / ابر خاکستری** بگذارید تا گواهی Let's Encrypt و WebSocket/Webhook مستقیم با Caddy کار کنند).
۲. اتصال با رمز `root` مستقیم کار می‌کند (نیازی به ساخت کلید SSH نیست؛ `setup_server.sh` به `sshd_config` دست نمی‌زند).
۳. پوشه را به سرور بفرستید (از ویندوز):
   ```
   scp -r "pip-core-53" root@5.78.61.83:/root/
   ```
   (یا با git push/pull)
۴. روی سرور:
   ```
   cd /root/pip-core-53
   sed -i 's/\r$//' scripts/*.sh        # فقط اگر CRLF وارد شده باشد
   bash scripts/setup_server.sh
   bash scripts/install_caddy_config.sh zafroon.zyphron.ir
   cp .env.example .env && chmod 600 .env   # سپس مقادیر را پر کنید
   export PATH="/root/.local/bin:$PATH"
   uv sync
   uv run pytest -q
   ```
۵. Exit Gate فاز ۰:
   ```
   timedatectl | grep -i UTC
   free -m
   cat /etc/systemd/journald.conf.d/99-pip-cap.conf
   bash -n scripts/setup_server.sh && uv run python -c "from ctrader_open_api import Client, Protobuf, TcpProtocol, EndPoints; import aiogram, fastapi, dukascopy_python, mplfinance"
   curl -I https://zafroon.zyphron.ir
   ```
۶. هرگز پوشه‌ای به نام `google/` داخل پروژه نسازید.
