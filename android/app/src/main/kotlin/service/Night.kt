// Purpose: The words of tonight's plan and of the last picture.
package org.astrometrics.remote.service

import java.time.Instant
import java.time.ZoneId
import kotlin.math.roundToInt
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.ExposureRow
import org.astrometrics.remote.desktop.LastImage
import org.astrometrics.remote.desktop.NightPlan
import org.astrometrics.remote.desktop.NightRequest
import org.astrometrics.remote.desktop.PlannedObservation
import org.astrometrics.remote.desktop.RunState
import org.astrometrics.remote.desktop.SessionPhase
import org.astrometrics.remote.desktop.SessionStep

/** The question before the next target: what is lost, and where the telescope goes. */
fun nextQuestion(plan: NightPlan, words: Words): String {
    val missing = plan.current?.let { it.planned - it.taken } ?: 0
    // The order of the plan is not always the order they are taken in: one that is too low has to wait.
    val next = if (plan.session != null) plan.session?.nextTargetName else plan.next?.targetName
    return listOfNotNull(
        words.text(R.string.next_drops, missing).takeIf { missing > 0 },
        if (next == null) words.text(R.string.next_none) else words.text(R.string.next_moves, next),
    ).joinToString(" ")
}

/** Where a target would come in a new order of the night. */
fun moveMessage(id: String, order: List<String>, plan: NightPlan, words: Words): String {
    val before = order.getOrNull(order.indexOf(id) - 1)
    val name = plan.observations.firstOrNull { it.id == before }?.targetName
    return if (name == null) words.text(R.string.move_first) else words.text(R.string.move_after, name)
}

/**
 * The step before the pictures of a target, or null while pictures are taken and when it is not known.
 * These are the desktop's own words, so that both say the same.
 */
fun stepWord(session: DesktopSession?): String? =
    session?.stepLabel?.takeUnless { session.isImaging }

/** The desktop's sentences while the session waits for the flats' light. With any other one it waits for the cover. */
private val LIGHT_SENTENCES = listOf(
    "Put the light on the telescope, then press Resume.",
    "Too bright. Dim the light, then press Resume.",
    "Too dim. Brighten the light, then press Resume.",
)

/** The end of the desktop's sentence about targets that were left out. */
private const val LEFT_OUT_ENDING = "left out."

/**
 * What the desktop has to say about the session, or null. Its sentence about a target that was left out is
 * not needed twice, once the target's own row says why.
 */
fun nightMessage(plan: NightPlan): String? {
    val message = plan.session?.message ?: return null
    val isAboutLeftOut = message.endsWith(LEFT_OUT_ENDING) && ". " !in message
    val explained = plan.observations.filter { it.isExplained }
    return message.takeUnless { isAboutLeftOut && explained.any { it.targetName in message } }
}

/**
 * What a start does, before it is confirmed: flats need the light on the telescope, darks and bias frames a
 * covered one. Otherwise the telescope moves, and targets that failed are tried again if that can help.
 */
fun startMessage(plan: NightPlan, words: Words): String {
    if (plan.isAtDarks) {
        // A paused calibration with no sentence is your own pause during the flats.
        val session = plan.session
        val needsLight = session != null &&
            (session.message in LIGHT_SENTENCES || session.phase == SessionPhase.PAUSED && session.message == null)
        return words.text(if (needsLight) R.string.light_first else R.string.cover_first)
    }
    // Otherwise the question itself says so.
    val isSunUp = plan.session?.startChecks?.let { it.isInDaylight && it.needsSolarFilter } == true
    val again = plan.observations.filter { it.isWorthRetrying }.joinToString(", ") { it.targetName }
    return listOfNotNull(
        words.text(R.string.sun_is_up).takeIf { isSunUp },
        words.text(R.string.start_again, again).takeIf { again.isNotEmpty() },
        words.text(R.string.start_message),
    ).joinToString(" ")
}

/** What a button that was pressed is doing until the desktop answers. */
private fun askedWord(asked: NightRequest, run: RunState): Int = when (asked) {
    NightRequest.START -> if (run == RunState.PAUSED || run == RunState.PAUSING) R.string.night_resuming else R.string.night_starting
    NightRequest.PAUSE -> R.string.asked_pause
    NightRequest.NEXT_TARGET -> R.string.asked_next
    NightRequest.STOP -> R.string.night_stopping
}

/** How the night ended. What the user skipped is not counted as left out. */
private fun finishedState(plan: NightPlan, words: Words): String {
    val skipped = plan.observations.count { it.isSkipped }
    val leftOut = plan.observations.count { it.isLeftOut } - skipped
    return when {
        leftOut > 0 && skipped > 0 -> words.text(R.string.night_over_both, leftOut, skipped)
        leftOut > 0 -> words.text(R.string.night_over_left_out, leftOut)
        skipped > 0 -> words.text(R.string.night_over_skipped, skipped)
        plan.observations.any { it.isAwaited } || plan.darks?.isDone == false -> words.text(R.string.night_over)
        else -> words.text(R.string.night_finished)
    }
}

/** How the night stands, in a few words, such as "Aligning" or "About 37 min left". */
fun nightState(plan: NightPlan, words: Words): String {
    plan.asked?.let { return words.text(askedWord(it, plan.run)) }
    if (plan.session?.step == SessionStep.PARKING) return stepWord(plan.session).orEmpty()
    return when (plan.run) {
        RunState.READY -> words.text(R.string.night_ready)
        RunState.RUNNING -> plan.session?.stepLabel ?: words.text(R.string.night_left, spanOfTime(secondsLeft(plan), words))
        RunState.PAUSING ->
            // While it moves or waits there is no picture to finish.
            words.text(if (plan.session?.isImaging == true) R.string.night_pausing else R.string.asked_pause)
        RunState.PAUSED -> words.text(R.string.night_paused)
        RunState.STOPPING -> words.text(R.string.night_stopping)
        RunState.STOPPED -> words.text(R.string.night_stopped)
        RunState.FINISHED -> finishedState(plan, words)
        RunState.OFFLINE -> words.text(R.string.night_offline)
    }
}

private const val SECONDS_PER_MINUTE = 60
private const val MINUTES_PER_HOUR = 60
private const val HOURS_PER_DAY = 24
private const val MILLIS_PER_SECOND = 1_000L

/** A rough length of time, such as "18 min" or "1 h 20 min". */
fun roughTime(seconds: Int, words: Words): String {
    val minutes = (seconds + SECONDS_PER_MINUTE - 1) / SECONDS_PER_MINUTE
    val hours = minutes / MINUTES_PER_HOUR
    return if (hours == 0) {
        words.text(R.string.minutes, minutes)
    } else {
        words.text(R.string.hours_minutes, hours, minutes % MINUTES_PER_HOUR)
    }
}

/** A length of time as the desktop writes it, to the nearest minute, such as "3 min", "2 h" or "1 h 20 min". */
fun spanOfTime(seconds: Int, words: Words): String {
    val minutes = (seconds / SECONDS_PER_MINUTE.toDouble()).roundToInt().coerceAtLeast(1)
    val hours = minutes / MINUTES_PER_HOUR
    val rest = minutes % MINUTES_PER_HOUR
    return when {
        hours == 0 -> words.text(R.string.minutes, minutes)
        rest == 0 -> words.text(R.string.hours, hours)
        else -> words.text(R.string.hours_minutes, hours, rest)
    }
}

/** A time that is left, as the desktop writes it, such as "under 1 min left". */
fun timeLeft(seconds: Int, words: Words): String = words.text(
    R.string.time_left,
    if (seconds < SECONDS_PER_MINUTE) words.text(R.string.under_a_minute) else spanOfTime(seconds, words),
)

/**
 * How long a target takes: "3 min" before its first picture, and "3 min left" from then on.
 *
 * @param isCurrent True for the target of the running session.
 */
fun targetTime(seconds: Int, taken: Int, isCurrent: Boolean, words: Words): String =
    if (isCurrent || taken > 0) timeLeft(seconds, words) else spanOfTime(seconds, words)

/** How long the night still takes. The desktop may not tell, and then the moves are not in it. */
fun secondsLeft(plan: NightPlan): Int = plan.session?.nightSecondsLeft ?: plan.observations.filter { it.isAwaited }.sumOf { it.secondsLeft ?: 0 }

/** How long ago the picture was taken, such as "12 s ago", or null when the file does not say. */
fun imageAge(image: LastImage, nowMillis: Long, words: Words): String? {
    val takenAt = image.takenAtMillis ?: return null
    val seconds = ((nowMillis - takenAt) / MILLIS_PER_SECOND).coerceAtLeast(0)
    val days = seconds / SECONDS_PER_MINUTE / MINUTES_PER_HOUR / HOURS_PER_DAY
    return when {
        days >= 2 -> words.text(R.string.days_ago, days.toInt())
        seconds < SECONDS_PER_MINUTE -> words.text(R.string.seconds_ago, seconds.toInt())
        else -> words.text(R.string.time_ago, roughTime(seconds.toInt() - SECONDS_PER_MINUTE + 1, words))
    }
}

/** More than one more exposure and this long, for reading out and moving, is too long to wait for a picture. */
private const val IMAGE_GRACE_SECONDS = 120

/** True when the night is running and a newer picture should have come by now. */
fun isImageLate(image: LastImage, plan: NightPlan?, nowMillis: Long): Boolean {
    val takenAt = image.takenAtMillis ?: return false
    if (plan == null || !plan.run.isActive) return false
    return (nowMillis - takenAt) / MILLIS_PER_SECOND > (image.exposureSeconds ?: 0) + IMAGE_GRACE_SECONDS
}

/** An observing night begins at noon, so that the hours after midnight belong to the evening before. */
private const val NIGHT_BEGINS_HOUR = 12L

/**
 * True for a picture of this observing night. One of unknown date is not shown as tonight's.
 *
 * @param nightStartsMillis When the desktop says that the night begins, or null. Then it is noon where the phone
 *   is, which is wrong when the telescope is far away.
 */
fun isFromTonight(image: LastImage, nightStartsMillis: Long?, nowMillis: Long, zone: ZoneId): Boolean {
    if (nightStartsMillis != null) return image.takenAtMillis?.let { it >= nightStartsMillis } ?: false
    fun night(millis: Long) =
        Instant.ofEpochMilli(millis).atZone(zone).toLocalDateTime().minusHours(NIGHT_BEGINS_HOUR).toLocalDate()
    return image.takenAtMillis?.let { night(it) == night(nowMillis) } ?: false
}

/** One kind of exposure still to take, such as "L 30 s". */
fun exposureName(row: ExposureRow, words: Words): String {
    // Without the ".0" of a whole number of seconds.
    val seconds = row.exposureSeconds.toBigDecimal().stripTrailingZeros().toPlainString()
    return listOfNotNull(row.filterName, words.text(R.string.exposure_length, seconds)).joinToString(" ")
}

/** The calibration frames to take, such as "30 × L Flat, 20 × 300 s Dark, 30 × Bias". */
fun darkRows(darks: PlannedObservation, words: Words): String =
    darks.rows.joinToString(", ") { row ->
        val filter = row.filterName
        when (row.kind) {
            "bias" -> words.text(R.string.bias_row, row.planned)
            "flat" -> if (filter == null) {
                words.text(R.string.flat_row_without_filter, row.planned)
            } else {
                words.text(R.string.flat_row, row.planned, filter)
            }
            else -> words.text(R.string.dark_row, row.planned, exposureName(row, words))
        }
    }

/** The rows to list under the running target: those not done, unless the target's own line already says it all. */
fun rowsToShow(observation: PlannedObservation): List<ExposureRow> =
    if (observation.rows.size < 2) emptyList() else observation.rows.filter { it.taken < it.planned }
