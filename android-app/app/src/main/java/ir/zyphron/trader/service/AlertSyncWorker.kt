package ir.zyphron.trader.service

import android.content.Context
import androidx.glance.appwidget.updateAll
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import ir.zyphron.trader.core.db.WidgetSnapshotEntity
import ir.zyphron.trader.core.db.ZyphronCacheDb
import ir.zyphron.trader.core.network.ZyphronApiClient
import ir.zyphron.trader.core.security.ZyphronVault
import ir.zyphron.trader.widget.ZyphronGlanceWidget
import java.util.concurrent.TimeUnit

/**
 * Battery-friendly background sync worker (runs every 15 minutes):
 * - Refreshes Room WidgetSnapshotEntity from backend API
 * - Updates the Jetpack Glance home screen widget
 * - Sends native notifications for Prop-Guard locks and new pending proposals
 */
class AlertSyncWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val ctx = applicationContext
        val vault = ZyphronVault(ctx)
        if (vault.getRefreshToken().isNullOrBlank()) {
            return Result.success()
        }
        val api = ZyphronApiClient(vault)
        val db = ZyphronCacheDb.getInstance(ctx)

        val status = api.fetchStatus()
        val watchlist = api.fetchWatchlist()
        val positions = api.fetchPositions()
        val propGuard = api.fetchPropGuard()
        val proposals = api.fetchPendingProposals()

        val xau = watchlist?.groups
            ?.flatMap { it.items }
            ?.firstOrNull { it.symbol.equals("XAUUSD", ignoreCase = true) }

        val floatingPnl = positions?.positions?.sumOf { it.pnl ?: it.unrealizedPnl } ?: 0.0
        val botMode = when {
            status == null -> "OFFLINE"
            status.control.paused -> "PAUSED"
            status.control.shadow -> "SHADOW"
            status.control.autoTrade -> "AUTO"
            else -> "MANUAL"
        }

        val snapshot = WidgetSnapshotEntity(
            id = 1,
            symbol = "XAUUSD",
            bid = xau?.bid ?: status?.lastPrice,
            ask = xau?.ask,
            changePct24h = xau?.changePct24h,
            equity = positions?.equity ?: status?.equity,
            floatingPnl = floatingPnl,
            openPositionsCount = positions?.positions?.size ?: status?.openPositionsCount ?: 0,
            botMode = botMode,
            brokerConnected = positions?.brokerConnected ?: status?.brokerConnected ?: false,
            propGuardLocked = propGuard?.locked ?: false,
            updatedAtMs = System.currentTimeMillis(),
        )
        db.snapshotDao().upsertSnapshot(snapshot)

        if (propGuard?.locked == true) {
            NotificationHelper.postAlert(
                ctx,
                NotificationHelper.CH_RISK_GUARD,
                "قفل Prop-Guard فعال شد",
                propGuard.lockReason ?: "محدودیت ضرر روزانه/دراوداون لمس شد.",
                deepLinkTab = "hub",
                dedupeKey = "prop_guard_locked",
                cooldownMs = 1_800_000L,
            )
        }

        val pendingCount = proposals?.proposals?.count { it.status == "PENDING" } ?: 0
        if (pendingCount > 0) {
            val top = proposals?.proposals?.firstOrNull { it.status == "PENDING" }
            val detail = if (top != null) {
                val side = if (top.direction == 1) "BUY" else "SELL"
                "$pendingCount پروپوزال در انتظار بررسی (جدید: ${top.symbol} $side @ ${top.entryPrice})"
            } else {
                "$pendingCount پروپوزال معاملاتی در انتظار تأیید است."
            }
            NotificationHelper.postAlert(
                ctx,
                NotificationHelper.CH_PROPOSALS,
                "پروپوزال معاملاتی جدید",
                detail,
                deepLinkTab = "positions",
                dedupeKey = "pending_proposals:$pendingCount:${top?.proposalId}",
                cooldownMs = 900_000L,
            )
        }

        runCatching { ZyphronGlanceWidget().updateAll(ctx) }
        return Result.success()
    }

    companion object {
        private const val WORK_NAME = "zyphron_periodic_sync"

        fun schedulePeriodic(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val req = PeriodicWorkRequestBuilder<AlertSyncWorker>(15, TimeUnit.MINUTES)
                .setConstraints(constraints)
                .build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork(
                WORK_NAME,
                ExistingPeriodicWorkPolicy.KEEP,
                req,
            )
        }

        fun runNow(context: Context) {
            val req = OneTimeWorkRequestBuilder<AlertSyncWorker>().build()
            WorkManager.getInstance(context).enqueue(req)
        }
    }
}
