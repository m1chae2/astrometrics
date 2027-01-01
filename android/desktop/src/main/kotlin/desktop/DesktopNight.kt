// Purpose: Tonight's plan and the last picture, as the desktop tells them, and what may be asked of the night.
package org.astrometrics.remote.desktop

import java.time.LocalDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeParseException
import kotlin.math.roundToInt
import kotlin.math.roundToLong
import kotlinx.coroutines.flow.StateFlow
import org.astrometrics.remote.desktop.wire.ExposureRequest
import org.astrometrics.remote.desktop.wire.NightEvent
import org.astrometrics.remote.desktop.wire.Observation
import org.astrometrics.remote.desktop.wire.ObservationSchedule
import org.astrometrics.remote.desktop.wire.RemainingExposure
import org.astrometrics.remote.desktop.wire.ViewerImage

/** How the night is going. */
enum class RunState {
    /** Planned on the desktop, with nothing taken yet. */
    READY,
    RUNNING,

    /** Running, and going to pause after the picture being taken. */
    PAUSING,
    PAUSED,

    /** Told to stop, and not at rest yet. */
    STOPPING,

    /** Not running, with pictures still to take. */
    STOPPED,
    FINISHED,

    /** The desktop cannot reach the telescope. */
    OFFLINE,
    ;

    /** True while the desktop is taking pictures or moving to the next target. */
    val isActive: Boolean get() = this == RUNNING || this == PAUSING || this == STOPPING
}

/** The desktop's code for a target that the user ended. */
private const val SKIPPED_CODE = "skipped"

/** The desktop's codes for what stays wrong until the plan, the filters or the limits change. */
private val LASTING_CODES = setOf("no_filter", "too_low", "no_position")

/** The code of the desktop for a target that was not finished, without saying why. */
private const val INCOMPLETE_CODE = "incomplete"

/** The codes about a place in the night. They are wrong as soon as the order changes. */
private val PLACE_CODES = setOf("before_dark", "after_dawn", "interrupts", "interrupted", "not_up", "sets", "late")

/** What the buttons of the night ask of the desktop. */
enum class NightRequest { START, PAUSE, NEXT_TARGET, STOP }

/** The share that is done, from 0 to 100, or null when there is nothing to do. */
fun percentOf(done: Int, all: Int): Int? = if (all > 0) (done * 100.0 / all).roundToInt().coerceIn(0, 100) else null

/**
 * One row of an observation's plan: a number of equal exposures.
 *
 * @property filterName The filter, or null for none.
 * @property secondsLeft How long the row still takes by the clock. 0 when it is done.
 * @property kind "dark", "flat" or "bias" for a row of calibration frames, or null for one of pictures.
 */
data class ExposureRow(
    val filterName: String?,
    val exposureSeconds: Double,
    val taken: Int,
    val planned: Int,
    val secondsLeft: Int,
    val kind: String? = null,
)

/**
 * The one thing to say about an observation. The desktop picks it, with its words and its color.
 *
 * @property code What it says, for a program, such as "skipped".
 * @property label The words to show.
 * @property tone "error", "warning", "info", "ok" or "neutral".
 * @property atMillis A time to write after the words, as clock time, or null.
 */
data class TargetChip(val code: String, val label: String, val tone: String, val atMillis: Long? = null)

/** How far something of the night is. The names are the desktop's own words. */
enum class EventState { NEXT, RUNNING, DONE }

/**
 * What comes before the pictures of a target: moving there, aligning and calibrating.
 *
 * @property seconds How long it takes, or null.
 * @property startMillis When it is expected to start, as clock time, or null.
 * @property endMillis When the pictures are expected to begin, as clock time, or null.
 * @property step What it does while it runs, in the desktop's words, or null.
 */
data class TargetSetup(
    val state: EventState,
    val seconds: Int?,
    val startMillis: Long?,
    val endMillis: Long?,
    val step: String? = null,
)

/**
 * The full darkness that is left after the last target.
 *
 * @property startMillis When it begins, as clock time, or null.
 * @property endMillis When full darkness ends, as clock time, or null.
 */
data class DarknessLeft(val seconds: Int, val startMillis: Long?, val endMillis: Long?)

/** The Sun's times of the night, as clock time. Each is null when the night has no such time. */
data class NightHours(
    val sunsetMillis: Long?,
    val darkStartsMillis: Long?,
    val darkEndsMillis: Long?,
    val sunriseMillis: Long?,
)

/**
 * One observation of the night.
 *
 * @property taken How many of the planned pictures are taken.
 * @property planned How many there will be.
 * @property secondsLeft How long the rest takes by the clock, without the move to the target, or null.
 * @property rows The rows of the plan for pictures of the sky, or none once nothing is left.
 * @property isLeftOut True when the session has gone on without it, although pictures are missing.
 * @property exposureSeconds How long all its exposures last together, without the pauses between them, or null.
 * @property setup What comes before its pictures, or null when there is nothing.
 * @property expectedStartMillis When it is expected to start, as clock time, or null. With a [setup] these are the pictures.
 * @property expectedEndMillis When it is expected to end, as clock time, or null.
 * @property flipMillis When the mount changes sides while its pictures are taken, as clock time, or null when it does not.
 * @property chip What the desktop says about it, or null when it only waits for its turn.
 * @property gapMinutes How long the telescope stands still before it, after the one before or after full
 *   darkness, or null when that is not worth telling.
 * @property isInGap True while it stands still before this one.
 */
data class PlannedObservation(
    val id: String,
    val targetName: String,
    val taken: Int,
    val planned: Int,
    val secondsLeft: Int? = null,
    val rows: List<ExposureRow> = emptyList(),
    val exposureSeconds: Int? = null,
    val isLeftOut: Boolean = false,
    val setup: TargetSetup? = null,
    val expectedStartMillis: Long? = null,
    val expectedEndMillis: Long? = null,
    val flipMillis: Long? = null,
    val gapMinutes: Int? = null,
    val isInGap: Boolean = false,
    val chip: TargetChip? = null,
) {
    /** True when no picture is missing. */
    val isDone: Boolean get() = taken >= planned

    /** True when the user ended it with "Next target", which is for good. */
    val isSkipped: Boolean get() = isLeftOut && chip?.code == SKIPPED_CODE

    /** True when a new start may do better. Without a filter or a position, or too low, it would end the same way. */
    val isWorthRetrying: Boolean get() = isLeftOut && !isSkipped && chip?.code !in LASTING_CODES

    /** True when its chip says why the night left it out. */
    val isExplained: Boolean get() = isLeftOut && chip != null && chip.code != INCOMPLETE_CODE

    /** True while its pictures are still to come. */
    val isAwaited: Boolean get() = !isDone && !isLeftOut

    /** How many of its pictures are taken, from 0 to 100, or null when none are planned. */
    val progressPercent: Int? get() = percentOf(taken, planned)
}

/**
 * The night, in the order the observations are taken.
 *
 * @property currentId The observation being taken, or the one to go on with.
 * @property can The buttons to offer.
 * @property session What the desktop says about the session, or null while it is not known.
 * @property asked The button this phone has pressed and the desktop has not answered yet, or null.
 * @property hours When it is dark, or null when the desktop does not know the site.
 * @property darknessLeft The full darkness after the last target, or null when there is none worth telling.
 * @property darks The dark frames for all targets, taken after them, or null for none. [currentId] can name them, too.
 * @property startsMillis When the night begins, which is noon at the telescope, or null when it is not known.
 * @property isOld True when the desktop owes a newer plan. What [session] and [can] say is still current.
 * @property canReorder Whether the desktop takes another order now. A session has been given its order at the start.
 */
data class NightPlan(
    val run: RunState,
    val observations: List<PlannedObservation>,
    val currentId: String?,
    val can: SessionActions = SessionActions(),
    val session: DesktopSession? = null,
    val asked: NightRequest? = null,
    val hours: NightHours? = null,
    val darknessLeft: DarknessLeft? = null,
    val darks: PlannedObservation? = null,
    val startsMillis: Long? = null,
    val isOld: Boolean = false,
    val canReorder: Boolean = false,
) {
    val current: PlannedObservation? get() = (observations + listOfNotNull(darks)).firstOrNull { it.id == currentId }

    /** True when the darks are next or being taken. The telescope must be covered for them. */
    val isAtDarks: Boolean get() = darks != null && currentId == darks.id

    /** The one after the current one that still misses pictures, or null. */
    val next: PlannedObservation?
        get() = observations.drop(observations.indexOfFirst { it.id == currentId } + 1).firstOrNull { it.isAwaited }
}

/**
 * The newest picture of the camera, stretched by the desktop so that the stars show.
 *
 * @property takenAtMillis When its exposure ended, as clock time, or null when the file does not say.
 * @property picture The bytes of a PNG or a JPEG.
 */
class LastImage(
    val targetName: String?,
    val filterName: String?,
    val exposureSeconds: Int?,
    val takenAtMillis: Long?,
    val picture: ByteArray,
)

/** Tonight on the desktop. Nothing here waits: what came of a command shows in [plan], or as a failure of the mount. */
interface DesktopNight {
    /** Null when nothing is planned for tonight. */
    val plan: StateFlow<NightPlan?>

    /** The last picture. It is large, so it is only fetched while somebody collects this. */
    val lastImage: StateFlow<LastImage?>

    /**
     * Starts the night, or goes on with what is missing. The telescope moves.
     *
     * @param confirmed What the user has confirmed. Only what they were asked, never what the desktop wants by now.
     */
    fun start(confirmed: StartChecks = StartChecks())

    /** Pauses after the picture being taken. */
    fun pause()

    /**
     * Ends the current observation for good. The telescope moves to the next one.
     *
     * @param targetId The target to end. The desktop refuses when it is no longer the current one, so
     *   that a slow phone never ends the wrong target.
     */
    fun nextTarget(targetId: String?)

    /** Stops taking pictures now, and parks the telescope if [park] is true. */
    fun stop(park: Boolean)

    /** Stops, parks and holds the night's missing darks, which Resume then takes. */
    fun takeDarks()

    /** Takes the observations in this order. One that is not named keeps its place behind them. */
    fun reorder(ids: List<String>)
}

/** One observation of the desktop's answer, with what the desktop says about it. */
private class ReadObservation(
    val observation: PlannedObservation,
    val isBegun: Boolean,
    val isIncomplete: Boolean,
) {
    /** True when the desktop says why the night left it behind. */
    val hasReason: Boolean get() = isIncomplete && observation.chip.let { it != null && it.code != INCOMPLETE_CODE }

    fun with(changed: PlannedObservation) = ReadObservation(changed, isBegun, isIncomplete)
}

/** A filter's name, or null for none. */
internal fun filterName(text: String?): String? =
    text?.takeUnless { it.isBlank() || it.equals("None", ignoreCase = true) }

/** One row of the desktop's "remaining", which has one entry for each row of the plan, in the same order. */
private fun readRow(row: RemainingExposure) = ExposureRow(
    filterName = filterName(row.filter),
    exposureSeconds = row.exposureS,
    taken = row.framesTaken.toInt(),
    planned = row.framesPlanned.toInt(),
    secondsLeft = row.timeS.roundToInt(),
)

/** Whether a row of the plan takes this kind of frame, such as "light" or "dark". */
private fun ExposureRequest.isOf(type: String): Boolean = frameType.equals(type, ignoreCase = true)

/** Reads one observation. The desktop counts, and the phone only shows. */
private fun readObservation(entry: Observation): ReadObservation {
    val planRows = entry.plan.exposures
    val taken = entry.lightFramesTaken.toInt()
    // One that was ended early is done with the pictures it has, and must not claim the others.
    val isDone = entry.status == "complete" || entry.remaining == null
    val calibrationSeconds = planRows.filterNot { it.isOf("light") }.sumOf { it.count * (it.exposureS ?: 0.0) }
    val observation = PlannedObservation(
        entry.id,
        entry.targetId,
        taken = taken,
        planned = if (isDone) taken else entry.lightFrames.toInt(),
        secondsLeft = if (isDone) 0 else entry.lightLeftS.roundToInt(),
        // Only pictures of the sky are listed. Calibration frames are taken once, after all targets.
        rows = entry.remaining?.exposures.orEmpty()
            .filterIndexed { index, _ -> planRows.getOrNull(index)?.isOf("light") == true }
            .map(::readRow),
        exposureSeconds = (entry.plan.exposureS - calibrationSeconds).roundToInt(),
        expectedStartMillis = instant(entry.expectedStartUtc),
        expectedEndMillis = instant(entry.expectedEndUtc),
        chip = entry.chip?.let { TargetChip(it.code, it.label, it.tone, instant(it.atUtc)) },
    )
    return ReadObservation(
        observation,
        isBegun = entry.captured != null || taken > 0 || entry.status == "incomplete" || entry.status == "complete",
        isIncomplete = entry.status == "incomplete",
    )
}

/** How a night stands that does not run and is not done. */
private fun restingState(entries: List<ReadObservation>): RunState =
    if (entries.any { it.isBegun }) RunState.STOPPED else RunState.READY

/** The id given to the target of a session that is not in the plan. */
private const val SESSION_ID = "session"

/**
 * Reads the answer of the plan call together with the session, or null when nothing is planned
 * and no session runs. The session decides how the night stands. The plan only lists it.
 */
internal fun readNight(result: ObservationSchedule?, session: DesktopSession): NightPlan? {
    val events = result?.nightEvents.orEmpty()
    val entries = withEvents(result?.observations.orEmpty().map(::readObservation), events)
    val missing = entries.filter { !it.observation.isDone }
    // A target can be in the plan more than once. The events say which one it is, and one left out is not it.
    val ofTarget = missing.filter { it.observation.targetName == session.targetId }
    val runningId = runningId(events)
    val planned = ofTarget.firstOrNull { it.observation.id == runningId }
        ?: ofTarget.firstOrNull { !it.isIncomplete } ?: ofTarget.firstOrNull()
    val darks = readDarks(result)?.let { withRunning(it, session) }
    // While the darks are prepared, the session may still name the last target, which is done.
    val isPlannedHere = entries.any { it.observation.targetName == session.targetId }
    val currentDarks = darks?.takeIf {
        session.areControlsLocked && planned == null && (session.target == DARKS_NAME || isPlannedHere && !it.isDone)
    }
    // A session that was not planned here has its target listed first.
    val unplanned = session.target?.takeIf { planned == null && currentDarks == null && !isPlannedHere && session.areControlsLocked }?.let { target ->
        val row = session.exposure
        PlannedObservation(SESSION_ID, target, row?.taken ?: 0, row?.planned ?: 0, row?.secondsLeft?.takeIf { it > 0 })
    }
    if (entries.isEmpty() && unplanned == null && !session.areControlsLocked) return null
    val run = when (session.phase) {
        SessionPhase.RUNNING -> RunState.RUNNING
        SessionPhase.PAUSING -> RunState.PAUSING
        SessionPhase.PAUSED -> RunState.PAUSED
        SessionPhase.STOPPING -> RunState.STOPPING
        SessionPhase.DONE -> RunState.FINISHED
        SessionPhase.OFFLINE -> RunState.OFFLINE
        // Darks that are still to be taken are work, too.
        SessionPhase.IDLE -> if (missing.isEmpty() && darks?.isDone != false) RunState.FINISHED else restingState(entries)
    }
    val isOver = session.phase == SessionPhase.DONE
    // Without a target from the session it is the first that is still to come. While a session runs that is
    // never one it has left out, and once it parks or is over there is none.
    val upcoming = missing.firstOrNull { !it.hasReason && (!session.areControlsLocked || !it.isIncomplete) }
        ?.takeUnless { isOver || session.step == SessionStep.PARKING }
    val current = currentDarks ?: unplanned ?: planned?.observation ?: upcoming?.observation
    // While a session runs and after its end, a target that the desktop calls incomplete is not taken any
    // more. After a stop by the user it can also be one that the next start goes on with. The desktop's chip
    // tells the two apart.
    val listed = entries.map {
        val isLeftOut = it.isIncomplete && (session.areControlsLocked || isOver || it.hasReason) &&
            !it.observation.isDone && it.observation.id != current?.id
        it.observation.copy(isLeftOut = isLeftOut)
    }
    return NightPlan(
        run,
        listOfNotNull(unplanned) + listed,
        current?.id,
        can = session.can,
        session = session,
        hours = readHours(result),
        darknessLeft = readDarknessLeft(events),
        startsMillis = instant(result?.nightStartsUtc),
        darks = darks,
        canReorder = canReorder(session, entries),
    )
}

/**
 * What the desktop's list of tonight's events says about one observation. Another one with a set start can
 * interrupt it. It then has two parts, each with its own setup.
 *
 * @property gap The first that is not over, like [setup].
 * @property targets The times of its pictures, in order.
 */
private class EventsOfOne {
    var gap: NightEvent? = null
    var setup: NightEvent? = null
    val targets = mutableListOf<NightEvent>()
}

/** Tonight's events by observation. A gap belongs to what comes after it. */
private fun readEvents(events: List<NightEvent>): Map<String, EventsOfOne> {
    val found = mutableMapOf<String, EventsOfOne>()
    var gap: NightEvent? = null
    for (event in events) {
        if (event.kind == "gap") {
            gap = event
            continue
        }
        val id = event.observationId ?: continue
        val ofOne = found.getOrPut(id) { EventsOfOne() }
        // Only what stands before its next pictures. The setup of a later part must not take its place.
        val isBeforeNext = ofOne.targets.all { stateOf(it) == EventState.DONE }
        if (isBeforeNext && ofOne.gap == null) ofOne.gap = gap?.takeIf { stateOf(it) != EventState.DONE }
        gap = null
        when (event.kind) {
            "setup" -> if (isBeforeNext && ofOne.setup == null) ofOne.setup = event.takeIf { stateOf(it) != EventState.DONE }
            "target" -> ofOne.targets += event
        }
    }
    return found
}

/** The observation that the desktop is at by its list of events, or null. */
private fun runningId(events: List<NightEvent>): String? =
    events.firstOrNull { it.observationId != null && stateOf(it) == EventState.RUNNING }?.observationId

/** The state of an event. A word that this app does not know is taken for something still to come. */
private fun stateOf(event: NightEvent): EventState = wordOf<EventState>(event.state) ?: EventState.NEXT

/** The observations with what comes before them. What is over is left out, as on the desktop. */
private fun withEvents(entries: List<ReadObservation>, events: List<NightEvent>): List<ReadObservation> {
    val byId = readEvents(events)
    return entries.map { entry ->
        val ofOne = byId[entry.observation.id] ?: return@map entry
        val gap = ofOne.gap
        entry.with(
            entry.observation.copy(
                setup = ofOne.setup?.let {
                    TargetSetup(
                        stateOf(it),
                        it.durationS.roundToInt(),
                        instant(it.startUtc),
                        instant(it.endUtc),
                        it.step?.ifBlank { null },
                    )
                },
                gapMinutes = gap?.let { (it.durationS / SECONDS_PER_MINUTE).roundToInt() }?.takeIf { it > 0 },
                isInGap = gap?.let(::stateOf) == EventState.RUNNING,
                expectedStartMillis = instant(ofOne.targets.firstOrNull()?.startUtc) ?: entry.observation.expectedStartMillis,
                expectedEndMillis = instant(ofOne.targets.lastOrNull()?.endUtc) ?: entry.observation.expectedEndMillis,
                flipMillis = ofOne.targets.firstNotNullOfOrNull { instant(it.meridianFlipUtc) },
            ),
        )
    }
}

/** The darkness left after the last target, or null. */
private fun readDarknessLeft(events: List<NightEvent>): DarknessLeft? {
    val event = events.firstOrNull { it.kind == "dark" && stateOf(it) != EventState.DONE } ?: return null
    return DarknessLeft(event.durationS.roundToInt(), instant(event.startUtc), instant(event.endUtc))
}

private const val SECONDS_PER_MINUTE = 60

/** What the desktop calls the calibration frames, as the target of a session. */
private const val DARKS_NAME = "Calibration"

/** The short names the desktop shows for a flat's filter, by the library's names. */
private val SHORT_FILTER_NAMES = mapOf("Luminance" to "L", "Star Analyzer 200" to "SPEC")

/** The id given to the darks, which are no observation of the plan. */
private const val DARKS_ID = "darks"

/** The calibration frames of the night, merged by the desktop over all targets, or null when there are none. */
private fun readDarks(result: ObservationSchedule?): PlannedObservation? {
    val rows = result?.nightDarks.orEmpty().map { row ->
        val planned = row.count.toInt()
        val taken = row.framesTaken.toInt().coerceIn(0, planned)
        // A bias, and a flat whose exposure is found automatically, name none.
        val seconds = row.exposureS ?: 0.0
        val filter = filterName(row.filter)?.let { SHORT_FILTER_NAMES[it] ?: it }
        val left = ((planned - taken) * seconds).roundToInt()
        ExposureRow(filter, seconds, taken, planned, left, row.frameType.lowercase())
    }
    if (rows.isEmpty()) return null
    return PlannedObservation(
        DARKS_ID,
        DARKS_NAME,
        taken = rows.sumOf { it.taken },
        planned = rows.sumOf { it.planned },
        secondsLeft = rows.sumOf { it.secondsLeft },
        rows = rows,
    )
}

/** The calibration frames with those the session has just taken, which the plan counts only later. */
private fun withRunning(darks: PlannedObservation, session: DesktopSession): PlannedObservation {
    val running = session.exposure?.takeIf { session.target == DARKS_NAME } ?: return darks
    val rows = darks.rows.toMutableList()
    // The session names what it takes: "Dark", "Bias" or "Flat L".
    val words = running.filterName.orEmpty().split(" ", limit = 2)
    val kind = words[0].lowercase().takeIf { it == "flat" || it == "bias" } ?: "dark"
    val place = rows.indexOfFirst {
        it.kind == kind && it.taken < it.planned && when (kind) {
            "flat" -> it.filterName == words.getOrNull(1)
            "dark" -> it.exposureSeconds == running.exposureSeconds
            else -> true
        }
    }
    if (place < 0) return darks
    val row = rows[place]
    // The session counts only what it still had to take.
    val taken = (row.planned - (running.planned - running.taken)).coerceIn(row.taken, row.planned)
    rows[place] = row.copy(taken = taken, secondsLeft = ((row.planned - taken) * row.exposureSeconds).roundToInt())
    return darks.copy(taken = rows.sumOf { it.taken }, secondsLeft = rows.sumOf { it.secondsLeft }, rows = rows)
}

/** The Sun's times of tonight, or null when the desktop sends none. */
private fun readHours(tonight: ObservationSchedule?): NightHours? = tonight?.let {
    NightHours(instant(it.sunsetUtc), instant(it.darkStartsUtc), instant(it.darkEndsUtc), instant(it.sunriseUtc))
}?.takeIf { it != NightHours(null, null, null, null) }

/** The desktop changes its plan only between sessions. */
private fun canReorder(session: DesktopSession, entries: List<ReadObservation>): Boolean =
    !session.areControlsLocked && session.phase != SessionPhase.OFFLINE && entries.size > 1

/**
 * Tonight's plan with its observations in another order. None is ever lost: the desktop would take one
 * that is missing out of the night.
 *
 * What the desktop worked out from the old order is left out, as it is wrong now, until the plan is read again.
 */
internal fun inOrder(tonight: ObservationSchedule, ids: List<String>): ObservationSchedule {
    val places = ids.withIndex().associate { it.value to it.index }
    // The sort keeps the order of those that are not named.
    val sorted = tonight.observations.sortedBy { places[it.id] ?: Int.MAX_VALUE }
    val untimed = sorted.map { entry ->
        entry.copy(expectedStartUtc = null, expectedEndUtc = null, chip = entry.chip?.takeUnless { it.code in PLACE_CODES })
    }
    return tonight.copy(observations = untimed, nightEvents = emptyList())
}

private const val MILLIS_PER_SECOND = 1_000

/** Reads the answer of images:last, or null when it holds no picture. The facts come from the file's own header. */
internal fun readLastImage(answer: ViewerImage): LastImage? {
    val picture = readPicture(answer.imageData) ?: return null
    val header = answer.headers.associate { it["key"] to it["value"]?.trim()?.ifEmpty { null } }
    val exposure = (header["EXPTIME"] ?: header["EXPOSURE"])?.toDoubleOrNull()
    val beganAt = header["DATE-OBS"]?.let { text ->
        try {
            // FITS files write the time in UTC, without saying so.
            LocalDateTime.parse(text.removeSuffix("Z")).toInstant(ZoneOffset.UTC).toEpochMilli()
        } catch (exception: DateTimeParseException) {
            null
        }
    }
    return LastImage(
        targetName = header["OBJECT"] ?: answer.id,
        filterName = header["FILTER"],
        exposureSeconds = exposure?.roundToInt(),
        takenAtMillis = beganAt?.plus(((exposure ?: 0.0) * MILLIS_PER_SECOND).roundToLong()),
        picture = picture,
    )
}
