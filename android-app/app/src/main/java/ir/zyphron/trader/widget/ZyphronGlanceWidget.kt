package ir.zyphron.trader.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import ir.zyphron.trader.MainActivity
import ir.zyphron.trader.core.db.WidgetSnapshotEntity
import ir.zyphron.trader.core.db.ZyphronCacheDb
import ir.zyphron.trader.service.AlertSyncWorker
import java.util.Locale

class ZyphronGlanceWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val snap = runCatching {
            ZyphronCacheDb.getInstance(context).snapshotDao().getSnapshot()
        }.getOrNull() ?: WidgetSnapshotEntity()

        provideContent {
            WidgetContent(snap)
        }
    }
}

@Composable
private fun WidgetContent(snap: WidgetSnapshotEntity) {
    val bg = Color(0xFF131722)
    val text1 = Color(0xFFF1F5F9)
    val text2 = Color(0xFF94A3B8)
    val bull = Color(0xFF22C55E)
    val bear = Color(0xFFF23645)
    val accent = Color(0xFF2962FF)
    val warn = Color(0xFFF59E0B)

    val priceText = snap.bid?.let { String.format(Locale.US, "%.2f", it) } ?: "—"
    val chgVal = snap.changePct24h ?: 0.0
    val chgText = snap.changePct24h?.let { String.format(Locale.US, "%+.2f%%", it) } ?: ""
    val pnlText = String.format(Locale.US, "%+.2f$", snap.floatingPnl)
    val pnlColor = if (snap.floatingPnl >= 0.0) bull else bear
    val badgeColor = when {
        snap.propGuardLocked -> bear
        snap.botMode == "AUTO" -> bull
        snap.botMode == "PAUSED" -> warn
        snap.botMode == "SHADOW" -> accent
        else -> text2
    }

    Column(
        modifier = GlanceModifier
            .fillMaxSize()
            .background(bg)
            .cornerRadius(16.dp)
            .padding(12.dp)
            .clickable(actionStartActivity<MainActivity>()),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = snap.symbol,
                style = TextStyle(color = ColorProvider(text1), fontSize = 14.sp, fontWeight = FontWeight.Bold),
            )
            Spacer(modifier = GlanceModifier.width(6.dp))
            Text(
                text = if (snap.propGuardLocked) "LOCKED" else snap.botMode,
                style = TextStyle(color = ColorProvider(badgeColor), fontSize = 10.sp, fontWeight = FontWeight.Bold),
            )
            Spacer(modifier = GlanceModifier.defaultWeight())
            Text(
                text = "↻",
                style = TextStyle(color = ColorProvider(accent), fontSize = 16.sp, fontWeight = FontWeight.Bold),
                modifier = GlanceModifier
                    .padding(horizontal = 4.dp)
                    .clickable(actionRunCallback<RefreshWidgetAction>()),
            )
        }

        Spacer(modifier = GlanceModifier.height(4.dp))

        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.Bottom,
        ) {
            Text(
                text = priceText,
                style = TextStyle(color = ColorProvider(text1), fontSize = 20.sp, fontWeight = FontWeight.Bold),
            )
            if (chgText.isNotEmpty()) {
                Spacer(modifier = GlanceModifier.width(6.dp))
                Text(
                    text = chgText,
                    style = TextStyle(
                        color = ColorProvider(if (chgVal >= 0.0) bull else bear),
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Medium,
                    ),
                )
            }
        }

        Spacer(modifier = GlanceModifier.height(6.dp))

        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "Positions: ${snap.openPositionsCount}",
                style = TextStyle(color = ColorProvider(text2), fontSize = 11.sp),
            )
            Spacer(modifier = GlanceModifier.defaultWeight())
            Text(
                text = "PnL $pnlText",
                style = TextStyle(color = ColorProvider(pnlColor), fontSize = 12.sp, fontWeight = FontWeight.Bold),
            )
        }
    }
}

class RefreshWidgetAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        AlertSyncWorker.runNow(context)
    }
}

class ZyphronWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ZyphronGlanceWidget()
}
