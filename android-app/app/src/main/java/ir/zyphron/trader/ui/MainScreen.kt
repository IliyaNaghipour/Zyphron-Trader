package ir.zyphron.trader.ui

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.util.Log
import android.view.View
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import ir.zyphron.trader.BuildConfig
import ir.zyphron.trader.R
import ir.zyphron.trader.core.updater.InAppUpdater
import ir.zyphron.trader.core.updater.UpdateState
import ir.zyphron.trader.ui.bridge.ZyphronWebBridge
import ir.zyphron.trader.ui.theme.ZyAccent
import ir.zyphron.trader.ui.theme.ZyBg0
import ir.zyphron.trader.ui.theme.ZyBg1
import ir.zyphron.trader.ui.theme.ZyBg2
import ir.zyphron.trader.ui.theme.ZyBear
import ir.zyphron.trader.ui.theme.ZyBull
import ir.zyphron.trader.ui.theme.ZyText1
import ir.zyphron.trader.ui.theme.ZyText2
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val TAG = "ZyphronWebView"

@SuppressLint("SetJavaScriptEnabled")
@Composable
fun MainScreen(
    bridge: ZyphronWebBridge,
    updateState: UpdateState,
    updater: InAppUpdater,
    onWebViewReady: (WebView) -> Unit,
    onPageLoaded: (WebView) -> Unit,
    onOpenExternal: (Uri) -> Unit,
    onDeepLink: ((Uri) -> Unit)? = null,
    initialUrl: String = BuildConfig.API_BASE_URL,
) {
    val scope = rememberCoroutineScope()
    var isLoading by remember { mutableStateOf(true) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var lastJsError by remember { mutableStateOf<String?>(null) }
    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var webViewKey by remember { mutableIntStateOf(0) }
    val allowedHost = remember { Uri.parse(BuildConfig.API_BASE_URL).host ?: "zafroon.zyphron.ir" }

    // 20-second watchdog so the user never gets stuck on a blank/loading screen forever.
    LaunchedEffect(isLoading, webViewKey) {
        if (isLoading && loadError == null) {
            delay(20_000L)
            if (isLoading && loadError == null) {
                isLoading = false
                loadError = lastJsError ?: "زمان اتصال به سرور به پایان رسید (Timeout)."
            }
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(ZyBg0)
            .safeDrawingPadding()
            .imePadding(),
    ) {
        key(webViewKey) {
            DisposableEffect(webViewKey) {
                onDispose {
                    webViewRef?.let { wv ->
                        runCatching {
                            wv.stopLoading()
                            wv.removeJavascriptInterface("ZyphronNative")
                            wv.destroy()
                        }
                    }
                    webViewRef = null
                }
            }

            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { ctx ->
                    WebView(ctx).apply {
                        // Explicit MATCH_PARENT prevents Compose AndroidView from collapsing WebView to 0px height.
                        layoutParams = ViewGroup.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.MATCH_PARENT,
                        )
                        setBackgroundColor(android.graphics.Color.parseColor("#0B0E14"))
                        isFocusable = true
                        isFocusableInTouchMode = true
                        overScrollMode = View.OVER_SCROLL_NEVER
                        setLayerType(View.LAYER_TYPE_HARDWARE, null)

                        runCatching {
                            val cm = CookieManager.getInstance()
                            cm.setAcceptCookie(true)
                            cm.setAcceptThirdPartyCookies(this, true)
                        }

                        settings.apply {
                            javaScriptEnabled = true
                            domStorageEnabled = true
                            databaseEnabled = true
                            cacheMode = WebSettings.LOAD_DEFAULT
                            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                            useWideViewPort = true
                            loadWithOverviewMode = false
                            javaScriptCanOpenWindowsAutomatically = true
                            setSupportMultipleWindows(false)
                            allowFileAccess = false
                            allowContentAccess = false
                            setSupportZoom(false)
                            displayZoomControls = false
                            builtInZoomControls = false
                            mediaPlaybackRequiresUserGesture = false
                            userAgentString = "$userAgentString ZyphronTraderAndroid ZyphronNative/2"
                        }

                        addJavascriptInterface(bridge, "ZyphronNative")

                        webChromeClient = object : WebChromeClient() {
                            override fun onConsoleMessage(consoleMessage: ConsoleMessage?): Boolean {
                                if (consoleMessage != null && consoleMessage.messageLevel() == ConsoleMessage.MessageLevel.ERROR) {
                                    val msg = "${consoleMessage.message()} (${consoleMessage.sourceId()}:${consoleMessage.lineNumber()})"
                                    Log.e(TAG, msg)
                                    lastJsError = consoleMessage.message().take(160)
                                }
                                return true
                            }
                        }

                        webViewClient = object : WebViewClient() {
                            override fun onPageStarted(view: WebView?, url: String?, favicon: Bitmap?) {
                                super.onPageStarted(view, url, favicon)
                                loadError = null
                                lastJsError = null
                            }

                            override fun onPageCommitVisible(view: WebView?, url: String?) {
                                super.onPageCommitVisible(view, url)
                                isLoading = false
                            }

                            override fun onPageFinished(view: WebView?, url: String?) {
                                super.onPageFinished(view, url)
                                isLoading = false
                                if (view != null) {
                                    onPageLoaded(view)
                                }
                            }

                            override fun onReceivedError(
                                view: WebView?,
                                request: WebResourceRequest?,
                                error: WebResourceError?,
                            ) {
                                if (request?.isForMainFrame == true) {
                                    isLoading = false
                                    loadError = error?.description?.toString() ?: "اتصال به سرور برقرار نشد."
                                }
                            }

                            override fun onReceivedHttpError(
                                view: WebView?,
                                request: WebResourceRequest?,
                                errorResponse: WebResourceResponse?,
                            ) {
                                if (request?.isForMainFrame == true && (errorResponse?.statusCode ?: 200) >= 400) {
                                    isLoading = false
                                    loadError = "خطای سرور (HTTP ${errorResponse?.statusCode})"
                                }
                            }

                            override fun onReceivedSslError(
                                view: WebView?,
                                handler: SslErrorHandler?,
                                error: SslError?,
                            ) {
                                handler?.cancel()
                                isLoading = false
                                loadError = "خطای گواهی امنیتی SSL (تاریخ/ساعت دستگاه یا VPN را بررسی کنید)."
                            }

                            override fun onRenderProcessGone(
                                view: WebView?,
                                detail: RenderProcessGoneDetail?,
                            ): Boolean {
                                Log.e(TAG, "WebView renderer process gone (didCrash=${detail?.didCrash()})")
                                isLoading = true
                                loadError = null
                                webViewKey += 1
                                return true
                            }

                            override fun shouldOverrideUrlLoading(
                                view: WebView?,
                                request: WebResourceRequest?,
                            ): Boolean {
                                val uri = request?.url ?: return false
                                val scheme = uri.scheme?.lowercase().orEmpty()
                                val host = uri.host?.lowercase().orEmpty()
                                if (scheme == "https" && host == allowedHost) {
                                    return false
                                }
                                if (scheme == "zyphron" && onDeepLink != null) {
                                    onDeepLink(uri)
                                    return true
                                }
                                onOpenExternal(uri)
                                return true
                            }
                        }

                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_YES
                        }

                        webViewRef = this
                        onWebViewReady(this)
                        loadUrl(initialUrl)
                    }
                },
            )
        }

        // Loading splash overlay on initial cold start
        if (isLoading && loadError == null) {
            CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Rtl) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(ZyBg0),
                    contentAlignment = Alignment.Center,
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Box(
                            modifier = Modifier
                                .size(72.dp)
                                .clip(RoundedCornerShape(18.dp))
                                .background(Color(0xFF131923))
                                .border(1.dp, Color(0xFF2A2E39), RoundedCornerShape(18.dp)),
                            contentAlignment = Alignment.Center,
                        ) {
                            Image(
                                painter = painterResource(R.drawable.ic_launcher_foreground),
                                contentDescription = "ZyphronTrade",
                                modifier = Modifier.size(64.dp),
                            )
                        }
                        Spacer(modifier = Modifier.height(14.dp))
                        Text(
                            text = buildAnnotatedString {
                                withStyle(SpanStyle(color = ZyText1)) { append("Zyphron") }
                                withStyle(SpanStyle(color = ZyBull)) { append("Trade") }
                            },
                            fontSize = 24.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Spacer(modifier = Modifier.height(2.dp))
                        Text(
                            text = "TRADING BOT",
                            color = ZyText2,
                            fontSize = 10.sp,
                            fontWeight = FontWeight.SemiBold,
                            letterSpacing = 2.sp,
                        )
                        Spacer(modifier = Modifier.height(8.dp))
                        Text(
                            text = "v${BuildConfig.VERSION_NAME} · اتصال امن به سرور",
                            color = ZyText2,
                            fontSize = 13.sp,
                        )
                        Spacer(modifier = Modifier.height(20.dp))
                        CircularProgressIndicator(
                            color = ZyBull,
                            strokeWidth = 3.dp,
                            modifier = Modifier.size(34.dp),
                        )
                    }
                }
            }
        }

        // Offline / error recovery overlay
        if (loadError != null) {
            CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Rtl) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(ZyBg0)
                        .padding(24.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Surface(
                        color = ZyBg1,
                        shape = RoundedCornerShape(18.dp),
                    ) {
                        Column(
                            modifier = Modifier.padding(24.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            Text(
                                text = "خطا در اتصال به سرور",
                                color = ZyText1,
                                fontSize = 18.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Spacer(modifier = Modifier.height(8.dp))
                            Text(
                                text = "اتصال اینترنت یا دسترسی به zafroon.zyphron.ir را بررسی کنید و دوباره تلاش نمایید.\n(${loadError.orEmpty()})",
                                color = ZyText2,
                                fontSize = 13.sp,
                                textAlign = TextAlign.Center,
                            )
                            Spacer(modifier = Modifier.height(18.dp))
                            Button(
                                onClick = {
                                    runCatching { webViewRef?.clearCache(false) }
                                    loadError = null
                                    lastJsError = null
                                    isLoading = true
                                    webViewKey += 1
                                },
                                colors = ButtonDefaults.buttonColors(containerColor = ZyAccent),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text("تلاش مجدد", fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }
        }

        // Native In-App Update Overlay Banner (bottom)
        UpdateOverlay(
            state = updateState,
            onDownload = { info, url ->
                scope.launch {
                    updater.downloadAndInstall(url, info.sha256, info.versionName)
                }
            },
            onGrantPermissionAndInstall = { updater.retryPendingInstall() },
            onDismiss = { updater.dismiss() },
            onOpenLegacyInstaller = { updater.openLegacyInstaller() },
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .padding(14.dp),
        )
    }
}

@Composable
private fun UpdateOverlay(
    state: UpdateState,
    onDownload: (ir.zyphron.trader.core.updater.LatestApkInfo, String) -> Unit,
    onGrantPermissionAndInstall: () -> Unit,
    onDismiss: () -> Unit,
    onOpenLegacyInstaller: () -> Unit,
    modifier: Modifier = Modifier,
) {
    if (state is UpdateState.Idle || state is UpdateState.Checking) return

    CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Rtl) {
        Surface(
            modifier = modifier.fillMaxWidth(),
            color = ZyBg2,
            shape = RoundedCornerShape(16.dp),
            shadowElevation = 10.dp,
        ) {
            Column(modifier = Modifier.padding(14.dp)) {
                when (state) {
                    is UpdateState.Available -> {
                        Text(
                            text = "نسخه جدید ZyphronTrade آماده است (v${state.info.versionName})",
                            color = ZyText1,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        val sizeMb = if (state.info.sizeBytes > 0) {
                            String.format("%.1f MB", state.info.sizeBytes / (1024.0 * 1024.0))
                        } else ""
                        if (sizeMb.isNotEmpty() || state.info.changelog.isNotBlank()) {
                            Spacer(modifier = Modifier.height(4.dp))
                            Text(
                                text = listOf(sizeMb, state.info.changelog).filter { it.isNotBlank() }.joinToString(" · "),
                                color = ZyText2,
                                fontSize = 12.sp,
                            )
                        }
                        Spacer(modifier = Modifier.height(10.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(
                                onClick = { onDownload(state.info, state.apkUrl) },
                                colors = ButtonDefaults.buttonColors(containerColor = ZyAccent),
                                modifier = Modifier.weight(1f),
                            ) {
                                Text("دانلود و نصب", fontWeight = FontWeight.Bold)
                            }
                            OutlinedButton(onClick = onDismiss) {
                                Text("بعداً", color = ZyText2)
                            }
                        }
                    }

                    is UpdateState.Downloading -> {
                        val progressText = if (state.totalBytes > 0) {
                            "${(state.progress * 100).toInt()}%"
                        } else {
                            String.format("%.1f MB", state.bytesRead / (1024.0 * 1024.0))
                        }
                        Text(
                            text = "در حال دانلود نسخه v${state.versionName}… ($progressText)",
                            color = ZyText1,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Spacer(modifier = Modifier.height(8.dp))
                        if (state.totalBytes > 0) {
                            LinearProgressIndicator(
                                progress = { state.progress },
                                color = ZyAccent,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        } else {
                            LinearProgressIndicator(
                                color = ZyAccent,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }

                    is UpdateState.Installing -> {
                        Text(
                            text = "در حال آماده‌سازی نصب نسخه v${state.versionName}…",
                            color = ZyText1,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Spacer(modifier = Modifier.height(8.dp))
                        LinearProgressIndicator(color = ZyAccent, modifier = Modifier.fillMaxWidth())
                        Spacer(modifier = Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(
                                onClick = onOpenLegacyInstaller,
                                modifier = Modifier.weight(1f),
                            ) {
                                Text("روش جایگزین نصب", color = ZyAccent)
                            }
                            TextButton(onClick = onDismiss) {
                                Text("بستن", color = ZyText2)
                            }
                        }
                    }

                    is UpdateState.Verifying -> {
                        Text(
                            text = "در حال بررسی اصالت فایل (SHA-256) برای نسخه v${state.versionName}…",
                            color = ZyText1,
                            fontSize = 13.sp,
                        )
                        Spacer(modifier = Modifier.height(8.dp))
                        LinearProgressIndicator(color = ZyBull, modifier = Modifier.fillMaxWidth())
                    }

                    is UpdateState.NeedsInstallPermission -> {
                        Text(
                            text = "برای نصب آپدیت v${state.versionName} مجوز نصب از این منبع را فعال کنید.",
                            color = ZyText1,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Spacer(modifier = Modifier.height(10.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(
                                onClick = onGrantPermissionAndInstall,
                                colors = ButtonDefaults.buttonColors(containerColor = ZyAccent),
                                modifier = Modifier.weight(1f),
                            ) {
                                Text("باز کردن تنظیمات و نصب")
                            }
                            TextButton(onClick = onDismiss) {
                                Text("بستن", color = ZyText2)
                            }
                        }
                    }

                    is UpdateState.ReadyToInstall -> {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "فایل نسخه v${state.versionName} آماده نصب است ✓",
                                color = ZyBull,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            TextButton(onClick = onGrantPermissionAndInstall) {
                                Text("نصب", color = ZyAccent, fontWeight = FontWeight.Bold)
                            }
                        }
                    }

                    is UpdateState.UpToDate -> {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "اپ به‌روز است (v${state.currentVersion}) ✓",
                                color = ZyBull,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                            TextButton(onClick = onDismiss) {
                                Text("باشه", color = ZyText2)
                            }
                        }
                    }

                    is UpdateState.Error -> {
                        Text(
                            text = state.message,
                            color = ZyBear,
                            fontSize = 12.5.sp,
                        )
                        Spacer(modifier = Modifier.height(4.dp))
                        TextButton(onClick = onDismiss) {
                            Text("بستن", color = Color.White)
                        }
                    }

                    else -> Unit
                }
            }
        }
    }
}
