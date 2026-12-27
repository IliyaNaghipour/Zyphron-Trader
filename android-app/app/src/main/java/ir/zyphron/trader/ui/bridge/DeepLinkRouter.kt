package ir.zyphron.trader.ui.bridge

import java.net.URI

sealed interface DeepLinkTarget {
    data class AuthUrl(val rawUrl: String) : DeepLinkTarget
    data class CTraderCallback(val rawUrl: String) : DeepLinkTarget
    data class OpenTab(val tab: String) : DeepLinkTarget
}

object DeepLinkRouter {
    private val ALLOWED_TABS = setOf("watchlist", "chart", "positions", "strategies", "brokers", "hub")

    fun parse(rawUrl: String?): DeepLinkTarget? {
        if (rawUrl.isNullOrBlank()) return null
        val uri = runCatching { URI(rawUrl) }.getOrNull() ?: return null
        if (!"zyphron".equals(uri.scheme, ignoreCase = true)) return null
        val host = uri.host?.lowercase().orEmpty()
        val path = uri.path?.trim('/').orEmpty().lowercase()
        val route = if (path.isEmpty()) host else "$host/$path"
        return when {
            route == "auth" -> DeepLinkTarget.AuthUrl(rawUrl)
            route == "ctrader/callback" -> DeepLinkTarget.CTraderCallback(rawUrl)
            route == "broker" || route == "brokers" -> DeepLinkTarget.OpenTab("brokers")
            route == "open" -> {
                val tab = extractQueryParam(uri.rawQuery, "tab")?.lowercase()
                if (tab != null && tab in ALLOWED_TABS) DeepLinkTarget.OpenTab(tab) else null
            }
            else -> null
        }
    }

    private fun extractQueryParam(rawQuery: String?, key: String): String? {
        if (rawQuery.isNullOrBlank()) return null
        for (pair in rawQuery.split('&')) {
            val idx = pair.indexOf('=')
            val k = if (idx >= 0) pair.substring(0, idx) else pair
            if (k == key && idx >= 0) {
                return pair.substring(idx + 1)
            }
        }
        return null
    }
}
