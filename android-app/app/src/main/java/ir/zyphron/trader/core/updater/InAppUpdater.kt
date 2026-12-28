package ir.zyphron.trader.core.updater

import android.app.Activity
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import ir.zyphron.trader.BuildConfig
import ir.zyphron.trader.service.LiveAlertService
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.URLEncoder
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/**
 * In-app self-updater:
 * 1. Fetches https://zafroon.zyphron.ir/downloads/latest.json
 * 2. Compares versionCode against BuildConfig.VERSION_CODE
 * 3. Downloads APK with live progress (Accept-Encoding: identity) into cacheDir/updates/
 * 4. Verifies SHA-256 checksum (rejects corrupted or tampered files)
 * 5. Installs via Android PackageInstaller Session API with status callbacks,
 *    auto-resuming after install-permission grant, with legacy FileProvider fallback.
 */
class InAppUpdater(
    private val context: Context,
    private val client: OkHttpClient = OkHttpClient.Builder()
        .retryOnConnectionFailure(true)
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .callTimeout(5, TimeUnit.MINUTES)
        .build(),
) {
    private val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    private val _state = MutableStateFlow<UpdateState>(UpdateState.Idle)
    val state: StateFlow<UpdateState> = _state.asStateFlow()

    private val actionInstallResult: String by lazy {
        "${context.packageName}.ACTION_APK_INSTALL_RESULT"
    }

    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var receiverRegistered = false

    @Volatile
    private var pendingApkFile: File? = null

    @Volatile
    private var pendingVersionName: String? = null

    @Volatile
    private var installNonce: String = ""

    @Volatile
    private var installStartedAtMs: Long = 0L

    @Volatile
    private var receivedInstallCallback: Boolean = false

    @Volatile
    private var watchdogRunnable: Runnable? = null

    private fun cancelWatchdog() {
        watchdogRunnable?.let { mainHandler.removeCallbacks(it) }
        watchdogRunnable = null
    }

    private val installReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context?, intent: Intent?) {
            if (intent?.action != actionInstallResult) return
            val nonce = intent.getStringExtra(EXTRA_INSTALL_NONCE).orEmpty()
            if (installNonce.isNotEmpty() && nonce != installNonce) return
            receivedInstallCallback = true
            cancelWatchdog()

            val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
            val message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)
            val apkFile = pendingApkFile
            val verName = pendingVersionName.orEmpty()

            when (status) {
                PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                    val confirmIntent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                        intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                    } else {
                        @Suppress("DEPRECATION")
                        intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
                    }
                    if (confirmIntent != null) {
                        try {
                            if (context !is Activity) {
                                confirmIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            }
                            context.startActivity(confirmIntent)
                        } catch (exc: Exception) {
                            if (apkFile != null && apkFile.exists()) {
                                launchLegacyInstaller(apkFile)
                            } else {
                                _state.value = UpdateState.Error("خطا در نمایش پنجره نصب: ${exc.localizedMessage}")
                            }
                        }
                    } else if (apkFile != null && apkFile.exists()) {
                        launchLegacyInstaller(apkFile)
                    }
                }

                PackageInstaller.STATUS_SUCCESS -> {
                    _state.value = UpdateState.Idle
                }

                PackageInstaller.STATUS_FAILURE_ABORTED -> {
                    if (apkFile != null && apkFile.exists()) {
                        _state.value = UpdateState.ReadyToInstall(apkFile.absolutePath, verName)
                    } else {
                        _state.value = UpdateState.Idle
                    }
                }

                else -> {
                    _state.value = UpdateState.Error(mapInstallFailureMessage(status, message))
                }
            }
        }
    }

    private fun ensureReceiverRegistered() {
        if (receiverRegistered) return
        synchronized(this) {
            if (receiverRegistered) return
            runCatching {
                ContextCompat.registerReceiver(
                    context,
                    installReceiver,
                    IntentFilter(actionInstallResult),
                    ContextCompat.RECEIVER_EXPORTED,
                )
                receiverRegistered = true
            }
        }
    }

    fun release() {
        cancelWatchdog()
        synchronized(this) {
            if (receiverRegistered) {
                runCatching { context.unregisterReceiver(installReceiver) }
                receiverRegistered = false
            }
        }
    }

    fun dismiss() {
        _state.value = UpdateState.Idle
    }

    suspend fun checkForUpdate(silentIfUpToDate: Boolean = false) = withContext(Dispatchers.IO) {
        if (_state.value is UpdateState.Downloading || _state.value is UpdateState.Verifying || _state.value is UpdateState.Installing) {
            return@withContext
        }
        if (!silentIfUpToDate) {
            _state.value = UpdateState.Checking
        }
        try {
            val req = Request.Builder()
                .url(BuildConfig.LATEST_APK_URL)
                .header("Cache-Control", "no-cache")
                .build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    if (!silentIfUpToDate) {
                        _state.value = UpdateState.Error("خطا در بررسی نسخه جدید (HTTP ${resp.code})")
                    }
                    return@withContext
                }
                val body = resp.body?.string().orEmpty()
                val info = json.decodeFromString(LatestApkInfo.serializer(), body)
                if (isUpdateAvailable(BuildConfig.VERSION_CODE, info.versionCode)) {
                    val safeName = info.filename.ifBlank { "zyphron-trader-latest.apk" }
                    val apkUrl = "${BuildConfig.API_BASE_URL}/downloads/${URLEncoder.encode(safeName, "UTF-8").replace("+", "%20")}"
                    _state.value = UpdateState.Available(info, apkUrl)
                } else {
                    _state.value = if (silentIfUpToDate) {
                        UpdateState.Idle
                    } else {
                        UpdateState.UpToDate(BuildConfig.VERSION_NAME)
                    }
                }
            }
        } catch (exc: Exception) {
            if (!silentIfUpToDate) {
                _state.value = UpdateState.Error("بررسی آپدیت ناموفق بود: ${exc.localizedMessage ?: "خطای شبکه"}")
            }
        }
    }

    suspend fun downloadAndInstall(
        apkUrl: String,
        expectedSha256: String,
        versionName: String,
    ) = withContext(Dispatchers.IO) {
        if (!apkUrl.startsWith("${BuildConfig.API_BASE_URL}/")) {
            _state.value = UpdateState.Error("آدرس دانلود نامعتبر است.")
            return@withContext
        }
        val updatesDir = File(context.cacheDir, "updates").apply { mkdirs() }
        updatesDir.listFiles()?.forEach { old ->
            if (old.isFile && old.name.endsWith(".apk")) old.delete()
        }
        val safeVer = versionName.replace(Regex("[^0-9A-Za-z._-]"), "_")
        val destFile = File(updatesDir, "zyphron-trader-v$safeVer.apk")

        try {
            _state.value = UpdateState.Downloading(versionName, 0L, -1L, 0f)
            val req = Request.Builder()
                .url(apkUrl)
                .header("Accept-Encoding", "identity")
                .build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    _state.value = UpdateState.Error("دانلود ناموفق بود (HTTP ${resp.code})")
                    return@withContext
                }
                val body = resp.body ?: throw IllegalStateException("Empty APK response")
                val total = body.contentLength()
                var bytesRead = 0L
                val buffer = ByteArray(64 * 1024)
                val digest = MessageDigest.getInstance("SHA-256")

                body.byteStream().use { input ->
                    FileOutputStream(destFile).use { output ->
                        var lastEmitPct = -1
                        var lastEmitMs = 0L
                        while (true) {
                            val read = input.read(buffer)
                            if (read <= 0) break
                            output.write(buffer, 0, read)
                            digest.update(buffer, 0, read)
                            bytesRead += read
                            val prog = if (total > 0) (bytesRead.toFloat() / total.toFloat()).coerceIn(0f, 1f) else 0f
                            val pct = (prog * 100f).toInt()
                            val nowMs = SystemClock.elapsedRealtime()
                            if ((total > 0 && pct != lastEmitPct) || (total <= 0 && nowMs - lastEmitMs >= 250L)) {
                                lastEmitPct = pct
                                lastEmitMs = nowMs
                                _state.value = UpdateState.Downloading(versionName, bytesRead, total, prog)
                            }
                        }
                        output.flush()
                    }
                }

                _state.value = UpdateState.Verifying(versionName)
                val actualSha = digest.digest().joinToString("") { "%02x".format(it) }
                if (expectedSha256.isNotBlank() && !actualSha.equals(expectedSha256.trim(), ignoreCase = true)) {
                    destFile.delete()
                    _state.value = UpdateState.Error("خطای امنیتی: هش SHA-256 فایل APK مطابقت ندارد.")
                    return@withContext
                }
            }

            pendingApkFile = destFile
            pendingVersionName = versionName

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !context.packageManager.canRequestPackageInstalls()) {
                _state.value = UpdateState.NeedsInstallPermission(destFile.absolutePath, versionName)
            } else {
                installApk(destFile, versionName)
            }
        } catch (exc: Exception) {
            if (destFile.exists()) destFile.delete()
            _state.value = UpdateState.Error("دانلود آپدیت متوقف شد: ${exc.localizedMessage ?: "خطای شبکه"}")
        }
    }

    fun onHostResumed() {
        val st = _state.value
        if (st is UpdateState.NeedsInstallPermission) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || context.packageManager.canRequestPackageInstalls()) {
                val file = File(st.filePath)
                if (file.exists()) {
                    pendingApkFile = file
                    pendingVersionName = st.versionName
                    _state.value = UpdateState.ReadyToInstall(file.absolutePath, st.versionName)
                    Thread({ installApk(file, st.versionName) }, "zyphron-apk-install").start()
                }
            }
        } else if (st is UpdateState.Installing) {
            val elapsed = SystemClock.elapsedRealtime() - installStartedAtMs
            if (elapsed > 2_000L) {
                cancelWatchdog()
                val file = File(st.filePath)
                if (file.exists()) {
                    _state.value = UpdateState.ReadyToInstall(file.absolutePath, st.versionName)
                } else {
                    _state.value = UpdateState.Idle
                }
            }
        }
    }

    fun openInstallPermissionSettings() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val intent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}"),
            ).apply {
                if (context !is Activity) {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
            }
            context.startActivity(intent)
        }
    }

    fun retryPendingInstall() {
        val st = _state.value
        val path = when (st) {
            is UpdateState.NeedsInstallPermission -> st.filePath
            is UpdateState.ReadyToInstall -> st.filePath
            is UpdateState.Installing -> st.filePath
            else -> return
        }
        val ver = when (st) {
            is UpdateState.NeedsInstallPermission -> st.versionName
            is UpdateState.ReadyToInstall -> st.versionName
            is UpdateState.Installing -> st.versionName
            else -> return
        }
        val file = File(path)
        if (!file.exists()) {
            _state.value = UpdateState.Error("فایل APK پیدا نشد. لطفاً دوباره دانلود کنید.")
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !context.packageManager.canRequestPackageInstalls()) {
            openInstallPermissionSettings()
            return
        }
        pendingApkFile = file
        pendingVersionName = ver
        Thread({ installApk(file, ver) }, "zyphron-apk-install").start()
    }

    fun openLegacyInstaller() {
        val st = _state.value
        val path = when (st) {
            is UpdateState.Installing -> st.filePath
            is UpdateState.ReadyToInstall -> st.filePath
            is UpdateState.NeedsInstallPermission -> st.filePath
            else -> pendingApkFile?.absolutePath ?: return
        }
        val file = File(path)
        if (!file.exists()) {
            _state.value = UpdateState.Error("فایل APK پیدا نشد. لطفاً دوباره دانلود کنید.")
            return
        }
        launchLegacyInstaller(file)
    }

    private fun installApk(apkFile: File, versionName: String) {
        _state.value = UpdateState.Installing(versionName, apkFile.absolutePath)
        ensureReceiverRegistered()
        cancelWatchdog()
        receivedInstallCallback = false
        installStartedAtMs = SystemClock.elapsedRealtime()
        val nonce = UUID.randomUUID().toString()
        installNonce = nonce

        // Stop foreground alert service so Android does not stall freezing our process during self-update
        runCatching { LiveAlertService.stop(context) }

        var session: PackageInstaller.Session? = null
        try {
            val installer = context.packageManager.packageInstaller
            // Abandon any stale/stuck sessions owned by this app before creating a fresh session
            runCatching {
                installer.mySessions.forEach { old ->
                    runCatching { installer.abandonSession(old.sessionId) }
                }
            }

            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setAppPackageName(context.packageName)
                setSize(apkFile.length())
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED)
                }
            }
            val sessionId = installer.createSession(params)
            session = installer.openSession(sessionId)

            FileInputStream(apkFile).use { input ->
                session.openWrite("zyphron-update.apk", 0, apkFile.length()).use { out ->
                    val buf = ByteArray(128 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                    }
                    session.fsync(out)
                }
            }

            val resultIntent = Intent(actionInstallResult)
                .setPackage(context.packageName)
                .putExtra(EXTRA_INSTALL_NONCE, nonce)
            val piFlags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
            } else {
                PendingIntent.FLAG_UPDATE_CURRENT
            }
            val statusReceiver = PendingIntent.getBroadcast(context, sessionId, resultIntent, piFlags)

            // 3.5s watchdog: if system installer broadcast stalls on OEM ROMs, immediately fall back to ACTION_VIEW
            val wd = Runnable {
                if (!receivedInstallCallback && _state.value is UpdateState.Installing) {
                    launchLegacyInstaller(apkFile)
                }
            }
            watchdogRunnable = wd
            mainHandler.postDelayed(wd, 3_500L)

            session.commit(statusReceiver.intentSender)
        } catch (_: Exception) {
            cancelWatchdog()
            runCatching { session?.abandon() }
            launchLegacyInstaller(apkFile)
        } finally {
            runCatching { session?.close() }
        }
    }

    private fun launchLegacyInstaller(apkFile: File) {
        try {
            val uri = FileProvider.getUriForFile(
                context,
                "${context.packageName}.fileprovider",
                apkFile,
            )
            val intent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                if (context !is Activity) {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
            }
            context.startActivity(intent)
        } catch (exc: Exception) {
            _state.value = UpdateState.Error("خطا در باز کردن نصب‌کننده اندروید: ${exc.localizedMessage}")
        }
    }

    companion object {
        private const val EXTRA_INSTALL_NONCE = "zyphron_install_nonce"

        fun isUpdateAvailable(currentVersionCode: Int, remoteVersionCode: Int): Boolean {
            return remoteVersionCode > currentVersionCode
        }

        fun sha256Hex(bytes: ByteArray): String {
            val md = MessageDigest.getInstance("SHA-256")
            return md.digest(bytes).joinToString("") { "%02x".format(it) }
        }

        fun mapInstallFailureMessage(status: Int, rawMessage: String?): String {
            val base = when (status) {
                PackageInstaller.STATUS_FAILURE_CONFLICT ->
                    "تداخل امضا یا نسخه با برنامه نصب‌شده فعلی. نسخه قبلی را حذف و دوباره نصب کنید."
                PackageInstaller.STATUS_FAILURE_STORAGE ->
                    "فضای ذخیره‌سازی گوشی کافی نیست."
                PackageInstaller.STATUS_FAILURE_INCOMPATIBLE ->
                    "این فایل APK با نسخه اندروید یا پردازنده دستگاه سازگار نیست."
                PackageInstaller.STATUS_FAILURE_INVALID ->
                    "فایل APK نامعتبر یا ناقص است. دوباره دانلود کنید."
                else -> "نصب آپدیت انجام نشد."
            }
            return if (!rawMessage.isNullOrBlank()) "$base ($rawMessage)" else base
        }
    }
}
