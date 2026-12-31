// Purpose: Check how tonight's plan and the last picture are read from the desktop's answers.
package org.astrometrics.remote.desktop

import org.astrometrics.remote.desktop.wire.DarkRow
import org.astrometrics.remote.desktop.wire.NightEvent
import org.astrometrics.remote.desktop.wire.Observation
import org.astrometrics.remote.desktop.wire.ObservationChip
import org.astrometrics.remote.desktop.wire.ObservationSchedule
import org.astrometrics.remote.desktop.wire.RemainingTime
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The session in its type. */
private fun session(fields: String): DesktopSession = readSession(wireJson.decodeFromString(sessionJson(fields)))

/** Tests for [readNight] and [readLastImage]. */
class DesktopNightTest {
    /** The plan of these observations, with a session in this state. */
    private fun night(vararg observations: Observation, phase: SessionPhase = SessionPhase.IDLE) = readNight(
        schedule(*observations),
        DesktopSession(phase, "M 42", areControlsLocked = phase == SessionPhase.RUNNING),
    )

    private val done = observation("1", "M 45", "complete", 1.0)
    private val begun = observation("2", "M 42", "running", 0.3)
    private val waiting = observation("3", "M 1", "planned")

    /** Pictures of the sky are counted, and the one being taken is the current one. */
    @Test
    fun running() {
        val plan = night(done, waiting, begun, phase = SessionPhase.RUNNING)!!
        assertEquals(RunState.RUNNING, plan.run)
        assertEquals("2", plan.currentId)
        val rows = listOf(ExposureRow("L", 60.0, 3, 10, 420))
        val expected = PlannedObservation("2", "M 42", taken = 3, planned = 10, secondsLeft = 420, rows = rows, exposureSeconds = 600)
        assertEquals(expected, plan.current)
        assertEquals(true, plan.observations.first().isDone)
    }

    /** Without a run, the pictures tell how the night stands. */
    @Test
    fun notRunning() {
        assertEquals(RunState.READY, night(waiting)?.run)
        assertEquals(RunState.STOPPED, night(done, waiting)?.run)
        assertEquals("3", night(done, waiting)?.currentId)
        val over = night(done)!!
        assertEquals(RunState.FINISHED, over.run)
        assertNull(over.currentId)
        assertNull(night())
        assertNull(readNight(null, DesktopSession(SessionPhase.IDLE)))
    }

    /** The session says how the night stands. A target that is not in the plan comes first. */
    @Test
    fun withSession() {
        fun read(told: String, vararg observations: Observation) = readNight(schedule(*observations), session(told))
        val moving = """{"state":"running","target_id":"M 1","target_name":"M 1","step":"moving","step_label":"Moving","controls_locked":true}"""
        assertEquals("Moving", session(moving).stepLabel)
        val plan = read(moving, done, begun, waiting)!!
        assertEquals("3", plan.currentId)
        val other = """{"state":"running","target_id":"M 15","step":"imaging","controls_locked":true,"remaining_s":420.0,
            "exposure":{"filter":"L","exposure_s":60.0,"frames_taken":3,"frames_planned":10}}"""
        assertEquals(PlannedObservation("session", "M 15", 3, 10, 420), read(other)?.current)
        assertEquals(listOf("M 15", "M 1"), read(other, waiting)?.observations?.map { it.targetName })
        // Gone on without it. After a stop, the same chip means that it is gone on with.
        fun givenUp(chip: ObservationChip) = observation("4", "M 52", "incomplete").copy(chip = chip)
        val leftOut = givenUp(chip("incomplete", "Incomplete", "warning"))
        val without = read(moving, leftOut, waiting)!!
        assertEquals(listOf(true, false), without.observations.map { it.isLeftOut })
        assertEquals(false, without.observations.first().isExplained)
        val explained = givenUp(chip("alignment_failed", "Alignment failure", "warning"))
        // While it parks the session has no target. The one left out keeps its chip.
        val parking = read("""{"state":"running","step":"parking","controls_locked":true}""", done, explained)!!
        assertNull(parking.currentId)
        assertEquals("Alignment failure", parking.observations.last().chip?.label)
        assertEquals(true, parking.observations.last().isExplained)
        val between = read("""{"state":"running","step":"waiting","controls_locked":true}""", explained, waiting)!!
        assertEquals("3", between.currentId)
        assertEquals(true, between.observations.first().isLeftOut)
        val over = read("""{"state":"done","can":{"start":true},"controls_locked":false}""", done, explained)!!
        assertEquals(RunState.FINISHED, over.run)
        assertNull(over.currentId)
        assertEquals(true, over.observations.last().isExplained)
        val stopped = read("""{"state":"idle","controls_locked":false}""", leftOut, waiting)!!
        assertEquals(false, stopped.observations.first().isLeftOut)
        assertEquals("4", stopped.currentId)
        // One that was skipped is not gone on with, and keeps the desktop's word for it.
        val skipped = givenUp(chip("skipped", "Skipped", "neutral"))
        val stoppedAfterSkip = read("""{"state":"idle","controls_locked":false}""", skipped, waiting)!!
        assertEquals(true, stoppedAfterSkip.observations.first().isSkipped)
        assertEquals("3", stoppedAfterSkip.currentId)
        val idle = """{"state":"idle","can":{"start":true,"park":true},"controls_locked":false}"""
        assertEquals(RunState.READY, read(idle, waiting)?.run)
        assertEquals(true, read(idle, waiting)?.can?.start)
        assertEquals(RunState.STOPPED, read(idle, done, waiting)?.run)
        assertNull(read(idle))
        assertEquals(StartChecks(), read(idle, waiting)?.session?.startChecks)
        val byDay = """{"state":"idle","can":{"start":true},"start_needs_daylight":true,"start_needs_solar_filter":true,
            "start_near_sun":["Sun"]}"""
        assertEquals(StartChecks(isInDaylight = true, needsSolarFilter = true), read(byDay, waiting)?.session?.startChecks)
        val told = """{"state":"running","controls_locked":true,"night_left_s":900}"""
        val night = read(told, waiting)?.session
        assertEquals(900, night?.nightSecondsLeft)
        assertEquals(RunState.RUNNING, read("""{"state":"new word","controls_locked":true}""", waiting)?.run)
    }

    /** Dark frames of a plan are no pictures of the target, and their time is not the target's. */
    @Test
    fun darks() {
        val plan = waiting.plan.copy(exposures = listOf(row("LIGHT", 300.0, 4), row("DARK", 300.0, 4)), exposureS = 2400.0)
        val rows = listOf(left(300.0, 1, 4, 1_000.0, "None"), left(300.0, 0, 4, 900.0, "None"))
        val entry = waiting.copy(
            chip = chip("calibration_missing", "No L flats", "warning"),
            lightFrames = 4,
            lightFramesTaken = 1,
            lightLeftS = 1_000.0,
            plan = plan,
            remaining = RemainingTime(1_900.0, rows),
        )
        val target = night(entry)!!.observations.single()
        assertEquals(1, target.taken)
        assertEquals(4, target.planned)
        assertEquals(1_000, target.secondsLeft)
        assertEquals(1_200, target.exposureSeconds)
        assertEquals(listOf(ExposureRow(null, 300.0, 1, 4, 1_000)), target.rows)
        assertEquals("No L flats", target.chip?.label)
    }

    /** A target can be in the plan more than once. The one that is taken now is the current one. */
    @Test
    fun repeatedTarget() {
        val told = """{"state":"running","target_id":"M 57","step":"imaging","controls_locked":true}"""
        fun read(vararg events: NightEvent) = readNight(
            schedule(
                observation("a", "M 57", "incomplete"),
                observation("b", "M 57", "planned"),
                observation("c", "M 57", "planned"),
            ).copy(nightEvents = events.toList()),
            session(told),
        )!!
        assertEquals("c", read(nightEvent("target", "running", 0, 1, "c")).currentId)
        // Without that it is not the one that was left out.
        assertEquals("b", read().currentId)
    }

    /** The darks of all targets come last, on their own. The session names them as its target when their turn comes. */
    @Test
    fun nightDarks() {
        fun read(told: String, darks: List<DarkRow>) =
            readNight(schedule(done).copy(nightDarks = darks), session(told))!!
        val rows = listOf(darkRow(300.0, 20, 5), darkRow(600.0, 10, 0))
        val waiting = read("""{"state":"paused","target_name":"Calibration","controls_locked":true}""", rows)
        assertEquals(true, waiting.isAtDarks)
        assertEquals(5, waiting.current?.taken)
        assertEquals(30, waiting.current?.planned)
        assertEquals(10_500, waiting.current?.secondsLeft)
        // The session counts them first, and only those it still had to take.
        val taking = read(
            """{"state":"running","target_name":"Calibration","step":"imaging","controls_locked":true,
            "exposure":{"filter":"Dark","exposure_s":300.0,"frames_taken":2,"frames_planned":15}}""",
            rows,
        )
        assertEquals(7, taking.current?.taken)
        assertEquals(9_900, taking.current?.secondsLeft)
        // While they are prepared the session may still name the last target. It gets no second card.
        val preparing = read("""{"state":"running","target_id":"M 45","step":"waiting","controls_locked":true}""", rows)
        assertEquals(true, preparing.isAtDarks)
        assertEquals(listOf("1"), preparing.observations.map { it.id })
        // They are no target of the night, so they are not listed or counted as one.
        assertEquals(listOf("1"), waiting.observations.map { it.id })
        val before = read("""{"state":"idle","controls_locked":false}""", rows)
        assertEquals(false, before.isAtDarks)
        assertEquals(RunState.STOPPED, before.run)
        assertEquals(RunState.FINISHED, read("""{"state":"idle"}""", listOf(darkRow(300.0, 2, 2))).run)
        assertEquals(30, before.darks?.planned)
        assertNull(read("""{"state":"idle"}""", emptyList()).darks)
    }

    /** Flats and bias frames have no exposure of their own, and are found by their type and filter. */
    @Test
    fun nightCalibration() {
        val rows = listOf(
            darkRow(null, 30, 0, "FLAT", "Luminance"),
            darkRow(null, 30, 0, "FLAT", "Star Analyzer 200"),
            darkRow(300.0, 20, 0),
            darkRow(null, 30, 0, "BIAS"),
        )
        fun taking(name: String) = readNight(
            schedule(done).copy(nightDarks = rows),
            session(
                """{"state":"running","target_name":"Calibration","step":"imaging","controls_locked":true,
                "exposure":{"filter":"$name","exposure_s":0.5,"frames_taken":4,"frames_planned":30}}""",
            ),
        )!!.darks!!.rows.map { it.taken }
        val read = readNight(schedule(done).copy(nightDarks = rows), session("""{"state":"idle"}"""))!!.darks!!
        assertEquals(listOf("L", "SPEC", null, null), read.rows.map { it.filterName })
        assertEquals(listOf("flat", "flat", "dark", "bias"), read.rows.map { it.kind })
        assertEquals(6_000, read.secondsLeft)
        assertEquals(listOf(0, 4, 0, 0), taking("Flat SPEC"))
        assertEquals(listOf(0, 0, 0, 4), taking("Bias"))
    }

    /**
     * After the darks, with a target added meanwhile, the session waits for the cover to come off. That target is the
     * current one again, so a Resume asks about it and not about the cover.
     */
    @Test
    fun uncoverAfterTheDarks() {
        val told = """{"state":"paused","step":"waiting","message":"Uncover the telescope, then press Resume.",
            "controls_locked":true}"""
        val taken = listOf(darkRow(300.0, 20, 20))
        val plan = readNight(schedule(done, waiting).copy(nightDarks = taken), session(told))!!
        assertEquals(RunState.PAUSED, plan.run)
        assertEquals("3", plan.currentId)
        assertEquals(false, plan.isAtDarks)
        assertEquals("Uncover the telescope, then press Resume.", plan.session?.message)
    }

    /** A gap and a setup belong to the target after them, whose own time is then only that of the pictures. */
    @Test
    fun events() {
        fun tonight(vararg events: NightEvent) = schedule(begun, waiting).copy(nightEvents = events.toList())
        fun read(result: ObservationSchedule) = readNight(result, DesktopSession(SessionPhase.IDLE))!!.observations
        val told = tonight(
            nightEvent("setup", "done", 0, 1, "2"),
            nightEvent("target", "done", 1, 2, "2"),
            nightEvent("gap", "running", 2, 4, null),
            nightEvent("setup", "running", 4, 5, "3"),
            nightEvent("target", "next", 5, 9, "3").copy(meridianFlipUtc = "1970-01-01T00:07:00Z"),
            nightEvent("darks", "next", 9, 9, null),
        )
        val (before, target) = read(told)
        // What is over is left out.
        assertNull(before.setup)
        assertNull(before.gapMinutes)
        assertEquals(TargetSetup(EventState.RUNNING, 60, 240_000, 300_000, "Moving"), target.setup)
        assertEquals(2, target.gapMinutes)
        assertEquals(true, target.isInGap)
        assertEquals(300_000L, target.expectedStartMillis)
        assertEquals(540_000L, target.expectedEndMillis)
        assertEquals(420_000L, target.flipMillis)
        assertNull(before.flipMillis)
        // One that is interrupted has two parts: its time is all of it, and before it stands the next setup.
        fun parted(first: String) = read(
            tonight(
                nightEvent("setup", first, 0, 1, "2"),
                nightEvent("target", first, 1, 2, "2"),
                nightEvent("setup", "next", 2, 3, "3"),
                nightEvent("target", "next", 3, 4, "3"),
                nightEvent("setup", "next", 4, 6, "2"),
                nightEvent("target", "next", 6, 9, "2"),
            ),
        ).first()
        assertEquals(TargetSetup(EventState.NEXT, 60, 0, 60_000), parted("next").setup)
        assertEquals(60_000L to 540_000L, parted("next").let { it.expectedStartMillis to it.expectedEndMillis })
        assertEquals(TargetSetup(EventState.NEXT, 120, 240_000, 360_000), parted("done").setup)
        assertEquals(60_000L to 540_000L, parted("done").let { it.expectedStartMillis to it.expectedEndMillis })
        // The darkness left after the last target is about the whole night. A kind that is not known changes nothing.
        val dark = tonight(nightEvent("moon", "next", 1, 2, null), nightEvent("dark", "next", 5, 9, null))
        val night = readNight(dark, DesktopSession(SessionPhase.IDLE))!!
        assertEquals(DarknessLeft(240, 300_000, 540_000), night.darknessLeft)
        assertNull(readNight(told, DesktopSession(SessionPhase.IDLE))!!.darknessLeft)
        // In another order the desktop has to work it out again.
        val moved = read(inOrder(told, listOf("3", "2"))).first()
        assertNull(moved.setup)
        assertNull(moved.gapMinutes)
        assertNull(moved.flipMillis)
    }

    /** The times of the night and of its observations. */
    @Test
    fun times() {
        fun tonight(entry: Observation) = schedule(entry).copy(darkStartsUtc = "1970-01-01T00:00:09Z")
        fun read(entry: Observation) = readNight(tonight(entry), DesktopSession(SessionPhase.IDLE))!!
        val timed = waiting.copy(expectedStartUtc = "1970-01-01T00:00:01Z", expectedEndUtc = "1970-01-01T01:00:02+01:00")
        val told = read(timed)
        val target = told.observations.single()
        assertEquals(1_000L, target.expectedStartMillis)
        assertEquals(2_000L, target.expectedEndMillis)
        assertEquals(NightHours(null, 9_000, null, null), told.hours)
        assertNull(read(waiting.copy(expectedStartUtc = "soon")).observations.single().expectedStartMillis)
        // In another order the times are wrong until the desktop has worked them out again.
        val moved = readNight(inOrder(tonight(timed), listOf("3")), DesktopSession(SessionPhase.IDLE))
        assertEquals(target.copy(expectedStartMillis = null, expectedEndMillis = null), moved?.observations?.single())
    }

    /** The desktop's chip comes with its words, its color and its time. */
    @Test
    fun chip() {
        fun entry(chip: ObservationChip) = waiting.copy(chip = chip)
        fun chipOf(chip: ObservationChip) = night(entry(chip))!!.observations.single().chip
        val red = chip("interrupts", "Interrupts M 42", "error")
        assertEquals(TargetChip("interrupts", "Interrupts M 42", "error"), chipOf(red))
        val sets = chip("sets", "Sets at", "warning", "1970-01-01T00:00:03Z")
        assertEquals(TargetChip("sets", "Sets at", "warning", 3_000), chipOf(sets))
        // In another order a chip about the place is wrong until the desktop has worked it out again.
        fun moved(chip: ObservationChip) = inOrder(schedule(entry(chip)), listOf("3")).observations.single().chip
        assertNull(moved(red))
        assertEquals("No darks", moved(chip("calibration_missing", "No darks", "warning"))?.label)
    }

    /** The desktop tells what is left by row. Null then says that nothing is left. */
    @Test
    fun remaining() {
        // Both rows are pictures of the sky here.
        val plan = begun.plan.copy(exposures = listOf(row("Light", 60.0, 10), row("Light", 60.0, 5)))
        fun entry(remaining: RemainingTime?) = begun.copy(plan = plan, remaining = remaining)
        val told = entry(RemainingTime(412.4, listOf(left(30.0, 4, 10, 212.4), left(60.0, 3, 2, 0.0, filter = ""))))
        val current = night(told, phase = SessionPhase.RUNNING)!!.current!!
        assertEquals(ExposureRow("L", 30.0, 4, 10, 212), current.rows.first())
        assertNull(current.rows.last().filterName)
        val ended = night(entry(null))!!
        assertEquals(RunState.FINISHED, ended.run)
        // Ended early: done with the 3 pictures it has, not with all 10.
        assertEquals(3, ended.observations.single().taken)
        assertEquals(true, ended.observations.single().isDone)
        assertEquals(0, ended.observations.single().secondsLeft)
    }

    /** The desktop's own numbers of the pictures of the sky count, and not a sum of the phone. */
    @Test
    fun lightNumbers() {
        val told = begun.copy(
            status = "planned",
            captured = null,
            lightFrames = 12,
            lightFramesTaken = 5,
            lightLeftS = 431.6,
            plan = begun.plan.copy(exposures = emptyList(), exposureS = 720.0),
            remaining = RemainingTime(431.6, emptyList()),
        )
        val expected = PlannedObservation("2", "M 42", 5, 12, 432, exposureSeconds = 720)
        assertEquals(expected, night(told)!!.observations.single())
    }

    /** The facts of a picture come from the header of its file. */
    @Test
    fun lastImage() {
        fun card(key: String, value: String) = mapOf("key" to key, "value" to value, "comment" to "")
        fun read(id: String, data: String, headers: List<Map<String, String>> = emptyList()) =
            readLastImage(viewerImage(data, headers, id))
        val image = read(
            "folder",
            "AQID",
            listOf(
                card("OBJECT", "M 45"),
                card("FILTER", "Luminance"),
                card("EXPTIME", "60.0"),
                card("DATE-OBS", "2026-01-18T04:30:58.287000"),
            ),
        )!!
        assertEquals("M 45", image.targetName)
        assertEquals("Luminance", image.filterName)
        assertEquals(60, image.exposureSeconds)
        assertEquals(1_768_710_718_287L, image.takenAtMillis)
        assertArrayEquals(byteArrayOf(1, 2, 3), image.picture)
        assertNull(read("M 1", "???"))
        val bare = read("M 1", "AQID")
        assertEquals("M 1", bare?.targetName)
        assertNull(bare?.takenAtMillis)
    }
}
