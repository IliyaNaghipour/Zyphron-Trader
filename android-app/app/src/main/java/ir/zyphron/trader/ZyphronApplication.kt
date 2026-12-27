package ir.zyphron.trader

import android.app.Application
import ir.zyphron.trader.service.AlertSyncWorker
import ir.zyphron.trader.service.NotificationHelper

class ZyphronApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        NotificationHelper.ensureChannels(this)
        AlertSyncWorker.schedulePeriodic(this)
    }
}
