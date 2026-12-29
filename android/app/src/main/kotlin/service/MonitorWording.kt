// Purpose: Choose what the desktop notification shows. The state itself comes from DesktopState.kt.
package org.astrometrics.remote.service

import java.util.Locale
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopJob
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.percentOf

private const val MILLIS_PER_MINUTE = 60_000L

/** The kinds of job that take pictures, as the desktop module names them. */
private val TARGET_RUN_TYPES = setOf("Capture", "Observation")

/** A word from the desktop, such as "running" or "plate_solving", made readable. */
fun readable(word: String): String = word.replace('_', ' ').replaceFirstChar { it.uppercase() }

/** A job's kind and target, such as "Stacking M 57". */
fun jobTitle(job: DesktopJob): String = listOfNotNull(readable(job.type), job.targetName).joinToString(" ")

/**
 * True for a run that is taking the shown target's pictures. Its progress goes beside the target.
 *
 * @param filterName The filter in use, which a capture is named after.
 */
fun isTargetRun(job: DesktopJob, state: DesktopState, filterName: String?): Boolean =
    job.type in TARGET_RUN_TYPES && job.progressPercent != null &&
        state.situation == DesktopSituation.TRACKING && state.target != null &&
        job.targetName in listOf(null, state.target, filterName)

/** A job in one line: its title, then the percentage, or else its status in words. */
fun jobSummary(job: DesktopJob, words: Words): String {
    val progress = job.progressPercent?.let { words.text(R.string.percent, it) } ?: readable(job.status)
    return words.text(R.string.job_summary, jobTitle(job), progress)
}

/** An error in arcseconds, written with a point as on the desktop. */
private fun arcseconds(value: Double): String = String.format(Locale.US, "%.2f", value)

/**
 * What the camera is doing, or null when it is idle. The countdown in "Exposing (57s)" is left
 * out: the notification is not sent often enough to count down. "Downloading" reads "Reading out",
 * as on the desktop.
 */
private fun cameraActivity(telescope: DesktopTelescope, words: Words): String? {
    val status = known(telescope.cameraStatus)?.substringBefore(" (") ?: return null
    return when {
        status.equals("Idle", ignoreCase = true) -> null
        status.equals("Downloading", ignoreCase = true) -> words.text(R.string.camera_reading_out)
        else -> readable(status)
    }
}

/** Everything about the telescope in full words, for a screen reader. Unknown facts are left out. */
private fun spokenReadings(telescope: DesktopTelescope, words: Words): List<String> = listOfNotNull(
    cameraActivity(telescope, words)?.let { words.text(R.string.spoken_camera, it) },
    known(telescope.filterName)?.let { words.text(R.string.spoken_filter, it) },
    guidingWord(telescope, words)?.let { words.text(R.string.spoken_reading, words.text(R.string.name_guiding_state), it) },
    telescope.guidingRmsArcsec?.let {
        val spoken = words.text(R.string.spoken_arcseconds, arcseconds(it))
        words.text(R.string.spoken_reading, words.text(R.string.name_guiding), spoken)
    },
)

/**
 * Everything that can be seen in the desktop notification.
 *
 * @property title The first line.
 * @property text What went wrong, or another job. Android leaves it out while there are columns.
 * @property spoken All of it in full words, for a screen reader.
 * @property chip A very short form for the status bar, or null.
 * @property isWorthShowing Whether it belongs on the lock screen.
 * @property heardAtMillis When the values arrived, to the minute, or null.
 * @property progressPercent The running job's progress, or null for no progress bar.
 * @property isAlert True when the telescope stopped or the desktop cannot be heard.
 * @property exposureEndsAtMillis What to count down to, or null when no exposure is running.
 * @property columns The readings in columns, the camera first, or none when they are not current.
 */
data class MonitorContent(
    val title: List<TextPart>,
    val text: List<TextPart>,
    val spoken: String,
    val chip: String? = null,
    val isWorthShowing: Boolean = false,
    val heardAtMillis: Long? = null,
    val progressPercent: Int? = null,
    val isAlert: Boolean = false,
    val exposureEndsAtMillis: Long? = null,
    val columns: List<ReadingColumn> = emptyList(),
)

/**
 * One of the columns under the title.
 *
 * @property label The small capital label above the value.
 * @property value What is shown.
 * @property tone The value's color, or null for the ordinary text color.
 * @property isTimer True to show the exposure's countdown, or 00:00 once it is over, instead of [value].
 */
data class ReadingColumn(val label: String, val value: String, val tone: PartTone? = null, val isTimer: Boolean = false)

/**
 * The two columns: the camera and the guiding error. A column holds only a short value, so the
 * filter goes in the title. An unknown value is a dash.
 *
 * While a picture is taken and read out, the camera's column stays a timer: the words would be cut off.
 */
private fun readingColumns(telescope: DesktopTelescope, words: Words): List<ReadingColumn> {
    val unknown = words.text(R.string.unknown_value)
    val idle = known(telescope.cameraStatus)?.let { readable(it) }
    val isTaking = isTakingPicture(telescope.cameraStatus)
    val camera = ReadingColumn(
        label = words.text(if (isTaking) R.string.label_exposing else R.string.label_camera),
        value = cameraActivity(telescope, words) ?: idle ?: unknown,
        tone = PartTone.ACTIVE.takeIf { isTaking },
        isTimer = isTaking,
    )
    val guiding = ReadingColumn(
        words.text(R.string.label_guiding),
        guidingWord(telescope, words)
            ?: telescope.guidingRmsArcsec?.let { words.text(R.string.arcseconds, arcseconds(it)) }
            ?: unknown,
        guidingTone(telescope),
    )
    return listOf(camera, guiding)
}

/** One line: its sections with room between them. */
private fun joined(sections: List<List<TextPart>>, words: Words): List<TextPart> = sections
    .reduceOrNull { line, section -> line + TextPart(words.text(R.string.separator), PartTone.LABEL) + section }
    .orEmpty()

/**
 * Chooses what the desktop notification shows.
 *
 * @param formatTime Writes a clock time, such as "4:18".
 * @param exposureEndsAtMillis From [ExposureClock].
 */
fun monitorContent(
    status: MonitorStatus,
    words: Words,
    exposureEndsAtMillis: Long? = null,
    formatTime: (Long) -> String,
): MonitorContent {
    val state = desktopState(status, words, formatTime)
    val telescope = status.message?.telescope
    val running = status.message?.jobs.orEmpty().filter { it.isRunning }
    // Old jobs are not shown as if they were still running.
    val found = if (state.isOld) null else running.firstOrNull { it.progressPercent != null } ?: running.firstOrNull()
    val target = state.target?.takeIf {
        state.situation == DesktopSituation.TRACKING || state.situation == DesktopSituation.STOPPED ||
            status.message?.session?.isGoing == true && !state.isOld
    }
    // A capture is named after its filter, which has a reading of its own.
    val job = found?.let { if (it.targetName == telescope?.filterName) it.copy(targetName = null) else it }
    // A run that is taking this target's pictures needs no line: its progress goes beside the target.
    val isTargetRun = found != null && isTargetRun(found, state, telescope?.filterName)
    val current = telescope?.takeIf { it.isConnected && !state.isOld && status.isReadable }
    // Values too old to show must not count down either.
    val countdown = exposureEndsAtMillis.takeIf { current != null && isExposing(current.cameraStatus) }

    // The notification says where to look when the key is wrong, as the screen's card is not there.
    val sentence = if (state.situation == DesktopSituation.KEY_REFUSED) {
        words.text(R.string.key_refused_short)
    } else {
        state.sentence
    }
    val session = status.message?.session?.takeIf { it.isGoing && !state.isOld }
    // Before its pictures the step says more than "Tracking". A stop still says that it stopped.
    val word = stepWord(session)?.takeUnless { state.isAlert } ?: state.word
    var title = stateParts(word, state.tone, words)
    if (target != null) {
        title = title + listOf(
            TextPart(words.text(R.string.separator), PartTone.LABEL),
            TextPart(words.text(R.string.label_target), PartTone.LABEL),
            TextPart(" "),
            TextPart(target, PartTone.TARGET, isBold = true, isMono = true, isUnderlined = true),
        )
    }
    // While a session runs its pictures count, and not a job of one of its steps.
    val sessionPercent = session?.exposure?.let { percentOf(it.taken, it.planned) }
    val targetPercent = if (session != null) sessionPercent else job?.progressPercent.takeIf { isTargetRun }
    if (targetPercent != null) {
        val percent = words.text(R.string.percent, targetPercent)
        title = title + listOf(TextPart("  "), TextPart(percent, isMono = true))
    }
    known(current?.filterName)?.let {
        title = title + listOf(
            TextPart(words.text(R.string.separator), PartTone.LABEL),
            TextPart(words.text(R.string.label_filter), PartTone.LABEL),
            TextPart(" "),
            TextPart(it, isBold = true, isMono = true),
        )
    }

    val inWords = listOfNotNull(
        sentence?.let { listOf(TextPart(it)) },
        job?.takeUnless { isTargetRun }?.let { listOf(TextPart(jobSummary(it, words))) },
    )
    val spoken = listOfNotNull(
        listOfNotNull(word, target).joinToString(" "),
        sentence,
        job?.let { jobSummary(it, words) },
    ) + current?.let { spokenReadings(it, words) }.orEmpty()

    // A lost desktop matters only when something was going on. A stop always does.
    val wasBusy = telescope != null && (telescope.isTracking || telescope.knownStop != null) || running.isNotEmpty()
    val isWorthShowing = when {
        state.isOld -> wasBusy
        else -> telescope != null && (telescope.isConnected || telescope.knownStop != null || job != null)
    }
    return MonitorContent(
        title = title,
        text = joined(inWords, words),
        spoken = spoken.joinToString(". "),
        // While there is a state to show, the chip says it. Otherwise it can show a job's progress.
        chip = state.chip ?: job?.progressPercent?.let { words.text(R.string.percent, it) },
        isWorthShowing = isWorthShowing,
        // Only the minute is shown, so seconds must not count as a change.
        heardAtMillis = status.heardAtMillis?.let { it - it % MILLIS_PER_MINUTE },
        progressPercent = if (session != null) sessionPercent else job?.progressPercent,
        isAlert = state.isAlert,
        exposureEndsAtMillis = countdown,
        columns = current?.let { readingColumns(it, words) }.orEmpty(),
    )
}

/** True for a change that must not wait: a stop, or a desktop that can no longer be heard. */
fun isUrgentChange(old: MonitorContent, new: MonitorContent): Boolean =
    new.isAlert && (!old.isAlert || new.title != old.title)
