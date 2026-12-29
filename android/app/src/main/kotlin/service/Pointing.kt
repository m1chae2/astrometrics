// Purpose: Cut angles and times into the parts that are shown: degrees or hours, minutes and seconds.
package org.astrometrics.remote.service

import kotlin.math.abs
import kotlin.math.roundToInt

private const val MINUTES_PER_DEGREE = 60
private const val SECONDS_PER_DEGREE = 3600

/**
 * An angle cut into whole degrees and minutes.
 *
 * @property isNegative True below zero. It is kept apart, so that "-0° 30′" keeps its sign.
 */
data class DegreesMinutes(val isNegative: Boolean, val degrees: Int, val minutes: Int)

/** Rounds to the nearest minute. */
fun degreesMinutes(angleDegrees: Double): DegreesMinutes {
    val totalMinutes = (abs(angleDegrees) * MINUTES_PER_DEGREE).roundToInt()
    return DegreesMinutes(
        isNegative = angleDegrees < 0 && totalMinutes > 0,
        degrees = totalMinutes / MINUTES_PER_DEGREE,
        minutes = totalMinutes % MINUTES_PER_DEGREE,
    )
}

/**
 * An angle or a time cut into whole degrees or hours, minutes and seconds.
 *
 * @property isNegative True below zero.
 */
data class Sexagesimal(val isNegative: Boolean, val whole: Int, val minutes: Int, val seconds: Int)

/** Rounds to the nearest second. Works for degrees and for hours. */
fun sexagesimal(value: Double): Sexagesimal {
    val totalSeconds = (abs(value) * SECONDS_PER_DEGREE).roundToInt()
    return Sexagesimal(
        isNegative = value < 0 && totalSeconds > 0,
        whole = totalSeconds / SECONDS_PER_DEGREE,
        minutes = totalSeconds / MINUTES_PER_DEGREE % MINUTES_PER_DEGREE,
        seconds = totalSeconds % MINUTES_PER_DEGREE,
    )
}
