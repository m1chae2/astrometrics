// Purpose: Read the numbers an INDI server sends.
package org.astrometrics.remote.mount

private const val SIXTY = 60.0

// Between the parts of a number written as degrees, minutes and seconds.
private val partSeparators = Regex("[:; ]+")

/**
 * Reads an INDI number, or returns null when it is not one.
 *
 * A server may write a plain number such as "-12.5", or degrees or hours with
 * minutes and seconds, such as "-12:30:00". A minus sign at the front counts for
 * the whole number.
 */
internal fun parseIndiNumber(text: String): Double? {
    val trimmed = text.trim()
    val parts = trimmed.removePrefix("-").split(partSeparators)
    if (parts.size > 3) return null
    var value = 0.0
    var divisor = 1.0
    for (part in parts) {
        val number = part.toDoubleOrNull()?.takeIf { it.isFinite() && it >= 0 } ?: return null
        value += number / divisor
        divisor *= SIXTY
    }
    return if (trimmed.startsWith("-")) -value else value
}
