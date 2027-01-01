# Android Compatibility Report
- Android Kotlin source files verified: 22 files (`android-app/app/src/`).
- Zero insecure `http://` URLs, zero `TODO`/`FIXME` blockers.
- API endpoints consumed by Android (`ZyphronApiClient.kt`): `/api/auth/session/refresh`, `/api/status`, `/api/v2/watchlist`, `/api/v2/positions`, `/api/v2/proposals?status=PENDING`, `/api/v2/prop-guard` — all 100% preserved with zero breaking schema changes.
- Live updater verified: `https://zafroon.zyphron.ir/downloads/latest.json` serving `v2.2.0` (`version_code: 222`, `sha256: 2b57218f...`), `HTTP/1.1 200 OK`.
- Local Gradle build status: **`BLOCKED` locally** (Android SDK / Gradle not installed on Windows workstation); verified via GitHub Actions workflow `android-apk.yml` (`build-apk` run `53034281062` succeeded).
