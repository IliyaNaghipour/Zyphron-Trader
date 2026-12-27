package ir.zyphron.trader.service

import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import ir.zyphron.trader.MainActivity
import ir.zyphron.trader.R
import ir.zyphron.trader.core.db.AlertLogEntity
import ir.zyphron.trader.core.db.ZyphronCacheDb
import ir.zyphron.trader.core.network.LiveWsClient
import ir.zyphron.trader.core.network.WsEnvelopeDto
import ir.zyphron.trader.core.network.ZyphronApiClient
import ir.zyphron.trader.core.security.ZyphronVault
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/**
 * Opt-in foreground service that maintains a lightweight WebSocket connection to
 * wss://zafroon.zyphron.ir/ws/live and delivers instant native Android alerts.
 */
class LiveAlertService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var wsClient: LiveWsClient? = null
    private lateinit var db: ZyphronCacheDb

    override fun onCreate() {
        super.onCreate()
        NotificationHelper.ensureChannels(this)
        db = ZyphronCacheDb.getInstance(this)
        val vault = ZyphronVault(this)
        val api = ZyphronApiClient(vault)
        wsClient = LiveWsClient(api, scope).also { client ->
            scope.launch {
                client.events.collect { ev -> handleEvent(ev) }
            }
            client.start()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        val openIntent = Intent(this, MainActivity::class.java)
        val pi = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val notif = NotificationCompat.Builder(this, NotificationHelper.CH_SERVICE)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle("Zyphron Trader")
            .setContentText("هشدار زنده بازار و معاملات فعال است")
            .setOngoing(true)
            .setContentIntent(pi)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build()
        startForeground(SERVICE_NOTIF_ID, notif)
        return START_STICKY
    }

    private suspend fun handleEvent(ev: WsEnvelopeDto) {
        val channel = NotificationHelper.channelForWsEvent(ev.type) ?: return
        val p = ev.payload ?: return
        when (ev.type) {
            "drawing_alert" -> {
                val sym = p["symbol"]?.jsonPrimitive?.contentOrNull.orEmpty()
                val px = p["price"]?.jsonPrimitive?.contentOrNull.orEmpty()
                val lbl = p["label"]?.jsonPrimitive?.contentOrNull.orEmpty().ifBlank { "سطح قیمت" }
                val title = "هشدار قیمت $sym"
                val body = "$lbl در قیمت $px فعال شد"
                NotificationHelper.postAlert(this, channel, title, body, "chart", "draw:$sym:$lbl", 180_000L)
                logAlert(ev.type, title, body)
            }
            "order_error" -> {
                val code = p["code"]?.jsonPrimitive?.contentOrNull.orEmpty()
                val desc = p["description"]?.jsonPrimitive?.contentOrNull.orEmpty()
                val title = "خطای سفارش [$code]"
                NotificationHelper.postAlert(this, channel, title, desc, "positions", "err:$code", 300_000L)
                logAlert(ev.type, title, desc)
            }
            "unified_status" -> {
                val dir = p["direction"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0
                val score = p["confluence_score"]?.jsonPrimitive?.contentOrNull?.toDoubleOrNull() ?: 0.0
                val sym = p["symbol"]?.jsonPrimitive?.contentOrNull ?: "XAUUSD"
                val filt = p["filter_reason"]?.jsonPrimitive?.contentOrNull
                if (dir != 0 && score >= 75.0 && filt.isNullOrBlank()) {
                    val side = if (dir == 1) "خرید (BUY)" else "فروش (SELL)"
                    val title = "سیگنال قوی $sym · $side"
                    val body = "امتیاز Confluence: ${score.toInt()}%"
                    NotificationHelper.postAlert(this, channel, title, body, "strategies", "sig:$sym:$dir", 600_000L)
                    logAlert(ev.type, title, body)
                }
            }
        }
    }

    private suspend fun logAlert(category: String, title: String, body: String) {
        runCatching {
            db.snapshotDao().insertAlert(
                AlertLogEntity(
                    category = category,
                    title = title,
                    body = body,
                    createdAtMs = System.currentTimeMillis(),
                ),
            )
            db.snapshotDao().pruneAlerts()
        }
    }

    override fun onDestroy() {
        wsClient?.stop()
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val SERVICE_NOTIF_ID = 4101
        const val ACTION_STOP = "ir.zyphron.trader.action.STOP_ALERTS"

        fun start(context: Context) {
            val intent = Intent(context, LiveAlertService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                ContextCompat.startForegroundService(context, intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, LiveAlertService::class.java).apply { action = ACTION_STOP }
            context.stopService(intent)
        }
    }
}
