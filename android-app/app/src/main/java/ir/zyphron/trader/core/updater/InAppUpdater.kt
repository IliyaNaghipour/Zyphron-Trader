package ir.zyphron.trader.core.updater

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import ir.zyphron.trader.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.net.URLEncoder
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/**
 * In-app self-updater:
 * 1. Fetches https://zafroon.zyphron.ir/downloads/latest.json
 * 2. Compares versionCode against BuildConfig.VERSION_CODE
 * 3. Downloads APK with live progress into cacheDir/updates/
 * 4. Verifies SHA-256 checksum (rejects corrupted or tampered files)
 * 5. Triggers Android's native Package Installer via FileProvider
 */
class InAppUpdater(
    private val context: Context,
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build(),
) {
    private val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    private val _state = MutableStateFlow<UpdateState>(UpdateState.Idle)
    val state: StateFlow<UpdateState> = _state.asStateFlow()

    fun dismiss() {
        _state.value = UpdateState.Idle
    }

    suspend fun checkForUpdate(silentIfUpToDate: Boolean = false) = withContext(Dispatchers.IO) {
        if (_state.value is UpdateState.Downloading || _state.value is UpdateState.Verifying) {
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
        // Clean old APK files to keep storage lean
        updatesDir.listFiles()?.forEach { old ->
            if (old.isFile && old.name.endsWith(".apk")) old.delete()
        }
        val safeVer = versionName.replace(Regex("[^0-9A-Za-z._-]"), "_")
        val destFile = File(updatesDir, "zyphron-trader-v$safeVer.apk")

        try {
            _state.value = UpdateState.Downloading(versionName, 0L, -1L, 0f)
            val req = Request.Builder().url(apkUrl).build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    _state.value = UpdateState.Error("دانلود ناموفق بود (HTTP ${resp.code})")
                    return@withContext
                }
                val body = resp.body ?: throw IllegalStateException("Empty APK response")
                val total = body.contentLength()
                var bytesRead = 0L
                val buffer = ByteArray(16 * 1024)
                val digest = MessageDigest.getInstance("SHA-256")

                body.byteStream().use { input ->
                    FileOutputStream(destFile).use { output ->
                        var lastEmitPct = -1
                        while (true) {
                            val read = input.read(buffer)
                            if (read <= 0) break
                            output.write(buffer, 0, read)
                            digest.update(buffer, 0, read)
                            bytesRead += read
                            val prog = if (total > 0) (bytesRead.toFloat() / total.toFloat()).coerceIn(0f, 1f) else 0f
                            val pct = (prog * 100f).toInt()
                            if (pct != lastEmitPct) {
                                lastEmitPct = pct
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

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !context.packageManager.canRequestPackageInstalls()) {
                _state.value = UpdateState.NeedsInstallPermission(destFile.absolutePath, versionName)
            } else {
                _state.value = UpdateState.ReadyToInstall(destFile.absolutePath, versionName)
                withContext(Dispatchers.Main) {
                    launchInstaller(destFile)
                }
            }
        } catch (exc: Exception) {
            if (destFile.exists()) destFile.delete()
            _state.value = UpdateState.Error("دانلود آپدیت متوقف شد: ${exc.localizedMessage ?: "خطای شبکه"}")
        }
    }

    fun openInstallPermissionSettings() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val intent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}"),
            ).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
        }
    }

    fun retryPendingInstall() {
        val st = _state.value
        val path = when (st) {
            is UpdateState.NeedsInstallPermission -> st.filePath
            is UpdateState.ReadyToInstall -> st.filePath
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
        launchInstaller(file)
    }

    private fun launchInstaller(apkFile: File) {
        try {
            val uri = FileProvider.getUriForFile(
                context,
                "${context.packageName}.fileprovider",
                apkFile,
            )
            val intent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
        } catch (exc: Exception) {
            _state.value = UpdateState.Error("خطا در باز کردن نصب‌کننده اندروید: ${exc.localizedMessage}")
        }
    }

    companion object {
        fun isUpdateAvailable(currentVersionCode: Int, remoteVersionCode: Int): Boolean {
            return remoteVersionCode > currentVersionCode
        }

        fun sha256Hex(bytes: ByteArray): String {
            val md = MessageDigest.getInstance("SHA-256")
            return md.digest(bytes).joinToString("") { "%02x".format(it) }
        }
    }
}
