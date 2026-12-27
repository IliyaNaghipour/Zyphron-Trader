package ir.zyphron.trader.core.network

import ir.zyphron.trader.BuildConfig
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.Response
import okhttp3.Request
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.net.URLEncoder

/**
 * Reconnecting WebSocket client for native background alerts (LiveAlertService).
 * Automatically rotates JWT tokens on close code 4401 and runs a 25s stale watchdog.
 */
class LiveWsClient(
    private val api: ZyphronApiClient,
    private val scope: CoroutineScope,
) {
    private val _events = MutableSharedFlow<WsEnvelopeDto>(extraBufferCapacity = 64)
    val events: SharedFlow<WsEnvelopeDto> = _events.asSharedFlow()

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    private var ws: WebSocket? = null
    private var reconnectJob: Job? = null
    private var watchdogJob: Job? = null
    @Volatile
    private var stopped = false
    @Volatile
    private var lastMsgAtMs = 0L
    private var backoffMs = 3_000L

    fun start() {
        stopped = false
        startWatchdog()
        scope.launch { connect(forceRefresh = false) }
    }

    fun stop() {
        stopped = true
        reconnectJob?.cancel()
        watchdogJob?.cancel()
        ws?.close(1000, "Service stopped")
        ws = null
        _connected.value = false
    }

    private fun startWatchdog() {
        watchdogJob?.cancel()
        watchdogJob = scope.launch {
            while (isActive && !stopped) {
                delay(15_000L)
                if (_connected.value && (System.currentTimeMillis() - lastMsgAtMs) > 35_000L) {
                    ws?.cancel()
                }
            }
        }
    }

    private suspend fun connect(forceRefresh: Boolean) {
        if (stopped) return
        val token = api.getValidAccessToken(forceRefresh = forceRefresh)
        if (token.isNullOrBlank()) {
            scheduleReconnect(forceRefresh = false, delayMs = 30_000L)
            return
        }
        val encodedTok = URLEncoder.encode(token, "UTF-8")
        val req = Request.Builder()
            .url("${BuildConfig.WS_BASE_URL}?token=$encodedTok")
            .build()

        ws?.cancel()
        ws = api.okHttp.newWebSocket(
            req,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    lastMsgAtMs = System.currentTimeMillis()
                    backoffMs = 3_000L
                    _connected.value = true
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    lastMsgAtMs = System.currentTimeMillis()
                    runCatching {
                        api.json.decodeFromString(WsEnvelopeDto.serializer(), text)
                    }.getOrNull()?.let { env ->
                        _events.tryEmit(env)
                    }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(code, reason)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    _connected.value = false
                    if (!stopped) {
                        scheduleReconnect(forceRefresh = (code == 4401), delayMs = backoffMs)
                        backoffMs = (backoffMs * 2).coerceAtMost(60_000L)
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    _connected.value = false
                    if (!stopped) {
                        scheduleReconnect(forceRefresh = false, delayMs = backoffMs)
                        backoffMs = (backoffMs * 2).coerceAtMost(60_000L)
                    }
                }
            },
        )
    }

    private fun scheduleReconnect(forceRefresh: Boolean, delayMs: Long) {
        if (stopped) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(delayMs)
            connect(forceRefresh = forceRefresh)
        }
    }
}
