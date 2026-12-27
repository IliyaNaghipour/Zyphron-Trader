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
import ir.zyphron.trader.ui.bridge.ZyphronWebBridge
import ir.zyphron.trader.ui.theme.ZyphronTheme
import kotlinx.coroutines.launch
import org.json.JSONObject

class MainActivity : FragmentActivity() {
    private lateinit var vault: ZyphronVault
    private lateinit var updater: InAppUpdater
    private var webView: WebView? = null
    private var pendingDeepLink: String? = null

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { /* LiveAlertService still operates cleanly on user grant/denial */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.parseColor("#070A0F")),
            navigationBarStyle = SystemBarStyle.dark(Color.parseColor("#070A0F")),
        )
        super.onCreate(savedInstanceState)

        vault = ZyphronVault(this)
        updater = InAppUpdater(this)

        handleIncomingIntent(intent)

        val bridge = ZyphronWebBridge(
            activity = this,
            webViewProvider = { webView },
            vault = vault,
            updater = updater,
            scope = lifecycleScope,
            onAlertsPermissionNeeded = { requestNotificationPermissionIfNeeded() },
        )

        if (vault.isAlertsEnabled()) {
            LiveAlertService.start(this)
        }

        // Silent in-app update check on launch
        lifecycleScope.launch {
            updater.checkForUpdate(silentIfUpToDate = true)
        }

        setContent {
            val updateState by updater.state.collectAsState()

            BackHandler(enabled = true) {
                val wv = webView
                if (wv != null && wv.canGoBack()) {
                    wv.goBack()
                } else {
                    moveTaskToBack(true)
                }
            }

            ZyphronTheme {
                MainScreen(
                    bridge = bridge,
                    updateState = updateState,
                    updater = updater,
                    onWebViewReady = { wv ->
                        webView = wv
                        flushPendingDeepLink()
                    },
                    onOpenExternal = { uri ->
                        runCatching {
                            startActivity(Intent(Intent.ACTION_VIEW, uri))
                        }
                    },
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        dispatchAppState(isActive = true)
    }

    override fun onPause() {
        dispatchAppState(isActive = false)
        super.onPause()
    }

    private fun handleIncomingIntent(intent: Intent?) {
        val data: Uri = intent?.data ?: return
        val urlStr = data.toString()
        if (urlStr.startsWith("zyphron://")) {
            pendingDeepLink = urlStr
            flushPendingDeepLink()
        }
    }

    private fun flushPendingDeepLink() {
        val link = pendingDeepLink ?: return
        val wv = webView ?: return
        val quoted = JSONObject.quote(link)
        wv.post {
            wv.evaluateJavascript(
                "window.dispatchEvent(new CustomEvent('zyphron:url', { detail: { url: $quoted } }));",
                null,
            )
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
