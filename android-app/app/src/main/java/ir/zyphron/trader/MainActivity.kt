package ir.zyphron.trader

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.webkit.WebView
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.lifecycleScope
import ir.zyphron.trader.core.security.ZyphronVault
import ir.zyphron.trader.core.updater.InAppUpdater
import ir.zyphron.trader.service.LiveAlertService
import ir.zyphron.trader.ui.MainScreen
import ir.zyphron.trader.ui.bridge.DeepLinkRouter
import ir.zyphron.trader.ui.bridge.DeepLinkTarget
import ir.zyphron.trader.ui.bridge.ZyphronWebBridge
import ir.zyphron.trader.ui.theme.ZyphronTheme
import kotlinx.coroutines.launch
import org.json.JSONObject

class MainActivity : FragmentActivity() {
    private lateinit var vault: ZyphronVault
    private lateinit var updater: InAppUpdater
    private var webView: WebView? = null
    private var pageLoaded = false
    private var pendingDeepLink: String? = null
    private var startUrl: String = BuildConfig.API_BASE_URL

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { /* LiveAlertService operates cleanly regardless of prompt outcome */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.parseColor("#070A0F")),
            navigationBarStyle = SystemBarStyle.dark(Color.parseColor("#070A0F")),
        )
        super.onCreate(savedInstanceState)

        vault = ZyphronVault(this)
        updater = InAppUpdater(this)

        handleIncomingIntent(intent, isColdStart = true)

        val bridge = ZyphronWebBridge(
            activity = this,
            webViewProvider = { webView },
            vault = vault,
            updater = updater,
            scope = lifecycleScope,
            onAlertsPermissionNeeded = { requestNotificationPermissionIfNeeded() },
        )

        if (runCatching { vault.isAlertsEnabled() }.getOrDefault(false)) {
            runCatching { LiveAlertService.start(this) }
        }

        // Silent in-app update check on launch
        lifecycleScope.launch {
            updater.checkForUpdate(silentIfUpToDate = true)
        }

        setContent {
            val updateState by updater.state.collectAsState()

            BackHandler(enabled = true) {
                val wv = webView
                if (pageLoaded && wv != null) {
                    wv.evaluateJavascript(
                        "window.dispatchEvent(new CustomEvent('zyphron:back', { detail: { canGoBack: true } }));",
                        null,
                    )
                } else {
                    moveTaskToBack(true)
                }
            }

            ZyphronTheme {
                MainScreen(
                    bridge = bridge,
                    updateState = updateState,
                    updater = updater,
                    initialUrl = startUrl,
                    onWebViewReady = { wv ->
                        webView = wv
                    },
                    onPageLoaded = { _ ->
                        pageLoaded = true
                        flushPendingDeepLink(delayMs = 350L)
                    },
                    onOpenExternal = { uri ->
                        runCatching {
                            startActivity(Intent(Intent.ACTION_VIEW, uri))
                        }
                    },
                    onDeepLink = { uri ->
                        val intent = Intent(Intent.ACTION_VIEW, uri)
                        handleIncomingIntent(intent, isColdStart = false)
                    },
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent, isColdStart = false)
    }

    override fun onResume() {
        super.onResume()
        updater.onHostResumed()
        dispatchAppState(isActive = true)
    }

    override fun onPause() {
        dispatchAppState(isActive = false)
        super.onPause()
    }

    override fun onDestroy() {
        updater.release()
        super.onDestroy()
    }

    private fun handleIncomingIntent(intent: Intent?, isColdStart: Boolean) {
        val data: Uri = intent?.data ?: return
        val urlStr = data.toString()
        when (val target = DeepLinkRouter.parse(urlStr)) {
            is DeepLinkTarget.AuthUrl, is DeepLinkTarget.CTraderCallback -> {
                pendingDeepLink = urlStr
                if (pageLoaded) flushPendingDeepLink(delayMs = 0L)
            }
            is DeepLinkTarget.OpenTab -> {
                val tabUrl = "${BuildConfig.API_BASE_URL}/?tab=${target.tab}"
                if (isColdStart) {
                    startUrl = tabUrl
                } else {
                    webView?.post { webView?.loadUrl(tabUrl) }
                }
            }
            null -> Unit
        }
    }

    private fun flushPendingDeepLink(delayMs: Long) {
        val link = pendingDeepLink ?: return
        val wv = webView ?: return
        val quoted = JSONObject.quote(link)
        val dispatch = Runnable {
            wv.evaluateJavascript(
                "window.dispatchEvent(new CustomEvent('zyphron:url', { detail: { url: $quoted } }));",
                null,
            )
        }
        if (delayMs > 0L) {
            wv.postDelayed(dispatch, delayMs)
        } else {
            wv.post(dispatch)
        }
        pendingDeepLink = null
    }

    private fun dispatchAppState(isActive: Boolean) {
        webView?.post {
            webView?.evaluateJavascript(
                "window.dispatchEvent(new CustomEvent('zyphron:appState', { detail: { isActive: $isActive } }));",
                null,
            )
        }
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }
}
