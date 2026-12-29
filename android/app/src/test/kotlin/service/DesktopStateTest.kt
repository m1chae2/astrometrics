// Purpose: Check the states, their words and colors, and the readings.
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.DesktopStop
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorMessage
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.SessionPhase
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Tests for [desktopState], [desktopReadings] and [mountReadings]. */
class DesktopStateTest {
    private val telescope = DesktopTelescope(
        isConnected = true,
        tracking = "Tracking",
        targetName = "M 13",
        altitudeDegrees = 30.0,
        azimuthDegrees = 280.0,
    )

    /** The state for a report with this telescope. */
    private fun state(telescope: DesktopTelescope, link: MonitorLink = MonitorLink.CONNECTED) = desktopState(
        MonitorStatus(link, MonitorMessage(telescope, emptyList()), 125_000),
        TestWords,
    ) { "4:18" }

    /** Tracking is green, names the target and needs no sentence. */
    @Test
    fun tracking() {
        val state = state(telescope)
        assertEquals("Tracking", state.word)
        assertEquals(PartTone.GOOD, state.tone)
        assertEquals("M 13", state.target)
        assertNull(state.sentence)
        assertEquals("M 13", state.chip)
    }

    /** After a night that ended well, a telescope that is not connected is no fault. */
    @Test
    fun nightOver() {
        fun word(session: DesktopSession, telescope: DesktopTelescope = DesktopTelescope(isConnected = false)) = desktopState(
            MonitorStatus(MonitorLink.CONNECTED, MonitorMessage(telescope, emptyList(), session = session), 125_000),
            TestWords,
        ) { "4:18" }.word
        val done = DesktopSession(SessionPhase.DONE)
        assertEquals("Finished", word(done))
        assertEquals("Telescope not connected", word(done.copy(isFailed = true)))
        assertEquals("Telescope not connected", word(DesktopSession(SessionPhase.IDLE)))
        assertEquals("Parked", word(done, telescope.copy(tracking = "Parked")))
    }

    /** Idle, parked, moving and a telescope that is not connected have no color and no chip. */
    @Test
    fun quietStates() {
        val states = listOf(
            telescope.copy(tracking = "Idle") to "Idle",
            telescope.copy(tracking = "Parked") to "Parked",
            telescope.copy(tracking = "Not Tracking") to "Not tracking",
            telescope.copy(tracking = "Unknown") to "Connected",
            DesktopTelescope(isConnected = false) to "Telescope not connected",
        )
        for ((shown, word) in states) {
            val state = state(shown)
            assertEquals(word, state.word)
            assertNull(state.tone)
            assertNull(state.chip)
            assertNull(state.sentence)
        }
    }

    /** Only a stop of a known kind is red, also when the telescope is gone. */
    @Test
    fun stopped() {
        val ended = state(telescope.copy(tracking = "Idle", stop = DesktopStop("tracking_ended", 5)))
        assertEquals("Stopped", ended.word)
        assertEquals(PartTone.BAD, ended.tone)
        assertEquals("Stopped tracking at 4:18", ended.sentence)
        assertEquals("Stopped", ended.chip)
        val lost = state(DesktopTelescope(isConnected = false, stop = DesktopStop("telescope_lost", 5)))
        assertEquals("Lost the telescope at 4:18", lost.sentence)
        assertEquals("Stopped tracking", state(telescope.copy(stop = DesktopStop("tracking_ended"))).sentence)
        assertEquals("Tracking", state(telescope.copy(stop = DesktopStop("meteor", 5))).word)
    }

    /** A lost link is amber, keeps the old target and says when it was last heard. */
    @Test
    fun unreachable() {
        val state = state(telescope, MonitorLink.RETRYING)
        assertEquals("Disconnected", state.word)
        assertEquals(PartTone.CAUTION, state.tone)
        assertEquals("Last heard at 4:18", state.sentence)
        assertEquals("M 13", state.target)
        assertEquals("Offline", state.chip)
        assertEquals(true, state.isOld)
        val never = desktopState(MonitorStatus(MonitorLink.RETRYING), TestWords) { "4:18" }
        // Up, but silent: the values are in doubt. It is no lost link, so nothing alerts and the buttons stay.
        val report = MonitorMessage(DesktopTelescope(true, tracking = "Tracking"), emptyList())
        val silent = desktopState(MonitorStatus(MonitorLink.CONNECTED, report, isAnswering = false), TestWords) { "4:18" }
        assertEquals("The desktop does not answer", silent.sentence)
        assertEquals(listOf(true, false, false), listOf(silent.isDoubtful, silent.isOld, silent.isAlert))
        assertEquals("Trying again", never.sentence)
    }

    /** While the reports cannot be read, the values are in doubt and say how old they are. The buttons stay. */
    @Test
    fun unreadable() {
        val report = MonitorMessage(DesktopTelescope(true, tracking = "Tracking"), emptyList())
        val status = MonitorStatus(MonitorLink.CONNECTED, report, heardAtMillis = 5, isReadable = false)
        val state = desktopState(status, TestWords) { "4:18" }
        assertEquals("Last heard at 4:18", state.sentence)
        assertEquals(listOf(true, false, false), listOf(state.isDoubtful, state.isOld, state.isAlert))
        val content = monitorContent(status, TestWords) { "4:18" }
        assertEquals(emptyList<ReadingColumn>(), content.columns)
        assertEquals("Last heard at 4:18", content.text.joinToString("") { it.text })
    }

    /** The large readings, with degrees and minutes and full words for a screen reader. */
    @Test
    fun readings() {
        val readings = desktopReadings(telescope.copy(cameraStatus = "idle", guidingRmsArcsec = 0.128), TestWords)
        assertEquals(listOf("CAM", "GUIDE", "ALT", "AZ"), readings.map { it.label })
        assertEquals(listOf("Idle", "0.13″", "30° 00′", "280° 00′"), readings.map { it.value })
        assertEquals("Altitude 30 degrees", readings[2].spoken)
        assertEquals("Azimuth 280 degrees", readings[3].spoken)
        assertEquals("Camera Idle", readings[0].spoken)
    }

    /** An exposure counts down, rests at zero while it is read out, and is only named when it is old. */
    @Test
    fun exposureCountdown() {
        val exposing = telescope.copy(cameraStatus = "Exposing (83s)")
        val counting = desktopReadings(exposing, TestWords, 83).first()
        assertEquals("EXPOSING", counting.label)
        assertEquals("01:23", counting.value)
        assertEquals("Camera Exposing", counting.spoken)
        assertEquals("00:00", desktopReadings(telescope.copy(cameraStatus = "Downloading"), TestWords, 0).first().value)
        assertEquals("Exposing", desktopReadings(exposing, TestWords, null).first().value)
        assertEquals("CAM", desktopReadings(telescope.copy(cameraStatus = "Idle"), TestWords, 0).first().label)
    }

    /** The outside temperature and the humidity are listed only when there is a sensor for them. */
    @Test
    fun sensors() {
        val readings = desktopReadings(
            telescope.copy(outsideTemperatureCelsius = -4.2, humidityPercent = 61.0),
            TestWords,
        ).drop(4)
        assertEquals(listOf("TEMPERATURE", "HUMIDITY"), readings.map { it.label })
        assertEquals(listOf("-4°C", "61%"), readings.map { it.value })
    }

    /** The change since focus always has a sign. It is yellow from the desktop's limit on, either way. */
    @Test
    fun changeSinceFocus() {
        fun reading(degrees: Double) = sinceFocus(telescope.copy(degreesSinceFocus = degrees), TestWords)
        assertEquals("\u2014", sinceFocus(null, TestWords).value)
        assertEquals("-0.8°C", reading(-0.8).value)
        assertEquals("+0.0°C", reading(-0.01).value)
        // Without a limit nothing is judged.
        assertNull(reading(-9.0).tone)
        fun tone(degrees: Double) = sinceFocus(telescope.copy(degreesSinceFocus = degrees, refocusDegrees = 1.6), TestWords).tone
        assertNull(tone(-1.5))
        assertEquals(PartTone.CAUTION, tone(-1.6))
        assertEquals(PartTone.CAUTION, tone(2.0))
        assertEquals("+1.0°C", reading(1.0).value)
        assertEquals("Temperature change since focus -1.4 degrees Celsius", reading(-1.4).spoken)
    }

    /** Before a report every place shows a dash. */
    @Test
    fun readingsUnknown() {
        val readings = desktopReadings(null, TestWords)
        assertEquals(4, readings.size)
        assertEquals(setOf("\u2014"), readings.map { it.value }.toSet())
        assertEquals("Altitude unknown", readings[2].spoken)
        val odd = DesktopTelescope(true, rightAscension = "Unknown", declination = " ")
        assertEquals("\u2014", desktopPositionReadings(odd, TestWords)[1].value)
        assertEquals("\u2014", desktopPositionReadings(odd, TestWords)[2].value)
    }

    /** A slew is green and has the desktop's own word. */
    @Test
    fun slewing() {
        val state = state(telescope.copy(tracking = "Slewing"))
        assertEquals("Slewing", state.word)
        assertEquals(PartTone.GOOD, state.tone)
        assertEquals(DesktopSituation.MOVING, state.situation)
    }

    /** The mount's state is one word, and green while tracking. */
    @Test
    fun mountState() {
        val connected = MountStatus(link = LinkState.CONNECTED, isTracking = true, isParked = false)
        assertEquals("Tracking", mountStateReading(connected, TestWords).value)
        assertEquals(PartTone.GOOD, mountStateReading(connected, TestWords).tone)
        assertEquals("Slewing", mountStateReading(connected.copy(isTracking = false), TestWords, isSlewing = true).value)
        assertEquals("Parked", mountStateReading(connected.copy(isParked = true), TestWords).value)
        assertEquals("Idle", mountStateReading(connected.copy(isTracking = false), TestWords).value)
        assertEquals("\u2014", mountStateReading(MountStatus(), TestWords).value)
    }

    /** The telescope's own position, with a dash for each value it does not report. */
    @Test
    fun mountPosition() {
        val status = MountStatus(
            rightAscensionHours = 16.68722,
            declinationDegrees = 36.47944,
            altitudeDegrees = 30.0,
            azimuthDegrees = 292.94,
        )
        val readings = mountReadings(status, TestWords)
        assertEquals(listOf("TARGET", "RA", "DEC", "ALT", "AZ"), readings.map { it.label })
        assertEquals(
            listOf("\u2014", "16h 41m 14s", "+36° 28′ 46″", "30° 00′", "292° 56′"),
            readings.map { it.value },
        )
        assertEquals("Right ascension 16 hours 41 minutes 14 seconds", readings[1].spoken)
        assertEquals("Declination +36 degrees 28 minutes 46 seconds", readings[2].spoken)
        assertEquals(setOf("\u2014"), mountReadings(MountStatus(), TestWords).map { it.value }.toSet())
        val edge = mountReadings(MountStatus(rightAscensionHours = 23.99999, declinationDegrees = -0.5), TestWords)
        assertEquals("0h 00m 00s", edge[1].value)
        assertEquals("-0° 30′ 00″", edge[2].value)
    }

    /** Minutes are shown, and an azimuth just under a full circle reads as zero. */
    @Test
    fun minutes() {
        val readings = desktopReadings(telescope.copy(azimuthDegrees = 292.94), TestWords)
        assertEquals("292° 56′", readings[3].value)
        assertEquals("Azimuth 292 degrees 56 minutes", readings[3].spoken)
        assertEquals("0° 00′", desktopReadings(telescope.copy(azimuthDegrees = 359.9999), TestWords)[3].value)
    }

    /** Small negative angles keep their sign, and minutes never reach 60. */
    @Test
    fun angles() {
        assertEquals(DegreesMinutes(true, 0, 30), degreesMinutes(-0.5))
        assertEquals(DegreesMinutes(false, 30, 0), degreesMinutes(29.9999))
        assertEquals(DegreesMinutes(false, 0, 0), degreesMinutes(-0.001))
    }
}
