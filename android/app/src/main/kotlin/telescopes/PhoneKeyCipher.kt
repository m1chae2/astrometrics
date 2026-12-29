/*
 * Purpose: Encrypt phone keys before they are saved.
 *
 * The secret used to encrypt them is made inside the phone's Android Keystore
 * and can never be read out of it.
 */
package org.astrometrics.remote.telescopes

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

private const val KEYSTORE = "AndroidKeyStore"
private const val SECRET_NAME = "phone_keys"
private const val TRANSFORMATION = "AES/GCM/NoPadding"
private const val TAG_BITS = 128

// GCM makes a 12 byte starting value, which is stored in front of the encrypted text.
private const val START_BYTES = 12

/** Encrypts and decrypts short texts with AES. */
class PhoneKeyCipher {
    /** Turns a phone key into text that is safe to store. */
    fun encrypt(plainText: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secret())
        val encrypted = cipher.iv + cipher.doFinal(plainText.toByteArray())
        return Base64.getEncoder().encodeToString(encrypted)
    }

    /** Turns stored text back into the phone key, or returns null when that is not possible. */
    fun decrypt(storedText: String): String? = try {
        val bytes = Base64.getDecoder().decode(storedText)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, secret(), GCMParameterSpec(TAG_BITS, bytes, 0, START_BYTES))
        String(cipher.doFinal(bytes, START_BYTES, bytes.size - START_BYTES))
    } catch (exception: GeneralSecurityException) {
        null
    } catch (exception: IllegalArgumentException) {
        null
    }

    /** The secret from the Keystore, made the first time it is needed. */
    private fun secret(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        val saved = keyStore.getKey(SECRET_NAME, null) as SecretKey?
        if (saved != null) return saved
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        val purposes = KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        generator.init(
            KeyGenParameterSpec.Builder(SECRET_NAME, purposes)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build(),
        )
        return generator.generateKey()
    }
}
