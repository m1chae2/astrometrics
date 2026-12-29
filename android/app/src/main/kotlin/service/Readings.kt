// Purpose: The readings of the Tonight screen and of the Control screen's position panel.
// A value that is not known shows a dash.
package org.astrometrics.remote.service

import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.GuidingState
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountStatus

private const val SECONDS_PER_MINUTE = 60

/**
 * One reading.
 *
 * @property label The short capital label.
 * @property value What is shown.
 * @property spoken What a screen reader says, in full words.
 * @property tone The value's color, or null for the ordinary text color.
 */
data class Reading(
    val label: String,
    val value: String,
    val spoken: String,
    val tone: PartTone? = null,
)

/** True while a picture is taken or read out of the camera. */
fun isTakingPicture(cameraStatus: String?): Boolean =
    isExposing(cameraStatus) || cameraStatus.equals("Downloading", ignoreCase = true)

/** What the guider does when it has no number to show, such as "Calibrating", or null. */
fun guidingWord(telescope: DesktopTelescope?, words: Words): String? = when (telescope?.guidingState) {
    GuidingState.CALIBRATING -> words.text(R.string.guiding_calibrating)
    GuidingState.SETTLING -> words.text(R.string.guiding_settling)
    GuidingState.LOST -> words.text(R.string.guiding_state_lost)
    GuidingState.GUIDING, null -> null
}

/** The color of the guiding error: yellow when the desktop judges it too high, as in its own windows. */
fun guidingTone(telescope: DesktopTelescope?): PartTone? = PartTone.CAUTION.takeIf { telescope?.isGuidingHigh == true }

/** True while the desktop says the camera is exposing. */
fun isExposing(cameraStatus: String?): Boolean = cameraStatus?.contains("expos", ignoreCase = true) == true

/** A reading that is one value, or a dash when there is none. */
private fun reading(words: Words, label: Int, name: Int, value: String?, spoken: String? = value) = Reading(
    label = words.text(label),
    value = value ?: words.text(R.string.unknown_value),
    spoken = words.text(R.string.spoken_reading, words.text(name), spoken ?: words.text(R.string.spoken_unknown)),
)

/** An angle as degrees and minutes. An azimuth that rounds up to a full circle is shown as zero. */
private fun angle(words: Words, label: Int, name: Int, degrees: Double?, isAzimuth: Boolean): Reading {
    if (degrees == null) return reading(words, label, name, null)
    val parts = degreesMinutes(degrees)
    val whole = if (isAzimuth) parts.degrees % 360 else parts.degrees
    val sign = if (parts.isNegative) "-" else ""
    val shown = words.text(R.string.degrees_minutes, "$sign$whole", parts.minutes)
    val spokenDegrees = words.text(R.string.spoken_degrees, "$sign$whole")
    val spoken = if (parts.minutes == 0) {
        spokenDegrees
    } else {
        "$spokenDegrees ${words.text(R.string.spoken_minutes, parts.minutes)}"
    }
    return reading(words, label, name, shown, spoken)
}

/**
 * The camera: the time left of an exposure, which rests at 00:00 while the picture is read out,
 * or else what the camera is doing.
 */
private fun camera(telescope: DesktopTelescope?, words: Words, secondsLeft: Int?): Reading {
    val status = known(telescope?.cameraStatus)?.substringBefore(" (")?.let { readable(it) }
    if (secondsLeft == null || !isTakingPicture(telescope?.cameraStatus)) {
        return reading(words, R.string.label_camera, R.string.name_camera, status)
    }
    val timer = words.text(R.string.timer, secondsLeft / SECONDS_PER_MINUTE, secondsLeft % SECONDS_PER_MINUTE)
    return reading(words, R.string.label_exposing, R.string.name_camera, timer, status)
        .copy(tone = PartTone.ACTIVE)
}

/** How far the temperature has moved since the last focus. Yellow from the desktop's own limit on. */
fun sinceFocus(telescope: DesktopTelescope?, words: Words): Reading {
    val degrees = telescope?.degreesSinceFocus
    val limit = telescope?.refocusDegrees
    // A sign on both, because it is a change. "%+.1f" would write a tiny one as "-0.0".
    val shown = degrees?.let { String.format(Locale.US, "%+.1f", it).replace("-0.0", "+0.0") }
    return reading(
        words,
        R.string.label_since_focus,
        R.string.name_since_focus,
        shown?.let { words.text(R.string.temperature_change, it) },
        shown?.let { words.text(R.string.spoken_temperature_change, it) },
    ).copy(tone = PartTone.CAUTION.takeIf { limit != null && degrees != null && abs(degrees) >= limit })
}

/**
 * The large readings of the Tonight screen. The first four always have the same place, so that
 * nothing jumps about. The altitude says how close the telescope is to the horizon. The outside
 * temperature and the humidity are listed only when there is a sensor for them.
 *
 * @param telescope The last report, or null before one has arrived.
 * @param secondsLeft The time left of an exposure, or null when it is not known.
 */
fun desktopReadings(telescope: DesktopTelescope?, words: Words, secondsLeft: Int? = null): List<Reading> {
    // Written with a point, as on the desktop.
    val guiding = telescope?.guidingRmsArcsec?.let { String.format(Locale.US, "%.2f", it) }
    return listOfNotNull(
        camera(telescope, words, secondsLeft),
        reading(
            words,
            R.string.label_guiding,
            R.string.name_guiding,
            guidingWord(telescope, words) ?: guiding?.let { words.text(R.string.arcseconds, it) },
            guidingWord(telescope, words) ?: guiding?.let { words.text(R.string.spoken_arcseconds, it) },
        ).copy(tone = guidingTone(telescope)),
        angle(words, R.string.label_altitude, R.string.name_altitude, telescope?.altitudeDegrees, false),
        angle(words, R.string.label_azimuth, R.string.name_azimuth, telescope?.azimuthDegrees, true),
        telescope?.outsideTemperatureCelsius?.roundToInt()?.let {
            val spoken = words.text(R.string.spoken_temperature, it)
            reading(words, R.string.label_outside, R.string.name_outside, words.text(R.string.temperature, it), spoken)
        },
        telescope?.humidityPercent?.roundToInt()?.let {
            reading(words, R.string.label_humidity, R.string.name_humidity, words.text(R.string.percent, it))
        },
    )
}

/**
 * The Control screen's position panel while a desktop is connected: the same
 * values as on the Tonight screen, from the desktop's report.
 */
fun desktopPositionReadings(
    telescope: DesktopTelescope?,
    words: Words,
    targetName: String? = known(telescope?.targetName),
): List<Reading> = listOf(
    reading(words, R.string.label_target, R.string.name_target, targetName?.let(::shortTarget), targetName)
        .copy(tone = PartTone.TARGET.takeIf { targetName != null }),
    reading(words, R.string.label_right_ascension, R.string.name_right_ascension, known(telescope?.rightAscension)),
    reading(words, R.string.label_declination, R.string.name_declination, known(telescope?.declination)),
    angle(words, R.string.label_altitude, R.string.name_altitude, telescope?.altitudeDegrees, false),
    angle(words, R.string.label_azimuth, R.string.name_azimuth, telescope?.azimuthDegrees, true),
)

/** A right ascension, such as "16h 41m 14s". */
private fun rightAscension(words: Words, hours: Double?): Reading {
    val label = R.string.label_right_ascension
    val name = R.string.name_right_ascension
    if (hours == null) return reading(words, label, name, null)
    val parts = sexagesimal(hours)
    // Just under a full day rounds up to 24 hours, which is zero.
    val whole = parts.whole % 24
    return reading(
        words,
        label,
        name,
        words.text(R.string.hours_minutes_seconds, whole, parts.minutes, parts.seconds),
        words.text(R.string.spoken_hours, whole, parts.minutes, parts.seconds),
    )
}

/** A declination, such as "+36° 28′ 46″". */
private fun declination(words: Words, degrees: Double?): Reading {
    val label = R.string.label_declination
    val name = R.string.name_declination
    if (degrees == null) return reading(words, label, name, null)
    val parts = sexagesimal(degrees)
    val whole = (if (parts.isNegative) "-" else "+") + parts.whole
    return reading(
        words,
        label,
        name,
        words.text(R.string.degrees_minutes_seconds, whole, parts.minutes, parts.seconds),
        words.text(R.string.spoken_declination, whole, parts.minutes, parts.seconds),
    )
}

/**
 * Where the telescope that the arrows move points, from that telescope alone.
 * There is no standard way for it to name a target, so the target is a dash.
 */
fun mountReadings(status: MountStatus, words: Words): List<Reading> = listOf(
    reading(words, R.string.label_target, R.string.name_target, null),
    rightAscension(words, status.rightAscensionHours),
    declination(words, status.declinationDegrees),
    angle(words, R.string.label_altitude, R.string.name_altitude, status.altitudeDegrees, false),
    angle(words, R.string.label_azimuth, R.string.name_azimuth, status.azimuthDegrees, true),
)

/**
 * What the mount is doing, in one word, so that it always fits on one line.
 *
 * @param isSlewing True while the desktop says that the mount moves by itself. [status] only knows of the arrows.
 */
fun mountStateReading(status: MountStatus, words: Words, isSlewing: Boolean = false): Reading {
    val word = when {
        status.link != LinkState.CONNECTED -> null
        status.moving.isNotEmpty() -> R.string.status_moving
        isSlewing -> R.string.state_slewing
        status.isParked == true -> R.string.state_parked
        status.isTracking == true -> R.string.chip_tracking
        status.isTracking == false -> R.string.state_idle
        else -> null
    }
    return reading(words, R.string.label_state, R.string.name_state, word?.let { words.text(it) })
        .copy(tone = PartTone.GOOD.takeIf { word == R.string.chip_tracking || word == R.string.state_slewing })
}
