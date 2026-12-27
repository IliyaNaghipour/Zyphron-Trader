package ir.zyphron.trader

import ir.zyphron.trader.ui.bridge.DeepLinkRouter
import ir.zyphron.trader.ui.bridge.DeepLinkTarget
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DeepLinkAndBridgeTest {
    @Test
    fun parsesAuthDeepLink() {
        val url = "zyphron://auth?challenge=abc123&code=654321"
        val target = DeepLinkRouter.parse(url)
        assertTrue(target is DeepLinkTarget.AuthUrl)
        assertEquals(url, (target as DeepLinkTarget.AuthUrl).rawUrl)
    }

    @Test
    fun parsesCTraderCallbackDeepLink() {
        val url = "zyphron://ctrader/callback?status=ok&conn=12"
        val target = DeepLinkRouter.parse(url)
        assertTrue(target is DeepLinkTarget.CTraderCallback)
        assertEquals(url, (target as DeepLinkTarget.CTraderCallback).rawUrl)
    }

    @Test
    fun parsesOpenTabAndBrokerDeepLinks() {
        assertEquals(DeepLinkTarget.OpenTab("positions"), DeepLinkRouter.parse("zyphron://open?tab=positions"))
        assertEquals(DeepLinkTarget.OpenTab("brokers"), DeepLinkRouter.parse("zyphron://broker"))
        assertNull(DeepLinkRouter.parse("zyphron://open?tab=invalid"))
        assertNull(DeepLinkRouter.parse("https://evil.example/auth"))
    }
}
