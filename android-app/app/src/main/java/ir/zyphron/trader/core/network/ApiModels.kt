package ir.zyphron.trader.core.network

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

@Serializable
data class SessionRefreshRequest(
    @SerialName("refresh_token") val refreshToken: String,
)

@Serializable
data class SessionRefreshResponse(
    @SerialName("access_token") val accessToken: String = "",
    @SerialName("refresh_token") val refreshToken: String = "",
)

@Serializable
data class WatchlistItemDto(
    val symbol: String = "",
    val bid: Double? = null,
    val ask: Double? = null,
    val spread: Double? = null,
    @SerialName("last_close") val lastClose: Double? = null,
    @SerialName("change_pct_24h") val changePct24h: Double? = null,
    val regime: String = "",
)

@Serializable
data class WatchlistGroupDto(
    val name: String = "",
    val items: List<WatchlistItemDto> = emptyList(),
)

@Serializable
data class WatchlistResponseDto(
    val groups: List<WatchlistGroupDto> = emptyList(),
)

@Serializable
data class ControlStateDto(
    val paused: Boolean = false,
    val shadow: Boolean = false,
    @SerialName("auto_trade") val autoTrade: Boolean = false,
)

@Serializable
data class StatusResponseDto(
    val env: String = "",
    val mode: String = "",
    val regime: String = "",
    @SerialName("last_price") val lastPrice: Double? = null,
    @SerialName("broker_connected") val brokerConnected: Boolean = false,
    val reconciled: Boolean = false,
    @SerialName("open_positions_count") val openPositionsCount: Int = 0,
    val equity: Double? = null,
    val control: ControlStateDto = ControlStateDto(),
)

@Serializable
data class PositionDto(
    @SerialName("broker_position_id") val brokerPositionId: Long = 0L,
    val symbol: String = "",
    val direction: Int = 1,
    @SerialName("volume_cents") val volumeCents: Long = 0L,
    val lots: Double? = null,
    @SerialName("entry_price") val entryPrice: Double = 0.0,
    @SerialName("unrealized_pnl") val unrealizedPnl: Double = 0.0,
    val pnl: Double? = null,
)

@Serializable
data class PositionsResponseDto(
    val equity: Double? = null,
    @SerialName("broker_connected") val brokerConnected: Boolean = false,
    val reconciled: Boolean = false,
    val positions: List<PositionDto> = emptyList(),
)

@Serializable
data class ProposalDto(
    @SerialName("proposal_id") val proposalId: String = "",
    val symbol: String = "",
    val direction: Int = 1,
    @SerialName("entry_price") val entryPrice: Double = 0.0,
    @SerialName("rr_ratio") val rrRatio: Double = 0.0,
    val status: String = "",
)

@Serializable
data class ProposalsResponseDto(
    val proposals: List<ProposalDto> = emptyList(),
)

@Serializable
data class PropGuardDto(
    val locked: Boolean = false,
    @SerialName("lock_reason") val lockReason: String? = null,
    @SerialName("daily_loss_pct") val dailyLossPct: Double = 0.0,
    @SerialName("trailing_dd_pct") val trailingDdPct: Double = 0.0,
)

@Serializable
data class WsEnvelopeDto(
    val type: String = "",
    val payload: JsonObject? = null,
)
