// Purpose: Check the parts of a connection, whether typed, scanned or read from the saved list.
package org.astrometrics.remote.telescopes

/** True when the host is not empty and has no spaces. */
fun isValidHost(host: String): Boolean = host.isNotEmpty() && host.none { it.isWhitespace() }

/** True when the port is a real network port number. */
fun isValidPort(port: Int): Boolean = port in 1..65535

/** Reads typed port text, or returns null when it is not an allowed port. */
fun parsePort(text: String): Int? = text.trim().toIntOrNull()?.takeIf { isValidPort(it) }

/**
 * True when the text can be a phone key, such as K7QF-2MXP-9RTD. Case and dashes
 * do not matter to the desktop, so only the characters are checked here.
 */
fun isValidPhoneKey(key: String): Boolean =
    key.any { it != '-' } && key.all { it == '-' || it in 'a'..'z' || it in 'A'..'Z' || it in '0'..'9' }

/** True when the text is an IPv4 address, such as 192.168.1.20. */
fun isValidIpv4(address: String): Boolean {
    val parts = address.split('.')
    return parts.size == 4 && parts.all { part ->
        part.length in 1..3 && part.all { it in '0'..'9' } && part.toInt() <= 255
    }
}
