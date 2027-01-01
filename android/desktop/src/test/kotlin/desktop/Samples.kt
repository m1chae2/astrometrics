// Purpose: Whole answers of the desktop for the tests, which change only what they are about.
package org.astrometrics.remote.desktop

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.astrometrics.remote.desktop.wire.AppJob
import org.astrometrics.remote.desktop.wire.CapabilityDelegation
import org.astrometrics.remote.desktop.wire.CapturedFrames
import org.astrometrics.remote.desktop.wire.DarkRow
import org.astrometrics.remote.desktop.wire.DelegationPolicy
import org.astrometrics.remote.desktop.wire.ExposureRequest
import org.astrometrics.remote.desktop.wire.HandoffState
import org.astrometrics.remote.desktop.wire.JobQueryResult
import org.astrometrics.remote.desktop.wire.LibraryClaimStatus
import org.astrometrics.remote.desktop.wire.NightEvent
import org.astrometrics.remote.desktop.wire.Observation
import org.astrometrics.remote.desktop.wire.ObservationChip
import org.astrometrics.remote.desktop.wire.ObservationPlan
import org.astrometrics.remote.desktop.wire.ObservationSchedule
import org.astrometrics.remote.desktop.wire.ObservatorySourceState
import org.astrometrics.remote.desktop.wire.RemainingExposure
import org.astrometrics.remote.desktop.wire.RemainingTime
import org.astrometrics.remote.desktop.wire.SafetyStatus
import org.astrometrics.remote.desktop.wire.SessionActions as WireActions
import org.astrometrics.remote.desktop.wire.SessionState
import org.astrometrics.remote.desktop.wire.SimulatorSetup
import org.astrometrics.remote.desktop.wire.StackTransfer
import org.astrometrics.remote.desktop.wire.SystemAlert
import org.astrometrics.remote.desktop.wire.SystemState
import org.astrometrics.remote.desktop.wire.TargetPicture
import org.astrometrics.remote.desktop.wire.TargetTransfer
import org.astrometrics.remote.desktop.wire.TelescopeStatus
import org.astrometrics.remote.desktop.wire.ViewerImage

/** A sample as the desktop writes it. */
internal inline fun <reified T> json(sample: T): String = wireJson.encodeToString(sample)

/** [text] with these fields on top. An object is changed field by field, anything else is replaced. */
internal fun changed(text: String, changes: String): String =
    over(Json.parseToJsonElement(text), Json.parseToJsonElement(changes)).toString()

private fun over(base: JsonElement, changes: JsonElement): JsonElement {
    if (base !is JsonObject || changes !is JsonObject) return changes
    return JsonObject(base + changes.mapValues { (name, value) -> base[name]?.let { over(it, value) } ?: value })
}

/** A session that has done nothing yet, with these fields on top. */
internal fun sessionJson(changes: String): String = changed(
    json(
        SessionState(
            state = "idle", targetId = null, targetName = null, step = null, stepIsHeld = false, exposure = null,
            remainingS = null, nextTargetName = null, message = null, failed = false, stepLabel = null, since = "",
            refused = false,
            can = WireActions(start = false, pause = false, skip = false, stop = false, park = false, takeDarks = false),
            startNeedsDaylight = false, startNeedsSolarFilter = false, startNearSun = emptyList(), controlsLocked = false,
            nightExposureS = null, nightLeftS = null, nightSetupS = null, nightEndsAt = null, alignedTargets = emptyList(),
        ),
    ),
    changes,
)

internal fun chip(code: String, label: String, tone: String, atUtc: String? = null) = ObservationChip(code, label, tone, atUtc)

/** A row of a plan. */
internal fun row(frameType: String, seconds: Double, count: Long, filter: String = "L") =
    ExposureRequest(frameType, filter, seconds, count, delayS = 0.0, gain = null, offset = null, binning = null)

/** What is left of a row of a plan. */
internal fun left(seconds: Double, taken: Long, planned: Long, time: Double, filter: String = "L") =
    RemainingExposure(filter, seconds, taken, planned, time)

/** An observation with 10 pictures of 60 s and 5 darks, this share of them taken. Once complete, nothing is left. */
internal fun observation(id: String, target: String, status: String, fraction: Double? = null): Observation {
    val taken = ((fraction ?: 0.0) * 10).toLong()
    val time = (10 - taken) * 60.0
    val rows = listOf(left(60.0, taken, 10, time), left(60.0, 0, 5, 300.0, filter = ""))
    return Observation(
        id = id, targetId = target, configurationId = null, night = null, status = status,
        plan = ObservationPlan(
            exposures = listOf(row("Light", 60.0, 10), row("Dark", 60.0, 5, filter = "")),
            dither = null, minimumAltitudeDeg = null, timing = "SOONEST", timingAt = null, framing = null, exposureS = 900.0,
        ),
        captured = fraction?.let { CapturedFrames(3, 0, 180.0, it, "", "") },
        remaining = if (status == "complete") null else RemainingTime(time, rows),
        missingCalibration = emptyList(), performance = null, suggestion = null, notes = "", jobId = null, createdAt = "",
        revision = 0, lightFrames = 10, lightFramesTaken = taken, lightLeftS = time, chip = null, isPlanFixed = false,
        targetKinds = emptyList(), isVariable = false, hasEmissionStar = false, frameVerdicts = emptyMap(),
        expectedStartUtc = null, expectedEndUtc = null, problemKind = null, problemAtUtc = null, problemTarget = null,
        waitKind = null, waitUntilUtc = null, gapBeforeMin = null, moonDistanceDeg = null, moonIsClose = false,
    )
}

/** A night's schedule with these observations. */
internal fun schedule(vararg observations: Observation) = ObservationSchedule(
    id = "n", night = "2026-12-25", configurationId = "c", status = "planned", reason = "",
    observations = observations.toList(), calibration = emptyList(), calibrationTaken = null, checklist = emptyList(),
    weather = emptyList(),
    faults = emptyList(), jobId = null,
    createdAt = "", revision = 0, moon = null, lightFrames = 0, lightFramesTaken = 0, lightLeftS = 0.0,
    nightStartsUtc = null, sunsetUtc = null, darkStartsUtc = null, darkEndsUtc = null, sunriseUtc = null,
    nightDarks = emptyList(), nightEvents = emptyList(),
)

internal fun darkRow(seconds: Double?, count: Long, taken: Long, kind: String = "DARK", filter: String = "None") =
    DarkRow(kind, filter, seconds, gain = null, offset = null, binning = null, count = count, framesTaken = taken)

/** An event of the night, from one minute after 1970 to another. */
internal fun nightEvent(kind: String, state: String, start: Int, end: Int, id: String?) = NightEvent(
    kind = kind,
    state = state,
    startUtc = "1970-01-01T00:0$start:00Z",
    endUtc = "1970-01-01T00:0$end:00Z",
    durationS = (end - start) * 60.0,
    observationId = id,
    step = "Moving".takeIf { state == "running" },
    meridianFlipUtc = null,
)

/** A telescope that is connected and does nothing. */
private val idleTelescope = TelescopeStatus(
    ra = "00h 00m 00s", dec = "+00° 00′ 00″", altitude = "0.0", azimuth = "0.0",
    trackingStatus = "Idle", connectionStatus = "Connected",
)

/** A report of the desktop. */
internal fun systemState(processing: List<AppJob> = emptyList(), alerts: List<SystemAlert>? = null) = SystemState(
    telescope = idleTelescope,
    processing = processing,
    health = emptyMap(),
    library = LibraryClaimStatus(readOnly = false, holderProcessId = null, holderCommand = ""),
    alerts = alerts,
    session = null,
)

/** The names the desktop gives the kinds of job used here. */
private val JOB_LABELS = mapOf(
    "analysis" to "Analysis",
    "diagnostics" to "Check",
    "ingestion" to "Import",
    "reindex" to "Library reindex",
    "remote_sync" to "Download",
    "stacking" to "Stacking",
)

internal fun job(type: String, status: String, target: String? = "M 1", id: String = "7", message: String = "") = AppJob(
    id = id, jobType = type, targetId = target, status = status, progressDone = 0, progressTotal = 0, message = message,
    createdAt = null, updatedAt = null, completedAt = null, isActive = true, looksStale = false, idleMin = null,
    inputMetrics = null, outputMetrics = null, logFilePath = null, pipelineVersion = null, libraryVersion = null,
    parameters = emptyMap(), cameraProfile = null, catalogs = emptyMap(),
    kind = null, label = JOB_LABELS[type] ?: type, isListed = type != "diagnostics", errorDetail = null,
)

/** The answer of jobs:query for one job. */
internal fun jobQuery(job: AppJob) = JobQueryResult(
    detail = "summary", note = "", count = null, offset = null, truncated = null, jobs = null, job = job,
    logLines = null, logLinesTotal = null, logLinesShown = null, inputMetrics = null, outputMetrics = null,
    warnings = null, checkCount = null, checksNotRunCount = null, parameterDefaults = null,
)

/** Who may command what, with the parts that this app may command. */
internal fun safety(vararg parts: String) = SafetyStatus(
    ruleSet = null,
    assessment = null,
    enclosure = null,
    enclosureState = null,
    delegationPolicy = DelegationPolicy("p", parts.map { CapabilityDelegation(it, "AUTHORITATIVE", "", "") }, ""),
)

/** Which telescope the desktop runs with. */
internal fun sourceState(isReady: Boolean = true, launch: Map<String, JsonElement>? = null) = ObservatorySourceState(
    source = "live", chosen = "live", label = "", restartPending = false, starting = !isReady, step = "", ready = isReady,
    running = false, error = null, missingPrograms = emptyList(), notes = emptyList(), available = true,
    unavailableReason = "", libraryCopy = emptyMap(), failed = false, reason = "", commands = null,
    setup = SimulatorSetup(state = "unavailable", text = ""), launch = launch,
)

/** The workspace with this picked target. */
internal fun handoff(target: String?) = HandoffState("", target, null, emptyMap(), emptyMap(), "desktop", 1.0)

internal fun target(id: String) = TargetTransfer(
    id = id, commonName = "", ra = "", dec = "", positionUnverified = false, simbadObjectType = null,
    majorAxisArcmin = null, minorAxisArcmin = null, positionAngleDeg = null, kind = null,
    stacks = emptyList(), exposureS = 0.0, frames = emptyList(), objectType = "star",
)

internal fun stack(image: String) = StackTransfer(
    configurationKey = "a", configurationId = null, camera = "", telescope = "", focalLengthMm = null,
    framesStacked = null, createdAt = null, filter = "", stackedImage = image, jobId = "", asteroids = emptyList(),
)

/** A picture of the list, made 5 s after 1970 from the stack "/s.fits". */
internal fun targetPicture(path: String) = TargetPicture(
    path = path, kind = "", configurationKey = "a", camera = "", focalLengthMm = null, stackPath = "/s.fits",
    isDefaultConfiguration = false, modifiedTime = 5.0, madeTime = 5.0,
)

/** A drawn picture whose bytes are these, in Base64. */
internal fun viewerImage(data: String, headers: List<Map<String, String>> = emptyList(), id: String = "M 45") =
    ViewerImage(
        id, 0.0, 1.0, "data:image/png;base64,$data", headers, path = null, stretchParameters = null,
        tonightUntil = null,
    )
