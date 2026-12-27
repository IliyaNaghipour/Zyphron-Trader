package ir.zyphron.trader.core.db

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase

@Entity(tableName = "widget_snapshot")
data class WidgetSnapshotEntity(
    @PrimaryKey val id: Int = 1,
    val symbol: String = "XAUUSD",
    val bid: Double? = null,
    val ask: Double? = null,
    val changePct24h: Double? = null,
    val equity: Double? = null,
    val floatingPnl: Double = 0.0,
    val openPositionsCount: Int = 0,
    val botMode: String = "OFFLINE",
    val brokerConnected: Boolean = false,
    val propGuardLocked: Boolean = false,
    val updatedAtMs: Long = 0L,
)

@Entity(tableName = "alert_log")
data class AlertLogEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0L,
    val category: String,
    val title: String,
    val body: String,
    val createdAtMs: Long,
)

@Dao
interface SnapshotDao {
    @Query("SELECT * FROM widget_snapshot WHERE id = 1")
    suspend fun getSnapshot(): WidgetSnapshotEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertSnapshot(snapshot: WidgetSnapshotEntity)

    @Insert
    suspend fun insertAlert(entry: AlertLogEntity)

    @Query("SELECT * FROM alert_log ORDER BY createdAtMs DESC LIMIT 50")
    suspend fun recentAlerts(): List<AlertLogEntity>

    @Query("DELETE FROM alert_log WHERE id NOT IN (SELECT id FROM alert_log ORDER BY createdAtMs DESC LIMIT 100)")
    suspend fun pruneAlerts()
}

@Database(
    entities = [WidgetSnapshotEntity::class, AlertLogEntity::class],
    version = 1,
    exportSchema = false,
)
abstract class ZyphronCacheDb : RoomDatabase() {
    abstract fun snapshotDao(): SnapshotDao

    companion object {
        @Volatile
        private var instance: ZyphronCacheDb? = null

        fun getInstance(context: Context): ZyphronCacheDb =
            instance ?: synchronized(this) {
                instance ?: Room.databaseBuilder(
                    context.applicationContext,
                    ZyphronCacheDb::class.java,
                    "zyphron_cache.db",
                ).fallbackToDestructiveMigration().build().also { instance = it }
            }
    }
}
