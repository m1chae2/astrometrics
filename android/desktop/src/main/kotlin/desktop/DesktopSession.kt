// Purpose: The observing session as the desktop reports it: where it stands, and which buttons it allows.
package org.astrometrics.remote.desktop

import java.time.OffsetDateTime
import java.time.format.DateTimeParseException
import kotlin.math.roundToInt
import org.astrometrics.remote.desktop.wire.SessionState

/** Where the session stands. The names are the desktop's own words. */
enum class SessionPhase { IDLE, RUNNING, PAUSING, PAUSED, STOPPING, DONE, OFFLINE }

/** What the telescope does while a session runs. The names are the desktop's own words. */
enum class SessionStep { MOVING, ALIGNING, FOCUSING, GUIDING, IMAGING, DITHERING, WAITING, PARKING }

/** Which buttons to offer. Only the desktop decides this, so that all its windows and the phone agree. */
data class SessionActions(
    val start: Boolean = false,
    val pause: Boolean = false,
    val skip: Boolean = false,
    val stop: Boolean = false,
    val park: Boolean = false,
    /** The second choice of Stop: stop and take the night's missing darks. */
    val takeDarks: Boolean = false,
)

/**
 * What a start must have confirmed by the user. The desktop decides this, and refuses a start without it.
 *
 * @property isInDaylight The Sun is up, and imaging would begin at once.
 * @property needsSolarFilter The telescope would come near the Sun.
 */
data class StartChecks(val isInDaylight: Boolean = false, val needsSolarFilter: Boolean = false) {
    /** True when there is something to confirm. */
    val isAny: Boolean get() = isInDaylight || needsSolarFilter
}

/**
 * The session.
 *
 * @property step What the telescope does now, or null when the desktop does not say.
 * @property stepLabel The step in the desktop's own words, such as "Calibrating", or null.
 * @property exposure The row of the plan being taken, or null.
 * @property message A sentence for the user, or null.
 * @property nightSecondsLeft How long the whole night still takes, moves and calibration included, or null.
 * @property isFailed True when the last start was refused or its run broke off. [message] then says why.
 * @property startChecks What the user must confirm before a start.
 * @property areControlsLocked True while every control of the telescope but Park and STOP is off.
 */
data class DesktopSession(
    val phase: SessionPhase,
    val targetId: String? = null,
    val targetName: String? = null,
    val step: SessionStep? = null,
    val stepLabel: String? = null,
    val exposure: ExposureRow? = null,
    val nextTargetName: String? = null,
    val message: String? = null,
    val nightSecondsLeft: Int? = null,
    val isFailed: Boolean = false,
    val can: SessionActions = SessionActions(),
    val startChecks: StartChecks = StartChecks(),
    val areControlsLocked: Boolean = false,
) {
    /** True while the desktop is taking the night. A paused session waits, and does not go on by itself. */
    val isGoing: Boolean
        get() = phase == SessionPhase.RUNNING || phase == SessionPhase.PAUSING || phase == SessionPhase.STOPPING

    /** True while pictures are taken. A dither is a short move between two of them. */
    val isImaging: Boolean get() = step == SessionStep.IMAGING || step == SessionStep.DITHERING

    /** The target to name, or null. */
    val target: String? get() = targetName ?: targetId
}

/** The value whose name is this word of the desktop, or null for a word this app does not know. */
internal inline fun <reified T : Enum<T>> wordOf(text: String?): T? =
    enumValues<T>().firstOrNull { it.name.equals(text, ignoreCase = true) }

/** A time such as "2026-12-24T20:15:00+00:00" as clock time, or null when there is none. */
internal fun instant(text: String?): Long? = try {
    text?.let { OffsetDateTime.parse(it).toInstant().toEpochMilli() }
} catch (exception: DateTimeParseException) {
    null
}

/** Reads the "session" of a system_state_update. */
internal fun readSession(session: SessionState): DesktopSession = DesktopSession(
    // A new word of a later desktop is taken for the nearest one, by what matters here.
    phase = wordOf<SessionPhase>(session.state) ?: if (session.controlsLocked) SessionPhase.RUNNING else SessionPhase.IDLE,
    targetId = session.targetId?.ifBlank { null },
    targetName = session.targetName?.ifBlank { null },
    step = wordOf<SessionStep>(session.step),
    stepLabel = session.stepLabel?.ifBlank { null },
    exposure = session.exposure?.let { row ->
        ExposureRow(
            filterName = filterName(row.filter),
            exposureSeconds = row.exposureS,
            taken = row.framesTaken.toInt(),
            planned = row.framesPlanned.toInt(),
            secondsLeft = session.remainingS?.roundToInt() ?: 0,
        )
    },
    nextTargetName = session.nextTargetName?.ifBlank { null },
    message = session.message?.ifBlank { null },
    nightSecondsLeft = session.nightLeftS?.roundToInt(),
    isFailed = session.failed,
    can = session.can.run { SessionActions(start, pause, skip, stop, park, takeDarks) },
    startChecks = StartChecks(session.startNeedsDaylight, session.startNeedsSolarFilter),
    areControlsLocked = session.controlsLocked,
)
