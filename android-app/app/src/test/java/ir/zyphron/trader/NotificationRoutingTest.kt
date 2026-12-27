package ir.zyphron.trader

import ir.zyphron.trader.service.NotificationHelper
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NotificationRoutingTest {
    @Test
    fun mapsWsEventsToExpectedChannels() {
        assertEquals(NotificationHelper.CH_PRICE_ALERTS, NotificationHelper.channelForWsEvent("drawing_alert"))
        assertEquals(NotificationHelper.CH_POSITIONS, NotificationHelper.channelForWsEvent("order_error"))
        assertEquals(NotificationHelper.CH_PROPOSALS, NotificationHelper.channelForWsEvent("unified_status"))
        assertEquals(NotificationHelper.CH_RISK_GUARD, NotificationHelper.channelForWsEvent("prop_guard_locked"))
        assertNull(NotificationHelper.channelForWsEvent("watchlist_tick"))
    }

    @Test
    fun dedupesRepeatedNotificationsWithinCooldown() {
        val key = "test_dedupe_key_unique"
        assertTrue(NotificationHelper.shouldNotify(key, cooldownMs = 60_000L, nowMs = 1_000L))
        assertFalse(NotificationHelper.shouldNotify(key, cooldownMs = 60_000L, nowMs = 30_000L))
        assertTrue(NotificationHelper.shouldNotify(key, cooldownMs = 60_000L, nowMs = 62_000L))
    }
}
