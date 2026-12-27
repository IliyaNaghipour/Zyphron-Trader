package ir.zyphron.trader

import ir.zyphron.trader.core.updater.InAppUpdater
import ir.zyphron.trader.core.updater.LatestApkInfo
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class InAppUpdaterTest {
    private val json = Json { ignoreUnknownKeys = true; coerceInputValues = true }

    @Test
    fun comparesVersionCodesCorrectly() {
        assertTrue(InAppUpdater.isUpdateAvailable(currentVersionCode = 200, remoteVersionCode = 201))
        assertFalse(InAppUpdater.isUpdateAvailable(currentVersionCode = 200, remoteVersionCode = 200))
        assertFalse(InAppUpdater.isUpdateAvailable(currentVersionCode = 201, remoteVersionCode = 200))
    }

    @Test
    fun computesExpectedSha256Hex() {
        val actual = InAppUpdater.sha256Hex("hello".toByteArray(Charsets.UTF_8))
        assertEquals(64, actual.length)
        assertEquals(
            "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
            actual,
        )
    }

    @Test
    fun parsesLatestApkJsonPayload() {
        val raw = """
            {
              "app_name": "Zyphron Trader",
              "package_id": "ir.zyphron.trader",
              "version_name": "2.1.0",
              "version_code": 210,
              "filename": "zyphron-trader-v2.1.0.apk",
              "size_bytes": 8421000,
              "sha256": "abcdef1234567890",
              "built_at_utc": "2026-12-27T19:00:00Z",
              "extra_future_field": true
            }
        """.trimIndent()
        val info = json.decodeFromString(LatestApkInfo.serializer(), raw)
        assertEquals("2.1.0", info.versionName)
        assertEquals(210, info.versionCode)
        assertEquals("zyphron-trader-v2.1.0.apk", info.filename)
        assertEquals("abcdef1234567890", info.sha256)
    }

    @Test
    fun mapsInstallFailureStatusesToPersianMessages() {
        val conflict = InAppUpdater.mapInstallFailureMessage(
            android.content.pm.PackageInstaller.STATUS_FAILURE_CONFLICT,
            null,
        )
        val storage = InAppUpdater.mapInstallFailureMessage(
            android.content.pm.PackageInstaller.STATUS_FAILURE_STORAGE,
            "No space",
        )
        val fallback = InAppUpdater.mapInstallFailureMessage(999, "Unknown error")
        assertTrue(conflict.contains("تداخل"))
        assertTrue(storage.contains("فضای") && storage.contains("No space"))
        assertTrue(fallback.isNotBlank() && fallback.contains("Unknown error"))
    }
}
