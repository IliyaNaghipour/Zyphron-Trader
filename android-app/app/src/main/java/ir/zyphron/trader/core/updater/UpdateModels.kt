package ir.zyphron.trader.core.updater

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class LatestApkInfo(
    @SerialName("app_name") val appName: String = "Zyphron Trader",
    @SerialName("package_id") val packageId: String = "ir.zyphron.trader",
    @SerialName("version_name") val versionName: String,
    @SerialName("version_code") val versionCode: Int,
    @SerialName("filename") val filename: String = "zyphron-trader-latest.apk",
    @SerialName("size_bytes") val sizeBytes: Long = 0L,
    @SerialName("sha256") val sha256: String = "",
    @SerialName("built_at_utc") val builtAtUtc: String = "",
    @SerialName("changelog") val changelog: String = "",
)

sealed interface UpdateState {
    data object Idle : UpdateState
    data object Checking : UpdateState
    data class UpToDate(val currentVersion: String) : UpdateState
    data class Available(val info: LatestApkInfo, val apkUrl: String) : UpdateState
    data class Downloading(
        val versionName: String,
        val bytesRead: Long,
        val totalBytes: Long,
        val progress: Float,
    ) : UpdateState
    data class Verifying(val versionName: String) : UpdateState
    data class NeedsInstallPermission(val filePath: String, val versionName: String) : UpdateState
    data class ReadyToInstall(val filePath: String, val versionName: String) : UpdateState
    data class Installing(val versionName: String, val filePath: String) : UpdateState
    data class Error(val message: String) : UpdateState
}
