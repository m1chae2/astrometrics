// Purpose: Check the run times and the chips on the cards of tonight.
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.DarknessLeft
import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.EventState
import org.astrometrics.remote.desktop.NightHours
import org.astrometrics.remote.desktop.NightPlan
import org.astrometrics.remote.desktop.PlannedObservation
import org.astrometrics.remote.desktop.RunState
import org.astrometrics.remote.desktop.SessionPhase
import org.astrometrics.remote.desktop.SessionStep
import org.astrometrics.remote.desktop.TargetChip
import org.astrometrics.remote.desktop.TargetSetup
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Tests for [timeRange], [runTime], [cardChip], [gapsBefore] and [setupCard]. */
class NightTimesTest {
    private val planned = PlannedObservation("1", "M 81", 0, 5, expectedStartMillis = 910, expectedEndMillis = 936)
    private val evening = { millis: Long -> "${millis / 100}:${millis % 100} PM" }

    private fun chip(code: String, label: String, tone: String, atMillis: Long? = null, isTaken: Boolean = false) =
        cardChip(planned.copy(chip = TargetChip(code, label, tone, atMillis)), isTaken, evening)

    /** AM or PM is said once when it is the same, also with a narrow space before it. */
    @Test
    fun range() {
        assertEquals("9:10 – 9:36 PM", runTime(planned, TestWords, evening))
        assertEquals("11:50 PM – 12:20 AM", timeRange(0, 1, TestWords) { if (it == 0L) "11:50 PM" else "12:20 AM" })
        assertEquals("9:10 – 9:36\u202fPM", timeRange(910, 936, TestWords) { evening(it).replace(" ", "\u202f") })
        assertEquals("21:10 – 21:36", timeRange(0, 1, TestWords) { if (it == 0L) "21:10" else "21:36" })
        assertNull(runTime(planned.copy(taken = 5), TestWords, evening))
        assertEquals("Flip 9:20 PM · 9:10 – 9:36 PM", runTime(planned.copy(flipMillis = 920), TestWords, evening))
        assertNull(runTime(planned.copy(flipMillis = 920, isLeftOut = true), TestWords, evening))
        assertNull(runTime(planned.copy(expectedEndMillis = null), TestWords, evening))
    }

    /** A gap stands before the target that has to wait, and not before one that is done. */
    @Test
    fun gaps() {
        fun minute(minutes: Int) = minutes * 60_000L
        fun gaps(vararg observations: PlannedObservation, dark: Long? = null) = gapsBefore(
            NightPlan(RunState.READY, observations.toList(), null, hours = NightHours(null, dark, null, null)),
            TestWords,
        ) { "${it / 60_000}:${it / 1_000 % 60}" }
        val first = planned.copy(expectedStartMillis = minute(10), expectedEndMillis = minute(20) + 40_000)
        val second = planned.copy(expectedStartMillis = minute(118), expectedEndMillis = minute(200), gapMinutes = 97)
        // The end of the one before, and not the start less whole minutes, which would be 21:0.
        assertEquals(mapOf(1 to NightGap("1 h 37 min", "20:40 – 118:0")), gaps(first, second))
        // One that sets is given up before its end.
        assertEquals("21:0 – 118:0", gaps(first.copy(expectedEndMillis = minute(60)), second)[1]?.span)
        assertEquals(mapOf(0 to NightGap("12 min", "106:30 – 118:0")), gaps(second.copy(gapMinutes = 12), dark = minute(106) + 30_000))
        assertEquals(mapOf(0 to NightGap("12 min", null)), gaps(second.copy(gapMinutes = 12, expectedStartMillis = null)))
        assertEquals(emptyMap<Int, NightGap>(), gaps(first, second.copy(taken = 5)))
    }

    /** The setup says how long it takes, and what is done while it runs. One that is over is not shown. */
    @Test
    fun setups() {
        fun card(state: EventState, session: DesktopSession? = null, taken: Int = 0) = setupCard(
            planned.copy(taken = taken, setup = TargetSetup(state, 300, 905, 910, step = "Aligning")),
            NightPlan(RunState.RUNNING, emptyList(), "1", session = session),
            TestWords,
            evening,
        )
        assertEquals(SetupCard("Slew, Align, Guide", "5 min · 9:5 – 9:10 PM", isRunning = false), card(EventState.NEXT))
        assertEquals("Aligning", card(EventState.RUNNING)?.label)
        // The session is ahead of the plan.
        val session = DesktopSession(SessionPhase.RUNNING, step = SessionStep.GUIDING, stepLabel = "Calibrating")
        assertEquals(SetupCard("Calibrating", "5 min · 9:5 – 9:10 PM", isRunning = true), card(EventState.RUNNING, session))
        assertNull(card(EventState.DONE))
        assertNull(card(EventState.NEXT, taken = 5))
        assertNull(setupCard(planned, NightPlan(RunState.READY, listOf(planned), null), TestWords, evening))
    }

    /** The darkness left after the last target. */
    @Test
    fun darkness() {
        val night = NightPlan(RunState.READY, listOf(planned), null, darknessLeft = DarknessLeft(28_080, 1_027, 1_115))
        assertEquals(NightGap("7 h 48 min", "10:27 – 11:15 PM"), darknessLeft(night, TestWords, evening))
        assertNull(darknessLeft(night.copy(darknessLeft = null), TestWords, evening))
    }

    /** The card shows the desktop's chip: its words, its color, and its time after them. */
    @Test
    fun chips() {
        assertEquals(CardChip("Interrupts M 42", PartTone.BAD), chip("interrupts", "Interrupts M 42", "error"))
        assertEquals(CardChip("Not up yet", PartTone.CAUTION), chip("not_up", "Not up yet", "warning"))
        assertEquals(CardChip("Sets at 9:20 PM", PartTone.CAUTION), chip("sets", "Sets at", "warning", 920))
        assertEquals(CardChip("Not downloaded", null), chip("waiting_for_download", "Not downloaded", "info"))
        assertEquals(CardChip("Skipped", null), chip("skipped", "Skipped", "neutral"))
        assertNull(chip("running", "Running", "info"))
        assertNull(chip("complete", "Done", "ok"))
        assertNull(chip("suggested", "Suggested", "info"))
        // The card of the target being taken shows what is done instead.
        assertNull(chip("interrupts", "Interrupts M 42", "error", isTaken = true))
        assertNull(cardChip(planned, false, evening))
    }
}
