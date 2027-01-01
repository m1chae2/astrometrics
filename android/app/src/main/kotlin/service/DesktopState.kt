/*
 * Purpose: The one place that decides what state the desktop is in, and the words
 * and color for it. The screen, the notification and the chip all ask here.
 */
package org.astrometrics.remote.service

import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.DesktopStop
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.SessionPhase

/** The words the desktop uses for what the mount is doing. */
private const val TRACKING = "Tracking"
private const val SLEWING = "Slewing"
private const val IDLE = "Idle"
private const val NOT_TRACKING = "Not Tracking"

/** The two kinds of stop this app understands. */
internal const val TRACKING_ENDED = "tracking_ended"
private const val TELESCOPE_LOST = "telescope_lost"

/** What the desktop and its telescope are doing. */
enum class DesktopSituation {
    /** No report has arrived yet. */
    WAITING,
    TRACKING,
    MOVING,
    PARKED,

    /** Connected, and doing something that needs no color. */
    QUIET,
    TELESCOPE_OFF,

    /** The telescope stopped without being asked to. */
    STOPPED,

    /** The phone cannot reach the desktop. */
    UNREACHABLE,
    KEY_REFUSED,
}

/**
 * The state in words.
 *
 * @property situation What is going on.
 * @property word One or two words, such as "Tracking".
 * @property tone The color, or null for the ordinary gray.
 * @property sentence A line under the target that says what went wrong or what is awaited, or null.
 * @property target What the telescope points at, or null.
 * @property chip The words for the chip in the status bar, or null.
 * @property isDoubtful True while the link is up, but the desktop does not answer or cannot be understood. Its buttons
 *   stay, as a stop may still arrive.
 */
data class DesktopState(
    val situation: DesktopSituation,
    val word: String,
    val tone: PartTone?,
    val sentence: String?,
    val target: String?,
    val chip: String?,
    val isDoubtful: Boolean = false,
) {
    /** True for a state the user should look at: stopped, or out of reach. */
    val isAlert: Boolean get() = situation == DesktopSituation.STOPPED || isOld

    /** True when the values are no longer current, because the desktop cannot be heard. */
    val isOld: Boolean
        get() = situation == DesktopSituation.UNREACHABLE || situation == DesktopSituation.KEY_REFUSED
}

/** The text, or null when the desktop has nothing to say: it sends "Unknown" for some of these. */
fun known(text: String?): String? =
    text?.takeUnless { it.isBlank() || it.equals("Unknown", ignoreCase = true) }

/** True while the mount moves to a target by itself. */
val DesktopTelescope.isSlewing: Boolean get() = isConnected && tracking == SLEWING

/** True when the mount follows the sky. */
val DesktopTelescope.isTracking: Boolean get() = isConnected && tracking == TRACKING

/** The stop to show, or null when there is none of a kind this app knows. */
val DesktopTelescope.knownStop: DesktopStop?
    get() = stop?.takeIf { it.kind == TRACKING_ENDED || it.kind == TELESCOPE_LOST }

/**
 * Chooses the state. A lost link comes first, because everything else is then
 * old news. A stop comes next.
 *
 * @param formatTime Writes a clock time, such as "4:18".
 */
fun desktopState(status: MonitorStatus, words: Words, formatTime: (Long) -> String): DesktopState {
    val telescope = status.message?.telescope
    return when {
        status.link == MonitorLink.KEY_REFUSED || status.link == MonitorLink.RETRYING ->
            lostState(status, words, formatTime)
        telescope == null -> DesktopState(
            situation = DesktopSituation.WAITING,
            word = words.text(R.string.status_connecting),
            tone = null,
            sentence = words.text(R.string.waiting_for_report),
            target = null,
            chip = null,
        )
        else -> telescopeState(telescope, sessionOf(status), isNightOver(status), words, formatTime).let {
            val doubt = when {
                !status.isAnswering -> words.text(R.string.not_answering)
                !status.isReadable -> lastHeard(status, words, formatTime)
                else -> return@let it
            }
            it.copy(sentence = it.sentence ?: doubt, isDoubtful = true)
        }
    }
}

/** The session while it has the telescope, or null. Its target then counts, also before the telescope is there. */
private fun sessionOf(status: MonitorStatus): DesktopSession? = status.message?.session?.takeIf { it.areControlsLocked }

/** True after a night that ended well. The desktop then lets go of the telescope, which is no fault. */
private fun isNightOver(status: MonitorStatus): Boolean =
    status.message?.session?.let { it.phase == SessionPhase.DONE && !it.isFailed } == true

/** When the values that are shown arrived, or null when none did. */
private fun lastHeard(status: MonitorStatus, words: Words, formatTime: (Long) -> String): String? =
    status.heardAtMillis?.let { words.text(R.string.last_heard, formatTime(it)) }

/** The state while the desktop cannot be heard. */
private fun lostState(status: MonitorStatus, words: Words, formatTime: (Long) -> String): DesktopState {
    val isKeyRefused = status.link == MonitorLink.KEY_REFUSED
    return DesktopState(
        situation = if (isKeyRefused) DesktopSituation.KEY_REFUSED else DesktopSituation.UNREACHABLE,
        word = words.text(if (isKeyRefused) R.string.status_key_refused else R.string.state_disconnected),
        tone = PartTone.CAUTION,
        sentence = when {
            isKeyRefused -> words.text(R.string.key_refused_sentence)
            else -> lastHeard(status, words, formatTime) ?: words.text(R.string.status_retrying)
        },
        target = sessionOf(status)?.target ?: known(status.message?.telescope?.targetName),
        chip = words.text(R.string.chip_offline),
    )
}

/** The state from a current report. */
private fun telescopeState(
    telescope: DesktopTelescope,
    session: DesktopSession?,
    isNightOver: Boolean,
    words: Words,
    formatTime: (Long) -> String,
): DesktopState {
    val target = session?.target ?: known(telescope.targetName)
    val stop = telescope.knownStop
    if (stop != null) {
        return DesktopState(
            situation = DesktopSituation.STOPPED,
            word = words.text(R.string.state_stopped),
            tone = PartTone.BAD,
            sentence = stopSentence(stop, words, formatTime),
            target = target,
            chip = words.text(R.string.state_stopped),
        )
    }
    val tracking = known(telescope.tracking)
    val (situation, word) = when {
        !telescope.isConnected ->
            DesktopSituation.TELESCOPE_OFF to
                words.text(if (isNightOver) R.string.night_over else R.string.telescope_not_connected)
        tracking == TRACKING -> DesktopSituation.TRACKING to words.text(R.string.chip_tracking)
        tracking == SLEWING -> DesktopSituation.MOVING to words.text(R.string.state_slewing)
        tracking?.contains("park", ignoreCase = true) == true ->
            DesktopSituation.PARKED to words.text(R.string.state_parked)
        tracking == IDLE -> DesktopSituation.QUIET to words.text(R.string.state_idle)
        tracking == NOT_TRACKING -> DesktopSituation.QUIET to words.text(R.string.state_not_tracking)
        else -> DesktopSituation.QUIET to (tracking?.let { readable(it) } ?: words.text(R.string.status_connected))
    }
    val isTracking = situation == DesktopSituation.TRACKING
    return DesktopState(
        situation = situation,
        word = word,
        // Green for both, as on the desktop.
        tone = PartTone.GOOD.takeIf { isTracking || situation == DesktopSituation.MOVING },
        sentence = null,
        target = target,
        chip = if (isTracking || session?.isGoing == true) trackingChip(session?.targetId ?: target, words) else null,
    )
}

/** What happened and when, such as "Stopped tracking at 4:18". */
private fun stopSentence(stop: DesktopStop, words: Words, formatTime: (Long) -> String): String {
    val isLost = stop.kind == TELESCOPE_LOST
    val time = stop.atUnixMs?.let(formatTime)
        ?: return words.text(if (isLost) R.string.lost_telescope else R.string.stopped_tracking)
    return words.text(if (isLost) R.string.lost_telescope_at else R.string.stopped_tracking_at, time)
}

/** The words for the link itself, which a screen reader says with the desktop's name. */
fun linkWord(link: MonitorLink, words: Words): String = words.text(
    when (link) {
        MonitorLink.DISCONNECTED -> R.string.status_disconnected
        MonitorLink.CONNECTING -> R.string.status_connecting
        MonitorLink.CONNECTED -> R.string.status_connected
        MonitorLink.RETRYING -> R.string.state_disconnected
        MonitorLink.KEY_REFUSED -> R.string.status_key_refused
    },
)

/** The color of the dot beside the desktop's name. */
fun linkTone(link: MonitorLink): PartTone? = when (link) {
    MonitorLink.DISCONNECTED, MonitorLink.CONNECTING -> null
    MonitorLink.CONNECTED -> PartTone.GOOD
    MonitorLink.RETRYING, MonitorLink.KEY_REFUSED -> PartTone.CAUTION
}
