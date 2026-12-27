package ir.zyphron.trader.core.security

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Hardware-backed AES-256-GCM encrypted key-value store.
 * Preserves the exact alias ("zyphron_vault_aes_key_v1") and SharedPreferences name
 * ("zyphron_vault_prefs") from v1.0.0 so upgrades keep existing user sessions intact.
 */
class ZyphronVault(private val context: Context) {
    private val prefs: SharedPreferences by lazy {
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    }

    @Synchronized
    private fun getOrCreateKey(): SecretKey {
        val ks = KeyStore.getInstance(KEYSTORE_PROVIDER)
        ks.load(null)
        if (ks.containsAlias(KEY_ALIAS)) {
            val entry = ks.getEntry(KEY_ALIAS, null) as KeyStore.SecretKeyEntry
            return entry.secretKey
        }
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE_PROVIDER)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setRandomizedEncryptionRequired(true)
            .build()
        kg.init(spec)
        return kg.generateKey()
    }

    fun set(key: String, value: String) {
        if (key.isBlank()) return
        val secretKey = getOrCreateKey()
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey)
        val iv = cipher.iv
        val ct = cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
        val encoded = Base64.encodeToString(iv, Base64.NO_WRAP) +
            ":" +
            Base64.encodeToString(ct, Base64.NO_WRAP)
        prefs.edit().putString(key, encoded).apply()
    }

    fun get(key: String): String? {
        if (key.isBlank()) return null
        val encoded = prefs.getString(key, null) ?: return null
        val sepIdx = encoded.indexOf(':')
        if (sepIdx <= 0) return null
        return try {
            val iv = Base64.decode(encoded.substring(0, sepIdx), Base64.NO_WRAP)
            val ct = Base64.decode(encoded.substring(sepIdx + 1), Base64.NO_WRAP)
            val secretKey = getOrCreateKey()
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, secretKey, GCMParameterSpec(GCM_TAG_BITS, iv))
            String(cipher.doFinal(ct), StandardCharsets.UTF_8)
        } catch (_: Exception) {
            prefs.edit().remove(key).apply()
            null
        }
    }

    fun remove(key: String) {
        if (key.isNotBlank()) {
            prefs.edit().remove(key).apply()
        }
    }

    fun getRefreshToken(): String? = get(KEY_REFRESH_TOKEN)

    fun setRefreshToken(token: String) = set(KEY_REFRESH_TOKEN, token)

    fun clearRefreshToken() = remove(KEY_REFRESH_TOKEN)

    fun isAlertsEnabled(): Boolean = prefs.getBoolean(KEY_ALERTS_ENABLED, false)

    fun setAlertsEnabled(enabled: Boolean) {
        prefs.edit().putBoolean(KEY_ALERTS_ENABLED, enabled).apply()
    }

    companion object {
        private const val KEY_ALIAS = "zyphron_vault_aes_key_v1"
        private const val KEYSTORE_PROVIDER = "AndroidKeyStore"
        private const val PREFS_NAME = "zyphron_vault_prefs"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val GCM_TAG_BITS = 128

        const val KEY_REFRESH_TOKEN = "pip_refresh_token"
        private const val KEY_ALERTS_ENABLED = "zyphron_live_alerts_enabled"
    }
}
