/*
 * Purpose: What the phone knows about the desktop's telescope and jobs, and how
 * it is read from the desktop app's own status.
 *
 * The values are worked out as the desktop's screen works them out. A value the
 * desktop does not know, such as "-" or "Unknown", becomes null.
 */
package org.astrometrics.remote.desktop

import kotlin.math.roundToInt
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.astrometrics.remote.desktop.wire.JobSummary
import org.astrometrics.remote.desktop.wire.SystemAlert
import org.astrometrics.remote.desktop.wire.TelescopeStatus

/**
 * How the desktop's answers and events are read into the types of the wire package. A field that is
 * missing is an error, never a blank. A field that this app does not know is left alone.
 */
internal val wireJson = Json {
    ignoreUnknownKeys = true
    coerceInputValues = false
}

/**
 * What the desktop last said.
 *
 * @property telescope What the desktop knows about the telescope.
 * @property jobs The work the desktop is doing, such as stacking.
 * @property alerts What is wrong now. The desktop decides that, for its own windows and for the phone.
 *   Null while it is not known: just after the desktop started, or from one that never tells.
 * @property session The observing session, or null while the desktop does not tell.
 */
data class MonitorMessage(
    val telescope: DesktopTelescope,
    val jobs: List<DesktopJob>,
    val alerts: List<DesktopAlert>? = null,
    val session: DesktopSession? = null,
)

/**
 * Something that is wrong now. It is in the desktop's list for as long as it lasts.
 *
 * @property id Its own for each time it happens.
 * @property kind What it is about, such as "guiding_lost".
 * @property message What to tell the user.
 */
data class DesktopAlert(val id: String, val kind: String, val message: String)

/**
 * The telescope as the desktop sees it. Anything the desktop does not know is null.
 *
 * @property isConnected Whether the desktop is connected to a telescope.
 * @property tracking A word such as "Tracking", "Idle" or "Parked".
 * @property rightAscension Where it points among the stars, east to west, as text.
 * @property declination Where it points among the stars, north to south, as text.
 * @property degreesSinceFocus How much warmer or colder, in Celsius, it is than when the telescope was last
 *   focused, or null when that is not known.
 * @property refocusDegrees The change at which the telescope focuses again, in Celsius, or null when it is not known.
 * @property guidingRmsArcsec The usual guiding error, in arcseconds (1/3600 of a degree).
 * @property guidingState What the guider does, or null when it does nothing or the desktop does not tell.
 * @property isGuidingHigh True when the desktop judges that error too high for the camera in use.
 * @property stop Set when the telescope stopped without being asked to, or else null.
 * @property alignmentActive Whether the desktop is aligning the telescope.
 * @property parked Whether the mount is parked.
 */
data class DesktopTelescope(
    val isConnected: Boolean,
    val tracking: String? = null,
    val targetName: String? = null,
    val altitudeDegrees: Double? = null,
    val azimuthDegrees: Double? = null,
    val filterName: String? = null,
    val cameraStatus: String? = null,
    val degreesSinceFocus: Double? = null,
    val refocusDegrees: Double? = null,
    val rightAscension: String? = null,
    val declination: String? = null,
    val guidingRmsArcsec: Double? = null,
    val guidingState: GuidingState? = null,
    val isGuidingHigh: Boolean = false,
    val outsideTemperatureCelsius: Double? = null,
    val humidityPercent: Double? = null,
    val stop: DesktopStop? = null,
    val alignmentActive: Boolean? = null,
    val parked: Boolean? = null,
)

/** What the guider does. The names are the desktop's own words. */
enum class GuidingState { CALIBRATING, SETTLING, GUIDING, LOST }

/**
 * A stop nobody asked for.
 *
 * @property kind "tracking_ended" or "telescope_lost". Other words are ignored.
 * @property atUnixMs When it happened, in milliseconds since 1970, or null.
 */
data class DesktopStop(
    val kind: String? = null,
    val atUnixMs: Long? = null,
)

/**
 * One piece of work on the desktop.
 *
 * @property type The kind of work, such as "stacking".
 * @property status A word such as "running" or "queued".
 * @property progressTotal The number of steps, or 0 when not known.
 */
data class DesktopJob(
    val id: String,
    val type: String,
    val targetName: String? = null,
    val status: String,
    val progressCurrent: Int = 0,
    val progressTotal: Int = 0,
    val message: String? = null,
) {
    /** True while the desktop is working on it. */
    val isRunning: Boolean get() = status.equals("running", ignoreCase = true)

    /** How far along the job is, from 0 to 100, or null when the number of steps is not known. */
    val progressPercent: Int?
        get() = if (progressTotal > 0) {
            (progressCurrent * 100.0 / progressTotal).roundToInt().coerceIn(0, 100)
        } else {
            null
        }
}

/** The object under [name], or null. Only for what has no type of its own, such as an error. */
internal fun JsonObject.child(name: String): JsonObject? = this[name] as? JsonObject

/** The text or number under [name] as text, or null. */
internal fun JsonObject.text(name: String): String? = (this[name] as? JsonPrimitive)?.contentOrNull

/** A name, or null for one of the desktop's placeholders. */
private fun named(text: String?): String? = text?.trim()?.takeUnless { it in setOf("", "-", "None", "Unknown") }

private val ANGLE = Regex("""^([+-]?)(\d+)° (\d+)′ (\d+(?:\.\d+)?)″$""")
private val RIGHT_ASCENSION = Regex("""^(\d+)h (\d+)m (\d+(?:\.\d+)?)s$""")

/** An altitude or azimuth such as "45° 12′ 30.0″" in degrees, or null. */
private fun degrees(text: String?): Double? {
    val (sign, whole, minutes, seconds) = text?.let(ANGLE::matchEntire)?.destructured ?: return null
    val size = whole.toInt() + minutes.toInt() / 60.0 + seconds.toDouble() / 3600
    return if (sign == "-") -size else size
}

/** Whole hours or degrees, minutes and seconds, rounded to the second. */
private fun wholeSeconds(first: String, minutes: String, seconds: String): Triple<Int, String, String> {
    val total = first.toInt() * 3600 + minutes.toInt() * 60 + seconds.toDouble().roundToInt()
    return Triple(total / 3600, "%02d".format(total / 60 % 60), "%02d".format(total % 60))
}

/** A right ascension with whole seconds, or null. */
private fun rightAscensionText(text: String?): String? {
    val (hours, minutes, seconds) = text?.let(RIGHT_ASCENSION::matchEntire)?.destructured ?: return null
    val (h, m, s) = wholeSeconds(hours, minutes, seconds)
    return "${h % 24}h ${m}m ${s}s"
}

/** A declination with whole seconds, or null. */
private fun declinationText(text: String?): String? {
    val (sign, whole, minutes, seconds) = text?.let(ANGLE::matchEntire)?.destructured ?: return null
    val (d, m, s) = wholeSeconds(whole, minutes, seconds)
    return "$sign$d° $m′ $s″"
}

/** A reading written with its unit, such as "4.5°C". Without the unit it is no reading. */
private fun weather(text: String?, unit: String): Double? =
    text?.takeIf { it.endsWith(unit) }?.removeSuffix(unit)?.toDoubleOrNull()

/** Reads the telescope part of the desktop's status. */
internal fun readTelescope(status: TelescopeStatus): DesktopTelescope {
    val stop = status.unaskedStop?.let { DesktopStop(it.kind, it.atUnixMs) }
    // An unreachable telescope is reported with stand-in zeros, which are no readings.
    if (status.connectionStatus != "Connected") return DesktopTelescope(isConnected = false, stop = stop)
    val guidingState = wordOf<GuidingState>(status.guidingState)
    return DesktopTelescope(
        isConnected = true,
        tracking = named(status.trackingStatus),
        targetName = named(status.targetName),
        altitudeDegrees = degrees(status.altitude),
        azimuthDegrees = degrees(status.azimuth),
        filterName = named(status.filter),
        cameraStatus = named(status.cameraStatus),
        rightAscension = rightAscensionText(status.ra),
        declination = declinationText(status.dec),
        // The number says nothing while the guider is still getting ready, or has lost its star.
        guidingRmsArcsec = status.guidingRmsTotal.takeIf { guidingState == GuidingState.GUIDING },
        guidingState = guidingState,
        isGuidingHigh = status.guidingLevel == "high",
        outsideTemperatureCelsius = weather(status.temperature, "°C"),
        humidityPercent = weather(status.humidity, "%"),
        degreesSinceFocus = status.temperatureChangeSinceFocusC,
        refocusDegrees = status.refocusLimitC,
        stop = stop,
        alignmentActive = status.alignmentActive ?: false,
        parked = status.parked,
    )
}

/** The name of the job that is the run of tonight's plan. */
const val NIGHT_JOB_TYPE = "Observation"

/** The names of the jobs that the Processing screen starts. */
const val ANALYSIS_JOB_TYPE = "Analysis"
const val STACKING_JOB_TYPE = "Stacking"

private val JOB_TYPE_NAMES = mapOf(
    "analysis" to ANALYSIS_JOB_TYPE,
    "capture" to "Capture",
    "diagnostics" to "Check",
    "equipment" to "Equipment update",
    "observation_run" to NIGHT_JOB_TYPE,
    "frames" to "Frame changes",
    "preview" to "Preview picture",
    "quality" to "Frame measurement",
    "reindex" to "Library reindex",
    "stacking" to STACKING_JOB_TYPE,
    "star" to "Star update",
    "target" to "Target update",
)

/** Job "targets" that are not a target. */
private val PLACEHOLDER_TARGETS = setOf("global", "equipment", "calibration", "frames")

/**
 * A job as the phone tells of it, or null for a kind without a name here: the phone need not tell of
 * it, as of the pictures being fetched from the telescope's computer.
 */
internal fun JobSummary.toDesktopJob(): DesktopJob? = DesktopJob(
    id = id,
    type = JOB_TYPE_NAMES[jobType] ?: return null,
    targetName = named(targetId)?.takeUnless { it in PLACEHOLDER_TARGETS },
    status = status,
    progressCurrent = progressDone.toInt(),
    progressTotal = progressTotal.toInt(),
    message = message.ifBlank { null },
)

/** The alerts of a system_state_update. One without words has nothing to tell. */
internal fun readAlerts(alerts: List<SystemAlert>): List<DesktopAlert> =
    alerts.filter { it.message.isNotBlank() }.map { DesktopAlert(it.id, it.kind, it.message) }
