// Purpose: Check the rules of tonight's plan, above all what a skip does and says.
package org.astrometrics.remote.service

import java.time.LocalDateTime
import java.time.ZoneId
import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.ExposureRow
import org.astrometrics.remote.desktop.GuidingState
import org.astrometrics.remote.desktop.LastImage
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorMessage
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.NightPlan
import org.astrometrics.remote.desktop.NightRequest
import org.astrometrics.remote.desktop.PlannedObservation
import org.astrometrics.remote.desktop.RunState
import org.astrometrics.remote.desktop.SessionPhase
import org.astrometrics.remote.desktop.SessionStep
import org.astrometrics.remote.desktop.StartChecks
import org.astrometrics.remote.desktop.TargetChip
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for [NightPlan], [nextQuestion], the age of the last picture and [guidingTone]. */
class NightTest {
    private val first = PlannedObservation("1", "M 45", taken = 12, planned = 30, secondsLeft = 1_080)
    private val second = PlannedObservation("2", "M 42", taken = 0, planned = 10)
    private val third = PlannedObservation("3", "NGC 2244", taken = 0, planned = 5)
    private val plan = NightPlan(RunState.RUNNING, listOf(first, second, third), currentId = "1")

    /** The next one is the first after the current one that misses pictures. */
    @Test
    fun next() {
        assertEquals("2", plan.next?.id)
        assertNull(plan.copy(currentId = "3").next)
        assertEquals("3", plan.copy(observations = listOf(first, second.copy(taken = 10), third)).next?.id)
    }

    /** The question says what is lost, and where the telescope goes. The desktop knows best what is next. */
    @Test
    fun question() {
        assertEquals("Drops 18 pictures for good. Moves to M 42.", nextQuestion(plan, TestWords))
        assertEquals("Drops 5 pictures for good. It is the last target.", nextQuestion(plan.copy(currentId = "3"), TestWords))
        val session = DesktopSession(SessionPhase.RUNNING, "M 45", nextTargetName = "M 81")
        assertEquals("Drops 18 pictures for good. Moves to M 81.", nextQuestion(plan.copy(session = session), TestWords))
        val last = plan.copy(session = session.copy(nextTargetName = null))
        assertEquals("Drops 18 pictures for good. It is the last target.", nextQuestion(last, TestWords))
        assertEquals("Moves to M 81.", nextQuestion(NightPlan(RunState.RUNNING, emptyList(), null, session = session), TestWords))
    }

    /** Before a card is moved, the question says which one it would come after. */
    @Test
    fun move() {
        assertEquals("It will come after M 42.", moveMessage("1", listOf("2", "1", "3"), plan, TestWords))
        assertEquals("It will come first.", moveMessage("3", listOf("3", "1", "2"), plan, TestWords))
    }

    /** The heading follows the session's step, and gives the time left while pictures are taken. */
    @Test
    fun heading() {
        fun heading(phase: SessionPhase, run: RunState, step: SessionStep? = null, label: String? = null) =
            nightState(plan.copy(run = run, session = DesktopSession(phase, "M 45", step = step, stepLabel = label)), TestWords)
        assertEquals("Slewing", heading(SessionPhase.RUNNING, RunState.RUNNING, SessionStep.MOVING, "Slewing"))
        assertEquals("About 18 min left", nightState(plan, TestWords))
        assertEquals("Pausing after this picture", heading(SessionPhase.PAUSING, RunState.PAUSING, SessionStep.IMAGING))
        assertEquals("Pausing", heading(SessionPhase.PAUSING, RunState.PAUSING, SessionStep.WAITING, "Waiting until 9:40 PM"))
        assertEquals("Stopping", heading(SessionPhase.STOPPING, RunState.STOPPING))
        assertEquals("Parking", heading(SessionPhase.STOPPING, RunState.STOPPING, SessionStep.PARKING, "Parking"))
        // A press shows at once, before the desktop has answered.
        assertEquals("Resuming", nightState(plan.copy(run = RunState.PAUSED, asked = NightRequest.START), TestWords))
        assertEquals("Resuming", nightState(plan.copy(run = RunState.PAUSING, asked = NightRequest.START), TestWords))
        assertEquals("Going to the next target", nightState(plan.copy(asked = NightRequest.NEXT_TARGET), TestWords))
    }

    /** The desktop's own words for a step come first. The notification keeps "Tracking" while pictures are taken. */
    @Test
    fun stepLabel() {
        val session = DesktopSession(SessionPhase.RUNNING, "M 45", step = SessionStep.GUIDING, stepLabel = "Calibrating")
        assertEquals("Calibrating", nightState(plan.copy(session = session), TestWords))
        assertEquals("Calibrating", stepWord(session))
        val imaging = session.copy(step = SessionStep.IMAGING, stepLabel = "Taking pictures")
        assertEquals("Taking pictures", nightState(plan.copy(session = imaging), TestWords))
        assertNull(stepWord(imaging))
        // A dither belongs to the pictures.
        val dithering = session.copy(step = SessionStep.DITHERING, stepLabel = "Dithering")
        assertEquals("Dithering", nightState(plan.copy(session = dithering), TestWords))
        assertNull(stepWord(dithering))
    }

    /** Before the darks the telescope does not move, but must be covered. */
    @Test
    fun darks() {
        val rows = listOf(
            ExposureRow("L", 0.0, 0, 30, 0, "flat"),
            ExposureRow(null, 300.0, 0, 20, 6_000, "dark"),
            ExposureRow(null, 0.0, 0, 30, 0, "bias"),
        )
        val darks = PlannedObservation("darks", "Calibration", 0, 80, rows = rows)
        assertEquals("30 × L Flat, 20 × 300 s Dark, 30 × Bias", darkRows(darks, TestWords))
        val night = NightPlan(RunState.PAUSED, listOf(first), "darks", darks = darks)
        assertEquals("Cover the telescope first.", startMessage(night, TestWords))
        val message = "Too dim. Brighten the light, then press Resume."
        val atLight = night.copy(session = DesktopSession(SessionPhase.PAUSED, message = message))
        assertEquals("Put the light on the telescope first.", startMessage(atLight, TestWords))
        // A pause of yours during the flats comes with no sentence.
        val paused = night.copy(session = DesktopSession(SessionPhase.PAUSED))
        assertEquals("Put the light on the telescope first.", startMessage(paused, TestWords))
        assertEquals("The telescope will move.", startMessage(night.copy(currentId = "1"), TestWords))
        // Over, but not all done.
        val over = night.copy(run = RunState.FINISHED, observations = listOf(first.copy(taken = 30)), currentId = null)
        assertEquals("Finished", nightState(over, TestWords))
        assertEquals("All done", nightState(over.copy(darks = darks.copy(taken = 80)), TestWords))
        // A plan of darks only: the start parks the telescope first.
        val onlyDarks = NightPlan(RunState.READY, emptyList(), null, darks = darks)
        assertEquals("Not started", nightState(onlyDarks, TestWords))
        assertEquals("The telescope will move.", startMessage(onlyDarks, TestWords))
    }

    /** The end of a night says what was left out, once, and that a start tries it again. */
    @Test
    fun over() {
        val leftOut = second.copy(isLeftOut = true, chip = TargetChip("alignment_failed", "Alignment failure", "warning"))
        val session = DesktopSession(SessionPhase.DONE, message = "M 42 could not be aligned and was left out.")
        val done = first.copy(taken = 30)
        val night = NightPlan(RunState.FINISHED, listOf(done, leftOut), null, session = session)
        assertEquals("Finished, 1 left out", nightState(night, TestWords))
        assertEquals(0, secondsLeft(night))
        assertNull(nightMessage(night))
        assertEquals("Tries M 42 again. The telescope will move.", startMessage(night, TestWords))
        // The Sun is named once: here, when the question is about the filters.
        val byDay = night.copy(session = session.copy(startChecks = StartChecks(isInDaylight = true, needsSolarFilter = true)))
        assertEquals("The Sun is up. Tries M 42 again. The telescope will move.", startMessage(byDay, TestWords))
        // One that the user ended is not tried again.
        val skipped = night.copy(observations = listOf(done, leftOut.copy(chip = TargetChip("skipped", "Skipped", "neutral"))))
        assertEquals("The telescope will move.", startMessage(skipped, TestWords))
        assertEquals("Finished, 1 skipped", nightState(skipped, TestWords))
        // Nor is one that would end the same way. It still counts as left out.
        for (code in listOf("no_filter", "too_low", "no_position")) {
            val lasting = night.copy(observations = listOf(done, leftOut.copy(chip = TargetChip(code, code, "warning"))))
            assertEquals("The telescope will move.", startMessage(lasting, TestWords))
            assertEquals("Finished, 1 left out", nightState(lasting, TestWords))
        }
        val both = night.copy(observations = skipped.observations + leftOut.copy(id = "3"))
        assertEquals("Finished, 1 left out, 1 skipped", nightState(both, TestWords))
        assertEquals("All done", nightState(night.copy(observations = listOf(done)), TestWords))
        assertEquals("Finished", nightState(night.copy(observations = listOf(done, second)), TestWords))
        // Without a reason on the row, or with more to say, the sentence stays.
        val incomplete = TargetChip("incomplete", "Incomplete", "warning")
        val unexplained = night.copy(observations = listOf(done, leftOut.copy(chip = incomplete)))
        assertEquals(session.message, nightMessage(unexplained))
        val more = "The telescope is parked. M 42 was left out."
        assertEquals(more, nightMessage(night.copy(session = session.copy(message = more))))
    }

    /** Times are rough, and rounded up. */
    @Test
    fun times() {
        assertEquals("1 min", roughTime(20, TestWords))
        assertEquals("18 min", roughTime(1_080, TestWords))
        assertEquals("1 h 20 min", roughTime(4_800, TestWords))
    }

    /** Times left are written as on the desktop: to the nearest minute, and in words below one. */
    @Test
    fun timesLeft() {
        assertEquals("under 1 min left", timeLeft(59, TestWords))
        assertEquals("1 min left", timeLeft(89, TestWords))
        assertEquals("2 h left", timeLeft(7_190, TestWords))
        assertEquals("1 h 20 min", spanOfTime(4_810, TestWords))
        assertEquals("3 min", targetTime(180, taken = 0, isCurrent = false, TestWords))
        assertEquals("3 min left", targetTime(180, taken = 14, isCurrent = false, TestWords))
        assertEquals("3 min left", targetTime(180, taken = 0, isCurrent = true, TestWords))
    }

    /** The whole night: only what is missing counts, and the desktop's own number when it sends one. */
    @Test
    fun wholeNight() {
        val done = first.copy(taken = 30, secondsLeft = 500)
        val night = plan.copy(observations = listOf(done, second.copy(secondsLeft = 600), third.copy(secondsLeft = 300)))
        assertEquals(900, secondsLeft(night))
        assertEquals(1_200, secondsLeft(night.copy(session = DesktopSession(SessionPhase.RUNNING, nightSecondsLeft = 1_200))))
    }

    /** The picture's age, and when a newer one is overdue. */
    @Test
    fun imageAges() {
        val image = LastImage("M 45", "L", 60, 0, ByteArray(0))
        assertEquals("12 s ago", imageAge(image, 12_000, TestWords))
        assertEquals("1 min ago", imageAge(image, 119_000, TestWords))
        assertEquals("2 min ago", imageAge(image, 120_000, TestWords))
        assertEquals("3 days ago", imageAge(image, 3 * 86_400_000L, TestWords))
        assertNull(imageAge(LastImage("M 45", null, null, null, ByteArray(0)), 0, TestWords))
        assertFalse(isImageLate(image, plan, 180_000))
        assertTrue(isImageLate(image, plan, 181_000))
        assertFalse(isImageLate(image, plan.copy(run = RunState.PAUSED), 999_000))
    }

    /** The desktop judges the guiding. The phone does not look at the number. */
    @Test
    fun guiding() {
        val telescope = DesktopTelescope(true, cameraStatus = "Exposing (5s)", guidingRmsArcsec = 17.7)
        assertNull(guidingTone(telescope))
        assertEquals(PartTone.CAUTION, guidingTone(telescope.copy(guidingRmsArcsec = 2.1, isGuidingHigh = true)))
        assertNull(guidingTone(null))
    }

    /** While there is no number, the guider's own state is shown, in the app and in the notification. */
    @Test
    fun guiderAtWork() {
        val telescope = DesktopTelescope(true, guidingState = GuidingState.CALIBRATING)
        assertEquals("Calibrating", desktopReadings(telescope, TestWords)[1].value)
        assertEquals("Lost", desktopReadings(telescope.copy(guidingState = GuidingState.LOST), TestWords)[1].value)
        assertEquals("\u2014", desktopReadings(DesktopTelescope(true), TestWords)[1].value)
        val status = MonitorStatus(MonitorLink.CONNECTED, MonitorMessage(telescope, emptyList()))
        assertEquals("Calibrating", monitorContent(status, TestWords) { "4:18" }.columns.last().value)
    }

    /** A night runs from noon to noon. A picture without a date is not taken for tonight's. */
    @Test
    fun tonight() {
        val zone = ZoneId.of("America/Denver")
        fun at(text: String) = LocalDateTime.parse(text).atZone(zone).toInstant().toEpochMilli()
        fun image(takenAt: Long?) = LastImage("M 45", "L", 60, takenAt, ByteArray(0))
        val afterMidnight = at("2026-12-24T01:30:00")
        assertTrue(isFromTonight(image(at("2026-12-23T22:00:00")), null, afterMidnight, zone))
        assertFalse(isFromTonight(image(at("2026-12-23T03:00:00")), null, afterMidnight, zone))
        assertFalse(isFromTonight(image(at("2026-12-24T03:00:00")), null, at("2026-12-24T13:00:00"), zone))
        assertFalse(isFromTonight(image(null), null, afterMidnight, zone))
        // A telescope far away has another noon, and the desktop knows it.
        val starts = at("2026-12-23T21:00:00")
        assertTrue(isFromTonight(image(at("2026-12-24T11:00:00")), starts, at("2026-12-24T13:00:00"), zone))
        assertFalse(isFromTonight(image(at("2026-12-23T20:00:00")), starts, at("2026-12-23T22:00:00"), zone))
        assertFalse(isFromTonight(image(null), starts, afterMidnight, zone))
    }

    /** Rows are listed while they are not done, and only when there is more than one. */
    @Test
    fun rows() {
        val long = ExposureRow("L", 300.0, taken = 2, planned = 10, secondsLeft = 2_500)
        val short = ExposureRow(null, 0.5, taken = 10, planned = 10, secondsLeft = 0)
        assertEquals(listOf(long), rowsToShow(first.copy(rows = listOf(long, short))))
        assertEquals(emptyList<ExposureRow>(), rowsToShow(first.copy(rows = listOf(long))))
        assertEquals("L 300 s", exposureName(long, TestWords))
        assertEquals("0.5 s", exposureName(short, TestWords))
    }
}
