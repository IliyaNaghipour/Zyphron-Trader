package ir.zyphron.trader.core.network

import ir.zyphron.trader.BuildConfig
import ir.zyphron.trader.core.security.ZyphronVault
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit

/**
 * Lightweight OkHttp client used by background services (AlertSyncWorker, LiveAlertService,
 * and Glance Home Screen Widget) using the shared Keystore refresh token.
 */
class ZyphronApiClient(
    private val vault: ZyphronVault,
    val okHttp: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build(),
) {
    val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    private val refreshMutex = Mutex()
    @Volatile
    private var cachedAccessToken: String? = null

    suspend fun getValidAccessToken(forceRefresh: Boolean = false): String? = refreshMutex.withLock {
        if (!forceRefresh && !cachedAccessToken.isNullOrBlank()) {
            return@withLock cachedAccessToken
        }
        val refreshToken = vault.getRefreshToken() ?: return@withLock null
        withContext(Dispatchers.IO) {
            try {
                val payload = json.encodeToString(
                    SessionRefreshRequest.serializer(),
                    SessionRefreshRequest(refreshToken),
                )
                val req = Request.Builder()
                    .url("${BuildConfig.API_BASE_URL}/api/auth/session/refresh")
                    .post(payload.toRequestBody("application/json".toMediaType()))
                    .build()
                okHttp.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        if (resp.code == 401 || resp.code == 403) {
                            cachedAccessToken = null
                        }
                        return@withContext null
                    }
                    val body = resp.body?.string().orEmpty()
                    val parsed = json.decodeFromString(SessionRefreshResponse.serializer(), body)
                    if (parsed.accessToken.isNotBlank() && parsed.refreshToken.isNotBlank()) {
                        cachedAccessToken = parsed.accessToken
                        vault.setRefreshToken(parsed.refreshToken)
                        return@withContext parsed.accessToken
                    }
                }
            } catch (_: Exception) {
                // Keep stored refresh token on transient network failure
            }
            null
        }
    }

    private suspend fun getJson(path: String, retried: Boolean = false): String? = withContext(Dispatchers.IO) {
        val tok = getValidAccessToken() ?: return@withContext null
        try {
            val req = Request.Builder()
                .url("${BuildConfig.API_BASE_URL}$path")
                .header("Authorization", "Bearer $tok")
                .build()
            okHttp.newCall(req).execute().use { resp ->
                if (resp.code == 401 && !retried) {
                    val fresh = getValidAccessToken(forceRefresh = true)
                    if (fresh != null) {
                        return@withContext getJson(path, retried = true)
                    }
                    return@withContext null
                }
                if (!resp.isSuccessful) return@withContext null
                resp.body?.string()
            }
        } catch (_: Exception) {
            null
        }
    }

    suspend fun fetchStatus(): StatusResponseDto? =
        getJson("/api/status")?.let {
            runCatching { json.decodeFromString(StatusResponseDto.serializer(), it) }.getOrNull()
        }

    suspend fun fetchWatchlist(): WatchlistResponseDto? =
        getJson("/api/v2/watchlist")?.let {
            runCatching { json.decodeFromString(WatchlistResponseDto.serializer(), it) }.getOrNull()
        }

    suspend fun fetchPositions(): PositionsResponseDto? =
        getJson("/api/v2/positions")?.let {
            runCatching { json.decodeFromString(PositionsResponseDto.serializer(), it) }.getOrNull()
        }

    suspend fun fetchPendingProposals(): ProposalsResponseDto? =
        getJson("/api/v2/proposals?status=PENDING")?.let {
            runCatching { json.decodeFromString(ProposalsResponseDto.serializer(), it) }.getOrNull()
        }

    suspend fun fetchPropGuard(): PropGuardDto? =
        getJson("/api/v2/prop-guard")?.let {
            runCatching { json.decodeFromString(PropGuardDto.serializer(), it) }.getOrNull()
        }
}
