/*
 * Purpose: Read the QR code the desktop app shows for setting up a phone.
 *
 * The code holds a link such as
 * astrometrics-phone://connect?v=1&name=Laptop&host=laptop.local&address=192.168.1.20&port=5000&key=...
 * It is only ever read from a scan the user started.
 */
package org.astrometrics.remote.telescopes

import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder

private const val SCHEME = "astrometrics-phone"
private const val ACTION = "connect"
private const val SUPPORTED_VERSION = 1

// The version of codes that named a port of their own. Such a code no longer works.
private const val WITHDRAWN_VERSION = 2
private const val KEY_CHARACTERS = 12

// A network name or IPv4 address: nothing that could change where the key is sent.
private val HOST_NAME = Regex("[A-Za-z0-9._-]+")

/** What a scanned code of ours turned out to be. */
sealed interface PairingCode {
    /** Everything needed to add one desktop. */
    data class Desktop(
        val name: String,
        val host: String,
        val address: String?,
        val port: Int,
        val phoneKey: String,
    ) : PairingCode {
        /** Leaves the key out, so that it cannot end up in a log by accident. */
        override fun toString(): String = "Desktop($name, $host, $address, $port)"
    }

    /** A code this app is too old to read. */
    data object FromNewerVersion : PairingCode

    /** A code that no longer works. The computer now shows another one. */
    data object OutOfDate : PairingCode
}

/** Reads the text of a scanned code. Returns null when it is not a usable code of ours. */
fun parsePairingCode(text: String): PairingCode? {
    val values = queryValues(text) ?: return null
    val version = values["v"]?.toIntOrNull() ?: return null
    if (version == WITHDRAWN_VERSION) return PairingCode.OutOfDate
    if (version > SUPPORTED_VERSION) return PairingCode.FromNewerVersion
    if (version != SUPPORTED_VERSION) return null

    val host = values["host"]?.takeIf { HOST_NAME.matches(it) } ?: return null
    val port = values["port"]?.let { parsePort(it) } ?: return null
    val key = values["key"]?.takeIf { isValidPhoneKey(it) && it.count { c -> c != '-' } == KEY_CHARACTERS }
        ?: return null
    // The address may be left out, but must be right when it is there.
    val address = values["address"]?.ifEmpty { null }
    if (address != null && !isValidIpv4(address)) return null

    val name = values["name"]?.trim().orEmpty().ifEmpty { host }
    return PairingCode.Desktop(name, host, address, port, key)
}

/** The decoded parameters of one of our links, or null for any other text. */
private fun queryValues(text: String): Map<String, String>? = try {
    val link = URI(text)
    if (link.scheme != SCHEME || link.authority != ACTION) {
        null
    } else {
        link.rawQuery?.split('&')?.associate { part ->
            val name = part.substringBefore('=')
            // In a link a plus sign is itself, but the decoder would turn it into a space.
            val value = part.substringAfter('=', "").replace("+", "%2B")
            name to URLDecoder.decode(value, Charsets.UTF_8)
        }
    }
} catch (exception: URISyntaxException) {
    null
} catch (exception: IllegalArgumentException) {
    // A percent sign that is not followed by two digits.
    null
}
