/*
 * Purpose: Work out where a point of the sky stands above the ground, for
 * mounts that report RA and Dec but not Alt and Az.
 *
 * The result is for showing only. It ignores the bending of light by the air
 * and other small effects, so it can be off by a few tenths of a degree.
 */
package org.astrometrics.remote.mount

import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin

/**
 * A place in the sky as seen from the ground.
 *
 * @property altitudeDegrees Height above the horizon. Below zero means under it.
 * @property azimuthDegrees Compass direction, from north through east, 0 to 360.
 */
internal data class HorizontalPosition(val altitudeDegrees: Double, val azimuthDegrees: Double)

/**
 * Turns RA and Dec into Alt and Az for one place and one moment.
 *
 * @param rightAscensionHours RA for today's date (not J2000), in hours.
 * @param declinationDegrees Dec for today's date, in degrees.
 * @param latitudeDegrees Latitude of the telescope, north positive.
 * @param longitudeDegrees Longitude of the telescope, east positive.
 * @param utcMillis The moment, as milliseconds since the start of 1970 in UTC.
 */
internal fun horizontalPosition(
    rightAscensionHours: Double,
    declinationDegrees: Double,
    latitudeDegrees: Double,
    longitudeDegrees: Double,
    utcMillis: Long,
): HorizontalPosition {
    // Sidereal time says which RA is due south (or north) right now. It starts from
    // noon on 1 January 2000 and gains a little more than one full turn each day.
    val daysSince2000 = utcMillis / 86_400_000.0 - 10_957.5
    val greenwichSiderealDegrees = 280.46061837 + 360.98564736629 * daysSince2000
    // The hour angle is how far the point has moved west of that line.
    val hourAngle = Math.toRadians(greenwichSiderealDegrees + longitudeDegrees - rightAscensionHours * 15)
    val dec = Math.toRadians(declinationDegrees)
    val latitude = Math.toRadians(latitudeDegrees)

    val sineOfAltitude = sin(dec) * sin(latitude) + cos(dec) * cos(latitude) * cos(hourAngle)
    val east = -cos(dec) * sin(hourAngle)
    val north = sin(dec) * cos(latitude) - cos(dec) * sin(latitude) * cos(hourAngle)
    return HorizontalPosition(
        // Rounding can push the sine a hair past 1 straight overhead.
        altitudeDegrees = Math.toDegrees(asin(sineOfAltitude.coerceIn(-1.0, 1.0))),
        azimuthDegrees = Math.toDegrees(atan2(east, north)).mod(360.0),
    )
}
