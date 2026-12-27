package ir.zyphron.trader.ui.bridge

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.webkit.JavascriptInterface
import android.webkit.WebView
import androidx.browser.customtabs.CustomTabsIntent
import androidx.core.content.FileProvider
import androidx.fragment.app.FragmentActivity
import ir.zyphron.trader.BuildConfig
import ir.zyphron.trader.core.security.BiometricHelper
import ir.zyphron.trader.core.security.ZyphronVault
import ir.zyphron.trader.core.updater.InAppUpdater
import ir.zyphron.trader.service.LiveAlertService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File

/**
 * Pure Kotlin @JavascriptInterface exposed as `window.ZyphronNative` inside the live WebView.
 * Replaces Capacitor entirely while ensuring every future server/webapp update automatically
 * goes live on Android with zero APK rebuild.
 */
class ZyphronWebBridge(
    private val activity: FragmentActivity,
    private val webViewProvider: () -> WebView?,
    private val vault: ZyphronVault,
    private val updater: InAppUpdater,
    private val scope: CoroutineScope,
    private val onAlertsPermissionNeeded: () -> Unit,
) {
    @JavascriptInterface
    fun getAppInfo(): String {
        return JSONObject()
            .put("versionName", BuildConfig.VERSION_NAME)
            .put("versionCode", BuildConfig.VERSION_CODE)
            .put("packageId", BuildConfig.APPLICATION_ID)
            .put("isNative", true)
            .toString()
    }

    @JavascriptInterface
    fun vaultGet(key: String): String? = runCatching {
        vault.get(key)?.takeIf { it.isNotEmpty() }
    }.getOrNull()

    @JavascriptInterface
    fun vaultSet(key: String, value: String) {
        runCatching { vault.set(key, value) }
    }

    @JavascriptInterface
    fun vaultRemove(key: String) {
        runCatching { vault.remove(key) }
    }

    @JavascriptInterface
    fun checkBiometry(): Boolean = runCatching {
        BiometricHelper.isAvailable(activity)
    }.getOrDefault(false)

    @JavascriptInterface
    fun authenticateBiometric(title: String, subtitle: String, callbackId: String) {
        BiometricHelper.authenticate(activity, title, subtitle) { ok ->
            val safeId = JSONObject.quote(callbackId)
            activity.runOnUiThread {
                webViewProvider()?.evaluateJavascript(
                    "window.__zyphronNativeCb && window.__zyphronNativeCb($safeId, $ok);",
                    null,
                )
            }
        }
    }

    @JavascriptInterface
    fun openExternal(url: String) {
        if (url.isBlank()) return
        activity.runOnUiThread {
            runCatching {
                val uri = Uri.parse(url)
                val scheme = uri.scheme?.lowercase().orEmpty()
                if (scheme == "http" || scheme == "https") {
                    if (uri.host?.contains("t.me") == true || uri.host?.contains("telegram.me") == true) {
                        activity.startActivity(Intent(Intent.ACTION_VIEW, uri))
                    } else {
                        val tabs = CustomTabsIntent.Builder()
                            .setShowTitle(true)
                            .build()
                        tabs.launchUrl(activity, uri)
                    }
                } else {
                    activity.startActivity(Intent(Intent.ACTION_VIEW, uri))
                }
            }
        }
    }

    @JavascriptInterface
    fun haptic(style: String) {
        runCatching {
            val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = activity.getSystemService(VibratorManager::class.java)
                vm?.defaultVibrator
            } else {
                @Suppress("DEPRECATION")
                activity.getSystemService(Vibrator::class.java)
            } ?: return
            val ms = when (style.uppercase()) {
                "HEAVY" -> 45L
                "MEDIUM" -> 25L
                else -> 12L
            }
            val amp = when (style.uppercase()) {
                "HEAVY" -> 220
                "MEDIUM" -> 150
                else -> 90
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vibrator.vibrate(VibrationEffect.createOneShot(ms, amp))
            } else {
                @Suppress("DEPRECATION")
                vibrator.vibrate(ms)
            }
        }
    }

    @JavascriptInterface
    fun checkForUpdate() {
        scope.launch {
            updater.checkForUpdate(silentIfUpToDate = false)
        }
    }

    @JavascriptInterface
    fun startInAppUpdate(apkUrl: String, sha256: String, versionName: String) {
        scope.launch {
            updater.downloadAndInstall(apkUrl, sha256, versionName)
        }
    }

    @JavascriptInterface
    fun shareCsv(filename: String, csvContent: String) {
        activity.runOnUiThread {
            runCatching {
                val dir = File(activity.cacheDir, "exports").apply { mkdirs() }
                val safeName = filename.replace(Regex("[^0-9A-Za-z._-]"), "_").ifBlank { "zyphron_journal.csv" }
                val file = File(dir, safeName)
                file.writeText(csvContent, Charsets.UTF_8)
                val uri = FileProvider.getUriForFile(
                    activity,
                    "${activity.packageName}.fileprovider",
                    file,
                )
                val share = Intent(Intent.ACTION_SEND).apply {
                    type = "text/csv"
                    putExtra(Intent.EXTRA_STREAM, uri)
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                activity.startActivity(Intent.createChooser(share, "اشتراک‌گذاری ژورنال معاملات"))
            }
        }
    }

    @JavascriptInterface
    fun isAlertsEnabled(): Boolean = runCatching { vault.isAlertsEnabled() }.getOrDefault(false)

    @JavascriptInterface
    fun setAlertsEnabled(enabled: Boolean) {
        runCatching { vault.setAlertsEnabled(enabled) }
        activity.runOnUiThread {
            runCatching {
                if (enabled) {
                    onAlertsPermissionNeeded()
                    LiveAlertService.start(activity)
                } else {
                    LiveAlertService.stop(activity)
                }
            }
        }
    }

    @JavascriptInterface
    fun minimizeApp() {
        activity.runOnUiThread {
            activity.moveTaskToBack(true)
        }
    }
}
