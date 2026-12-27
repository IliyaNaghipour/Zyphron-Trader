package ir.zyphron.trader

import ir.zyphron.trader.core.network.PositionsResponseDto
import ir.zyphron.trader.core.network.StatusResponseDto
import ir.zyphron.trader.core.network.WatchlistResponseDto
import ir.zyphron.trader.core.network.WsEnvelopeDto
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ApiModelsTest {
    private val json = Json { ignoreUnknownKeys = true; coerceInputValues = true }

    @Test
    fun parsesWatchlistResponse() {
        val raw = """
            {
              "groups": [
                {
                  "name": "Metals",
                  "items": [
                    { "symbol": "XAUUSD", "bid": 2651.25, "ask": 2651.45, "spread": 0.20, "change_pct_24h": 0.42, "regime": "TRENDING" }
                  ]
                }
              ]
            }
        """.trimIndent()
        val dto = json.decodeFromString(WatchlistResponseDto.serializer(), raw)
        assertEquals(1, dto.groups.size)
        assertEquals("XAUUSD", dto.groups.first().items.first().symbol)
        assertEquals(2651.25, dto.groups.first().items.first().bid ?: 0.0, 0.001)
    }

    @Test
    fun parsesStatusAndPositionsAndWsEnvelope() {
        val st = json.decodeFromString(
            StatusResponseDto.serializer(),
            """{"env":"DEMO","broker_connected":true,"equity":1042.5,"open_positions_count":1,"control":{"auto_trade":true,"paused":false,"shadow":false}}""",
        )
        assertTrue(st.brokerConnected)
        assertTrue(st.control.autoTrade)
        assertEquals(1042.5, st.equity ?: 0.0, 0.01)

        val pos = json.decodeFromString(
            PositionsResponseDto.serializer(),
            """{"equity":1042.5,"broker_connected":true,"reconciled":true,"positions":[{"broker_position_id":99,"symbol":"XAUUSD","direction":1,"pnl":12.4}]}""",
        )
        assertEquals(1, pos.positions.size)
        assertEquals(12.4, pos.positions.first().pnl ?: 0.0, 0.01)

        val ev = json.decodeFromString(
            WsEnvelopeDto.serializer(),
            """{"type":"drawing_alert","payload":{"symbol":"XAUUSD","price":2650.0,"label":"OB"}}""",
        )
        assertEquals("drawing_alert", ev.type)
    }
}
