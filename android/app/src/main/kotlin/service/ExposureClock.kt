// Purpose: Work out when the running exposure ends, so that Android can count down to it.
package org.astrometrics.remote.service

import kotlin.math.roundToLong

/** The desktop's words for a running exposure, with the seconds left. */
private val EXPOSING = Regex("""expos.*?([\d.]+)""", RegexOption.IGNORE_CASE)

private const val MILLIS_PER_SECOND = 1_000L

/** A report this much earlier than the running countdown is believed. The desktop uses the same. */
private const val EARLIER_MILLIS = 1_000L

/** A report this much later than the running countdown is a new frame. The desktop uses the same. */
private const val LATER_MILLIS = 3_000L

/**
 * Remembers when the running exposure ends. The desktop rounds the seconds left up, so each report
 * would move the end a little. The first end is kept unless a report clearly disagrees.
 */
class ExposureClock {
    private var endsAtMillis: Long? = null

    /**
     * Takes the newest report.
     *
     * @param cameraStatus Such as "Exposing (57s)".
     * @param heardAtMillis When the report arrived, as clock time.
     * @return When the exposure ends, as clock time, or null when none is running or it is over.
     */
    fun endsAt(cameraStatus: String?, heardAtMillis: Long?): Long? {
        val seconds = cameraStatus?.let(EXPOSING::find)?.groupValues?.get(1)?.toDoubleOrNull()
        val reported = if (seconds == null || heardAtMillis == null) {
            null
        } else {
            heardAtMillis + (seconds * MILLIS_PER_SECOND).roundToLong()
        }
        val running = endsAtMillis
        val isSame = reported != null && running != null &&
            reported - running in -EARLIER_MILLIS..LATER_MILLIS
        if (!isSame) endsAtMillis = reported
        // Android would count on below zero, so the countdown goes away in its last second.
        return endsAtMillis?.takeIf { heardAtMillis != null && it - heardAtMillis > MILLIS_PER_SECOND }
    }
}

/** The whole seconds left until [endsAtMillis], rounded up as on the desktop and never below zero. */
fun secondsLeft(endsAtMillis: Long?, nowMillis: Long): Int {
    val left = (endsAtMillis ?: nowMillis) - nowMillis
    return ((left + MILLIS_PER_SECOND - 1) / MILLIS_PER_SECOND).coerceAtLeast(0).toInt()
}
