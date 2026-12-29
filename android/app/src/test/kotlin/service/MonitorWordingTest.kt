// Purpose: Check the words of the desktop notification and of the telescope notification.
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.DesktopJob
import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.DesktopStop
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.ExposureRow
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorMessage
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.SessionPhase
import org.astrometrics.remote.desktop.SessionStep
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for [monitorContent] and the telescope notification content. */
class MonitorWordingTest {
    private val telescope = DesktopTelescope(
        isConnected = true,
        tracking = "Tracking",
        targetName = "M 57",
        altitudeDegrees = 41.6,
        azimuthDegrees = 180.2,
        filterName = "L",
    )
    private val job = DesktopJob("1", "stacking", "M 57", "running", progressCurrent = 72, progressTotal = 100)
    private val off = DesktopTelescope(isConnected = false)

    /** A connected status with this report. */
    private fun status(telescope: DesktopTelescope, vararg jobs: DesktopJob) = MonitorStatus(
        link = MonitorLink.CONNECTED,
        message = MonitorMessage(telescope, jobs.toList()),
        heardAtMillis = 125_000,
    )

    /** The notification for a status. */
    private fun content(status: MonitorStatus) = monitorContent(status, TestWords) { "4:18" }

    /** A tracking telescope with a running job. */
    @Test
    fun trackingWithJob() {
        val content = content(status(telescope, job))
        assertEquals("● Tracking\u2003TARGET M 57\u2003FILTER L", content.title.plainText())
        assertEquals("Stacking M 57, 72%", content.text.plainText())
        assertEquals(
            "Tracking M 57. Stacking M 57, 72%. Filter L",
            content.spoken,
        )
        assertEquals("M 57", content.chip)
        assertEquals(72, content.progressPercent)
        assertEquals(120_000L, content.heardAtMillis)
        assertTrue(content.isWorthShowing)
        assertFalse(content.isAlert)
    }

    /** The run taking this target's pictures shows only its progress, beside the target. */
    @Test
    fun captureProgressInTitle() {
        val capture = DesktopJob("2", "Capture", "L", "running", progressCurrent = 1, progressTotal = 4)
        val content = content(status(telescope, capture))
        assertEquals("● Tracking\u2003TARGET M 57  25%\u2003FILTER L", content.title.plainText())
        assertEquals("", content.text.plainText())
    }

    /** While a session runs, its target is the one named, also on the way there. */
    @Test
    fun sessionTarget() {
        val session = DesktopSession(SessionPhase.RUNNING, "M 81", "Bode's Galaxy", areControlsLocked = true)
        val moving = status(telescope.copy(tracking = "Slewing"))
        val content = content(moving.copy(message = moving.message?.copy(session = session)))
        assertEquals("● Slewing\u2003TARGET Bode's Galaxy\u2003FILTER L", content.title.plainText())
        assertEquals("M 81", content.chip)
        // The session's own pictures count, and not the job of one of its steps.
        val step = DesktopJob("9", "Capture", null, "running", progressCurrent = 1, progressTotal = 4)
        val row = ExposureRow("L", 60.0, taken = 4, planned = 8, secondsLeft = 0)
        val imaging = status(telescope, step)
        val counted = content(imaging.copy(message = imaging.message?.copy(session = session.copy(exposure = row))))
        assertEquals("● Tracking\u2003TARGET Bode's Galaxy  50%\u2003FILTER L", counted.title.plainText())
        val aligning = status(telescope).let { it.copy(message = it.message?.copy(session = session.copy(step = SessionStep.ALIGNING, stepLabel = "Aligning"))) }
        assertEquals("● Aligning\u2003TARGET Bode's Galaxy\u2003FILTER L", content(aligning).title.plainText())
        val over = session.copy(phase = SessionPhase.DONE, areControlsLocked = false)
        val after = content(status(telescope).let { it.copy(message = it.message?.copy(session = over)) })
        assertEquals("● Tracking\u2003TARGET M 57\u2003FILTER L", after.title.plainText())
    }

    /** Two columns: the camera and the guiding. The filter is in the title. An exposure counts down. */
    @Test
    fun readingsInColumns() {
        val exposing = telescope.copy(cameraStatus = "Exposing (57s)", guidingRmsArcsec = 0.114)
        val counting = monitorContent(status(exposing), TestWords, 182_000L) { "4:18" }
        assertEquals(listOf("EXPOSING", "GUIDE"), counting.columns.map { it.label })
        assertEquals(listOf("Exposing", "0.11\u2033"), counting.columns.map { it.value })
        assertEquals(182_000L, counting.exposureEndsAtMillis)
        val downloading = content(status(telescope.copy(cameraStatus = "Downloading")))
        val readout = ReadingColumn("EXPOSING", "Reading out", PartTone.ACTIVE, isTimer = true)
        assertEquals(readout, downloading.columns.first())
        val idle = content(status(telescope.copy(cameraStatus = "Idle")))
        assertEquals(listOf("Idle", "\u2014"), idle.columns.map { it.value })
        assertTrue(content(status(off)).columns.isEmpty())
    }

    /** With the telescope off and nothing running, the notification is plain. */
    @Test
    fun telescopeOff() {
        val content = content(status(off))
        assertEquals("● Telescope not connected", content.title.plainText())
        assertNull(content.chip)
        assertFalse(content.isWorthShowing)
        assertTrue(content(status(off, job)).isWorthShowing)
    }

    /** A connected telescope that is not tracking has no color, and a job's progress has the chip. */
    @Test
    fun idleTelescope() {
        val content = content(status(telescope.copy(tracking = "Idle"), job))
        assertEquals("● Idle\u2003FILTER L", content.title.plainText())
        assertNull(content.title.first().tone)
        assertEquals("72%", content.chip)
        assertTrue(content.isWorthShowing)
    }

    /** A stop is red, shown on the lock screen and sent at once. */
    @Test
    fun stopped() {
        val before = content(status(telescope))
        val stopped = content(status(off.copy(targetName = "M 57", stop = DesktopStop("telescope_lost", 5))))
        assertEquals("● Stopped\u2003TARGET M 57", stopped.title.plainText())
        assertEquals("Lost the telescope at 4:18", stopped.text.plainText())
        assertEquals(PartTone.BAD, stopped.title.first().tone)
        assertEquals("Stopped", stopped.chip)
        assertTrue(stopped.isWorthShowing)
        assertTrue(stopped.isAlert)
        assertTrue(isUrgentChange(before, stopped))
        assertFalse(isUrgentChange(stopped, stopped.copy(spoken = "changed")))
    }

    /** A desktop lost while something was going on is worth showing, and says so at once. */
    @Test
    fun lostWhileBusy() {
        val connected = status(telescope, job)
        val lost = content(connected.copy(link = MonitorLink.RETRYING))
        assertEquals("● Disconnected", lost.title.plainText())
        assertEquals("Last heard at 4:18", lost.text.plainText())
        assertEquals("Offline", lost.chip)
        assertNull(lost.progressPercent)
        assertTrue(lost.isWorthShowing)
        assertTrue(lost.isAlert)
        assertTrue(isUrgentChange(content(connected), lost))
        assertFalse(isUrgentChange(content(connected), content(connected).copy(progressPercent = 73)))
        val idle = telescope.copy(tracking = "Idle")
        assertTrue(content(status(idle, job).copy(link = MonitorLink.RETRYING)).isWorthShowing)
    }

    /** A desktop lost while nothing was going on stays the small line. */
    @Test
    fun lostWhileIdle() {
        val idle = status(telescope.copy(tracking = "Idle")).copy(link = MonitorLink.RETRYING)
        assertFalse(content(idle).isWorthShowing)
        assertFalse(content(MonitorStatus(link = MonitorLink.RETRYING)).isWorthShowing)
        val refused = content(idle.copy(link = MonitorLink.KEY_REFUSED))
        assertEquals("● Key refused", refused.title.plainText())
        assertEquals("Open the app and scan the code again.", refused.text.plainText())
    }

    /** Checking a quiet link keeps the last values up. */
    @Test
    fun checkingKeepsValues() {
        val connected = status(telescope)
        val checking = content(connected.copy(link = MonitorLink.CONNECTING))
        assertEquals(content(connected), checking)
        val first = content(MonitorStatus(link = MonitorLink.CONNECTING))
        assertEquals("● Connecting", first.title.plainText())
    }

    /** The word "Unknown" from the desktop is never shown. */
    @Test
    fun unknownIsNeverShown() {
        val unknown = DesktopTelescope(
            isConnected = true,
            tracking = "Unknown",
            targetName = "Unknown",
            filterName = "Unknown",
        )
        val content = content(status(unknown))
        assertEquals("● Connected", content.title.plainText())
        assertEquals("", content.text.plainText())
    }

    /** Tracking without a known target says only that. */
    @Test
    fun trackingWithoutTarget() {
        val content = content(status(telescope.copy(targetName = null), job))
        assertEquals("Tracking", content.chip)
        assertEquals("● Tracking\u2003FILTER L", content.title.plainText())
    }

    /** A job with no step count shows its status. */
    @Test
    fun jobWords() {
        val queued = DesktopJob("2", "plate_solving", null, "queued")
        assertEquals("Plate solving, Queued", jobSummary(queued, TestWords))
    }

    /** The telescope notification hurries only for a lost link or an ended move. */
    @Test
    fun telescopeUrgency() {
        val moving = MountContent("Backyard", StatusWording.MOVING)
        val ready = moving.copy(wording = StatusWording.CONNECTED)
        assertTrue(isUrgentChange(moving, ready))
        assertTrue(isUrgentChange(ready, ready.copy(wording = StatusWording.RETRYING)))
        assertFalse(isUrgentChange(ready, moving))
        assertEquals("Moving", TestWords.text(moving.wording.textResource))
        assertEquals("Motors off", TestWords.text(StatusWording.MOTORS_OFF.textResource))
        assertEquals("Trying again", TestWords.text(StatusWording.RETRYING.textResource))
    }

    /** The telescope notification shows a dot and the state in the app's colors. */
    @Test
    fun telescopeStateLine() {
        val parts = mountStateParts(StatusWording.MOVING, TestWords)
        assertEquals("● Moving", parts.plainText())
        assertNull(parts.first().tone)
        assertEquals(PartTone.GOOD, partTone(StatusWording.CONNECTED))
        assertNull(partTone(StatusWording.DISCONNECTED))
        assertEquals(PartTone.CAUTION, partTone(StatusWording.RETRYING))
    }
}
