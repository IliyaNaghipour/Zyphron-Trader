# Zyphron Trader — Android Shell (`ir.zyphron.trader`)

این پوشه پوسته اندروید **Zyphron Trader** بر پایه Capacitor 8 است که رابط زنده `https://zafroon.zyphron.ir` را در یک WebView امن باز می‌کند:
- آپدیت‌های ظاهر، چارت، تب‌ها، API و استراتژی‌ها **فوراً با دیپلوی روی سرور** بدون نصب مجدد APK اعمال می‌شوند.
- بات و مینی‌اپ تلگرام (`@ZyphronTraderBot`) کاملاً همزمان و بدون تغییر کار می‌کنند.
- بیلد و امضای APK در **GitHub Actions** انجام می‌شود (بدون نیاز به Android Studio روی ویندوز و بدون فشار Gradle به سرور ۲ گیگابایتی Hetzner).

## راه‌اندازی یک‌باره برای ساخت APK

1. یک مخزن **خصوصی (Private)** در GitHub بسازید و کد پروژه را به آن Push کنید.
2. یک کلید امضای Release (فقط یک بار روی سیستم خودتان با `keytool`) بسازید و از آن **نسخه پشتیبان امن** نگه دارید (هرگز در Git کامیت نکنید):
   ```bash
   keytool -genkeypair -v -keystore zyphron-release.jks -alias zyphron -keyalg RSA -keysize 2048 -validity 10000
   ```
3. فایل `zyphron-release.jks` را به Base64 تبدیل کرده و این Secretها را در `Settings → Secrets and variables → Actions` مخزن GitHub ثبت کنید:
   - `ANDROID_KEYSTORE_BASE64`
   - `ANDROID_KEYSTORE_PASSWORD`
   - `ANDROID_KEY_ALIAS` (مثلاً `zyphron`)
   - `ANDROID_KEY_PASSWORD`
4. *(اختیاری — برای آپلود خودکار APK روی صفحه `/download` سرور)*:
   - `HETZNER_HOST` (`5.78.61.83`)
   - `HETZNER_USER` (`root`)
   - `HETZNER_SSH_KEY` (کلید خصوصی SSH)
5. در تب **Actions** گیت‌هاب، workflow با نام **Build Zyphron Trader Android APK** را اجرا کنید (`workflow_dispatch`).
   - خروجی: `zyphron-trader-v<version>.apk`، `SHA256SUMS.txt` و `latest.json`.
   - اگر Secretهای سرور تنظیم نباشند، می‌توانید فایل‌های APK و `latest.json` را دستی در `/var/www/pip-downloads/downloads/` کپی کرده و `chown caddy:caddy /var/www/pip-downloads/downloads/*` بزنید تا فوراً در `https://zafroon.zyphron.ir/download` در دسترس باشند.
