# Zyphron Trader — Native Android App v2 (`ir.zyphron.trader`)

بازسازی کامل اپلیکیشن اندروید **Zyphron Trader** به‌صورت **۱۰۰٪ Kotlin + Jetpack Compose + Material 3** (بدون Capacitor و بدون وابستگی به Node.js):

- **همگام‌سازی لحظه‌ای با هر تغییر بات و وب‌اپ:** تمام صفحات معاملاتی، چارت Lightweight Charts v5، ابزارهای رسم، استراتژی‌ها، بروکرها و کنترل‌ها مستقیماً از سرور زنده `https://zafroon.zyphron.ir` اجرا می‌شوند و با پل نیتیو `window.ZyphronNative` به قابلیت‌های اندروید متصل می‌شوند.
- **آپدیت مستقیم از داخل خود اپ (`InAppUpdater`):** بررسی خودکار `latest.json`، دانلود با نوار پیشرفت زنده، راستی‌آزمایی امنیتی **SHA-256**، و اجرای نصب‌کننده بومی اندروید (`FileProvider` + `REQUEST_INSTALL_PACKAGES`).
- **امنیت نیتیو و ارتقای بدون خروج از حساب:** استفاده از همان `AndroidKeyStore` (`AES-256-GCM`, alias `zyphron_vault_aes_key_v1`) و نام `SharedPreferences` نسخه `1.0.0` تا کاربران قبلی پس از آپدیت همچنان لاگین بمانند.
- **نوتیفیکیشن بومی ۴ کاناله:** `Trade Proposals`، `Price/Drawing Alerts`، `Positions & Order Errors` و `Risk / Prop-Guard` (از طریق سرویس اختیاری `LiveAlertService` روی WebSocket + کارگر کم‌مصرف `AlertSyncWorker` هر ۱۵ دقیقه).
- **ویجت صفحه اصلی (`Jetpack Glance`):** نمایش زنده قیمت `XAUUSD`، تعداد پوزیشن‌های باز، سود/زیان شناور و وضعیت ربات با کش آفلاین `Room`.
- **اشتراک‌گذاری نیتیو CSV:** خروجی ژورنال معاملات مستقیماً از طریق Share Sheet اندروید.

## بیلد و انتشار APK (GitHub Actions)
1. Secretهای امضا در `Settings → Secrets and variables → Actions`:
   - `ANDROID_KEYSTORE_BASE64`
   - `ANDROID_KEYSTORE_PASSWORD`
   - `ANDROID_KEY_ALIAS`
   - `ANDROID_KEY_PASSWORD`
2. *(اختیاری — برای آپلود خودکار روی `/download` سرور)*:
   - `HETZNER_HOST` (`5.78.61.83`), `HETZNER_USER` (`root`), `HETZNER_SSH_KEY`
3. اجرای workflow **Build Zyphron Trader Android APK** با نسخه دلخواه (پیش‌فرض `2.0.0` / `versionCode: 200`).
