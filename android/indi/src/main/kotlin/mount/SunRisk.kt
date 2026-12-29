/*
 * Purpose: Say whether a move could bring a telescope across the Sun, so that
 * the user is asked about a solar filter first. Safety code: whatever is not
 * known counts as a risk.
 */
package org.astrometrics.remote.mount

import java.time.Instant
import java.time.ZoneId
import kotlin.math.acos
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin

/** Why a move needs a solar filter, or [NONE]. */
enum class SunRisk {
    /** The Sun is down, or the telescope points well away from it. */
    NONE,

    /** The telescope points near the Sun. */
    NEAR,

    /** The Sun is up, and it is not known whether the move comes near it. */
    UP,

    /** The same, but where the telescope stands is not known either, so the Sun may have set. */
    MAYBE_UP,
}

/** Where a telescope stands, in degrees, north and east positive. */
data class Site(val latitudeDegrees: Double, val longitudeDegrees: Double)

/** The desktop keeps 10 degrees. The rest is for how far a mount turns between two reports. */
private const val NEAR_SUN_DEGREES = 15.0

/** A little below the horizon, because the air lifts the Sun and the disc has a size. */
private const val SUN_UP_DEGREES = -1.0

/** For a guessed site: only full darkness is sure to be after sunset, as the guess can be hours off. */
private const val SURELY_DOWN_DEGREES = -18.0

/** The latitude of a guessed site. */
private const val GUESSED_LATITUDE = 45.0

/**
 * Says whether moving this mount now needs a solar filter.
 *
 * @param isParking True for a move to a place the phone does not know.
 * @param zone The phone's time zone, from which the place is guessed when the mount does not tell it.
 */
fun sunRisk(status: MountStatus, isParking: Boolean, utcMillis: Long, zone: ZoneId): SunRisk {
    val site = status.site
    val sun = sunPosition(utcMillis)
    val isUp = if (site != null) {
        altitude(sun, site, utcMillis) > SUN_UP_DEGREES
    } else {
        guessedSites(utcMillis, zone).any { altitude(sun, it, utcMillis) > SURELY_DOWN_DEGREES }
    }
    if (!isUp) return SunRisk.NONE
    val distance = distanceToSun(status, sun, utcMillis)
    return when {
        distance != null && distance < NEAR_SUN_DEGREES -> SunRisk.NEAR
        distance != null && !isParking -> SunRisk.NONE
        site != null -> SunRisk.UP
        else -> SunRisk.MAYBE_UP
    }
}

/** A place among the stars, for today's date. */
internal class StarPosition(val rightAscensionHours: Double, val declinationDegrees: Double)

/** Where the Sun stands, to about 0.01 degrees (the Astronomical Almanac's short formula). */
internal fun sunPosition(utcMillis: Long): StarPosition {
    val daysSince2000 = utcMillis / 86_400_000.0 - 10_957.5
    val meanLongitude = 280.460 + 0.9856474 * daysSince2000
    val anomaly = Math.toRadians(357.528 + 0.9856003 * daysSince2000)
    val longitude = Math.toRadians(meanLongitude + 1.915 * sin(anomaly) + 0.020 * sin(2 * anomaly))
    val tilt = Math.toRadians(23.439 - 0.0000004 * daysSince2000)
    return StarPosition(
        rightAscensionHours = (Math.toDegrees(atan2(cos(tilt) * sin(longitude), cos(longitude))) / 15).mod(24.0),
        declinationDegrees = Math.toDegrees(asin(sin(tilt) * sin(longitude))),
    )
}

/** How high the Sun stands there. */
private fun altitude(sun: StarPosition, site: Site, utcMillis: Long): Double = seenFrom(sun, site, utcMillis).altitudeDegrees

private fun seenFrom(sun: StarPosition, site: Site, utcMillis: Long) = horizontalPosition(
    sun.rightAscensionHours,
    sun.declinationDegrees,
    site.latitudeDegrees,
    site.longitudeDegrees,
    utcMillis,
)

/** How far from the Sun the mount says it points, by the nearer of its two positions, or null when it says nothing. */
private fun distanceToSun(status: MountStatus, sun: StarPosition, utcMillis: Long): Double? {
    val rightAscension = status.rightAscensionHours
    val declination = status.declinationDegrees
    val byStars = if (rightAscension != null && declination != null) {
        angleBetween(rightAscension * 15, declination, sun.rightAscensionHours * 15, sun.declinationDegrees)
    } else {
        null
    }
    val altitude = status.altitudeDegrees
    val azimuth = status.azimuthDegrees
    val byHorizon = status.site?.takeIf { altitude != null && azimuth != null }?.let { site ->
        val seen = seenFrom(sun, site, utcMillis)
        angleBetween(azimuth!!, altitude!!, seen.azimuthDegrees, seen.altitudeDegrees)
    }
    return listOfNotNull(byStars, byHorizon).minOrNull()
}

/** The angle between two directions, each given by its angle around and its height, in degrees. */
private fun angleBetween(around1: Double, height1: Double, around2: Double, height2: Double): Double {
    val first = Math.toRadians(height1)
    val second = Math.toRadians(height2)
    val cosine = sin(first) * sin(second) + cos(first) * cos(second) * cos(Math.toRadians(around1 - around2))
    return Math.toDegrees(acos(cosine.coerceIn(-1.0, 1.0)))
}

/** Where a phone with this time zone may be. Summer time tells north from south. Without it, both are taken. */
private fun guessedSites(utcMillis: Long, zone: ZoneId): List<Site> {
    val now = Instant.ofEpochMilli(utcMillis)
    val longitude = zone.rules.getStandardOffset(now).totalSeconds / 240.0
    val year = now.atZone(zone).year
    fun hasSummerTime(month: Int) =
        zone.rules.isDaylightSavings(now.atZone(zone).withYear(year).withDayOfMonth(1).withMonth(month).toInstant())
    val latitudes = when {
        hasSummerTime(month = 7) -> listOf(GUESSED_LATITUDE)
        hasSummerTime(month = 1) -> listOf(-GUESSED_LATITUDE)
        else -> listOf(GUESSED_LATITUDE, -GUESSED_LATITUDE)
    }
    return latitudes.map { Site(it, longitude) }
}
