// Purpose: The words for when each target runs tonight, and the chip on its card.
package org.astrometrics.remote.service

import kotlin.math.abs
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.EventState
import org.astrometrics.remote.desktop.NightPlan
import org.astrometrics.remote.desktop.PlannedObservation

private const val SECONDS_PER_MINUTE = 60
private const val MILLIS_PER_MINUTE = 60_000L

/** The AM or PM at the end of a clock time, with the space before it, which Android makes a narrow one. */
private val halfOfDay = Regex("""[\s\u00a0\u202f]?[AP]\.?M\.?$""", RegexOption.IGNORE_CASE)

/** When a target runs, such as "9:10 – 9:36 PM". The first AM or PM is left out when both are the same. */
fun timeRange(startMillis: Long, endMillis: Long, words: Words, formatTime: (Long) -> String): String {
    val start = formatTime(startMillis)
    val end = formatTime(endMillis)
    val same = halfOfDay.find(end)?.value.orEmpty()
    return words.text(R.string.time_range, start.removeSuffix(same), end)
}

/**
 * When a target is expected to run, or null when that is not known or it is no longer to come. When the
 * mount changes sides meanwhile, that time stands before it, such as "Flip 11:42 PM · 9:10 PM – 12:36 AM".
 */
fun runTime(observation: PlannedObservation, words: Words, formatTime: (Long) -> String): String? {
    val start = observation.expectedStartMillis ?: return null
    val end = observation.expectedEndMillis ?: return null
    if (!observation.isAwaited) return null
    val flip = observation.flipMillis?.let { words.text(R.string.flip_at, formatTime(it)) }
    return listOfNotNull(flip, timeRange(start, end, words, formatTime)).joinToString(" \u00b7 ")
}

/**
 * The one chip of a card.
 *
 * @property tone Red for what spoils the pictures, yellow for a warning, or null for a plain fact.
 */
data class CardChip(val label: String, val tone: PartTone?)

/** What the card already tells by its color and its check mark, or does not tell at all. */
private val UNSHOWN_CODES = setOf("running", "complete", "suggested")

/**
 * The desktop's chip for a target, in its own words and color, or null for none.
 *
 * @param isTaken True for the target being taken, whose card shows what is done instead.
 */
fun cardChip(observation: PlannedObservation, isTaken: Boolean, formatTime: (Long) -> String): CardChip? {
    val chip = observation.chip?.takeUnless { isTaken || it.code in UNSHOWN_CODES } ?: return null
    val tone = when (chip.tone) {
        "error" -> PartTone.BAD
        "warning" -> PartTone.CAUTION
        else -> null
    }
    return CardChip(listOfNotNull(chip.label, chip.atMillis?.let(formatTime)).joinToString(" "), tone)
}

/**
 * A time in which the telescope has nothing to do.
 *
 * @property length Such as "1 h 28 min".
 * @property span From when to when, such as "6:36 – 8:04 PM", or null when that is not known.
 * @property isRunning True while the telescope waits now.
 */
data class NightGap(val length: String, val span: String?, val isRunning: Boolean = false)

/** The gap before each target, by its place in the night, for those that have one. */
fun gapsBefore(plan: NightPlan, words: Words, formatTime: (Long) -> String): Map<Int, NightGap> =
    plan.observations.withIndex().mapNotNull { (place, observation) ->
        val minutes = observation.gapMinutes?.takeIf { observation.isAwaited } ?: return@mapNotNull null
        // It ends where the setup begins.
        val span = (observation.setup?.startMillis ?: observation.expectedStartMillis)?.let { end ->
            val before = if (place == 0) plan.hours?.darkStartsMillis else plan.observations[place - 1].expectedEndMillis
            timeRange(gapStart(end - minutes * MILLIS_PER_MINUTE, before), end, words, formatTime)
        }
        place to NightGap(spanOfTime(minutes * SECONDS_PER_MINUTE, words), span, observation.isInGap)
    }.toMap()

/**
 * When a gap begins. The length is in whole minutes, so the exact end of the one before is taken when it
 * fits. It does not when that one is given up early, because it sets.
 */
private fun gapStart(counted: Long, before: Long?): Long =
    before?.takeIf { abs(it - counted) <= MILLIS_PER_MINUTE } ?: counted

/**
 * The card before a target.
 *
 * @property label "Slew, Align, Guide", or while it runs only what the telescope does now, such as "Calibrating".
 * @property detail How long it takes and from when to when, or null when nothing is known.
 */
data class SetupCard(val label: String, val detail: String?, val isRunning: Boolean)

/** The setup before a target, or null when there is none or it is over. The desktop says whether it runs. */
fun setupCard(observation: PlannedObservation, plan: NightPlan, words: Words, formatTime: (Long) -> String): SetupCard? {
    val setup = observation.setup?.takeIf { observation.isAwaited && it.state != EventState.DONE } ?: return null
    val isRunning = setup.state == EventState.RUNNING
    val span = setup.startMillis?.let { start -> setup.endMillis?.let { timeRange(start, it, words, formatTime) } }
    val length = setup.seconds?.let { spanOfTime(it, words) }
    // The session hears of a new step before the plan is read again.
    val step = if (isRunning) stepWord(plan.session) ?: setup.step else null
    return SetupCard(
        label = step ?: words.text(R.string.setup_steps),
        detail = listOfNotNull(length, span).joinToString(" \u00b7 ").ifEmpty { null },
        isRunning = isRunning,
    )
}

/** The full darkness left after the last target, or null for none. */
fun darknessLeft(plan: NightPlan, words: Words, formatTime: (Long) -> String): NightGap? = plan.darknessLeft?.let { left ->
    val span = left.startMillis?.let { start -> left.endMillis?.let { timeRange(start, it, words, formatTime) } }
    NightGap(spanOfTime(left.seconds, words), span)
}
