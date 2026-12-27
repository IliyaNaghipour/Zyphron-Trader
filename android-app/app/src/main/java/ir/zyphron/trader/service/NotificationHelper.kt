package ir.zyphron.trader.service

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import ir.zyphron.trader.MainActivity
import ir.zyphron.trader.R
import java.util.concurrent.ConcurrentHashMap

object NotificationHelper {
    const val CH_SERVICE = "live_service_status"
    const val CH_PROPOSALS = "trade_proposals"
    const val CH_PRICE_ALERTS = "price_alerts"
    const val CH_POSITIONS = "positions_events"
    const val CH_RISK_GUARD = "risk_guard"

    private val lastAlertAt = ConcurrentHashMap<String, Long>()

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val mgr = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channels = listOf(
            NotificationChannel(
                CH_SERVICE,
                "سرویس هشدار زنده",
                NotificationManager.IMPORTANCE_LOW,
            ).apply { description = "نشانگر اتصال پس‌زمینه Zyphron Trader" },
            NotificationChannel(
                CH_PROPOSALS,
                "پروپوزال و سیگنال معاملاتی",
                NotificationManager.IMPORTANCE_HIGH,
            ).apply {
                description = "سیگنال‌های جدید آماده بررسی و اجرا"
                enableVibration(true)
            },
            NotificationChannel(
                CH_PRICE_ALERTS,
                "هشدار قیمت و رسم چارت",
                NotificationManager.IMPORTANCE_HIGH,
            ).apply {
                description = "برخورد قیمت به خطوط یا نواحی رسم‌شده"
                enableVibration(true)
            },
            NotificationChannel(
                CH_POSITIONS,
                "پوزیشن‌ها و خطاهای سفارش",
                NotificationManager.IMPORTANCE_DEFAULT,
            ).apply { description = "باز/بسته شدن معامله یا رد شدن سفارش" },
            NotificationChannel(
                CH_RISK_GUARD,
                "قفل ریسک و Prop-Guard",
                NotificationManager.IMPORTANCE_HIGH,
            ).apply {
                description = "هشدارهای بحرانی محدودیت ضرر و امنیت حساب"
                enableVibration(true)
            },
        )
        channels.forEach(mgr::createNotificationChannel)
    }

    fun shouldNotify(dedupeKey: String, cooldownMs: Long = 120_000L, nowMs: Long = System.currentTimeMillis()): Boolean {
        val prev = lastAlertAt[dedupeKey]
        if (prev != null && (nowMs - prev) < cooldownMs) {
            return false
        }
        lastAlertAt[dedupeKey] = nowMs
        return true
    }

    fun channelForWsEvent(type: String): String? = when (type) {
        "drawing_alert" -> CH_PRICE_ALERTS
        "order_error" -> CH_POSITIONS
        "positions_update" -> CH_POSITIONS
        "unified_status" -> CH_PROPOSALS
        "prop_guard_locked" -> CH_RISK_GUARD
        else -> null
    }

    fun postAlert(
        context: Context,
        channelId: String,
        title: String,
        body: String,
        deepLinkTab: String = "hub",
        dedupeKey: String? = null,
        cooldownMs: Long = 120_000L,
    ) {
        if (dedupeKey != null && !shouldNotify(dedupeKey, cooldownMs)) return
        ensureChannels(context)
        val intent = Intent(context, MainActivity::class.java).apply {
            action = Intent.ACTION_VIEW
            data = Uri.parse("zyphron://open?tab=$deepLinkTab")
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val notifId = (dedupeKey ?: "$channelId:$title").hashCode()
        val pi = PendingIntent.getActivity(
            context,
            notifId,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val notif = NotificationCompat.Builder(context, channelId)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setContentIntent(pi)
            .setPriority(
                if (channelId == CH_POSITIONS) NotificationCompat.PRIORITY_DEFAULT
                else NotificationCompat.PRIORITY_HIGH,
            )
            .build()
        try {
            NotificationManagerCompat.from(context).notify(notifId, notif)
        } catch (_: SecurityException) {
            // POST_NOTIFICATIONS permission not granted on Android 13+
        }
    }
}
