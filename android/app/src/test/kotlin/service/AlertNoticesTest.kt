// Purpose: Check that each of the desktop's alerts is shown once, and taken away when it is over.
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.DesktopAlert
import org.astrometrics.remote.desktop.DesktopStop
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorMessage
import org.astrometrics.remote.desktop.MonitorStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for [alertChanges] and [isBuzzing]. */
class AlertNoticesTest {
    private val lost = DesktopAlert("g1", "guiding_lost", "Guiding lost.")
    private val none = AlertChanges(emptyList(), emptyList())

    /** A report with these alerts. */
    private fun report(vararg alerts: DesktopAlert, link: MonitorLink = MonitorLink.CONNECTED) =
        MonitorStatus(link, MonitorMessage(DesktopTelescope(true), emptyList(), alerts.toList()))

    /** Shown once, then left alone, then taken away. The next one is new, because its id is. */
    @Test
    fun comesAndGoes() {
        assertEquals(AlertChanges(listOf(lost), emptyList()), alertChanges(emptySet(), report(lost)))
        assertEquals(none, alertChanges(setOf("g1"), report(lost)))
        assertEquals(AlertChanges(emptyList(), listOf("g1")), alertChanges(setOf("g1"), report()))
        val again = lost.copy(id = "g2")
        assertEquals(AlertChanges(listOf(again), listOf("g1")), alertChanges(setOf("g1"), report(again)))
    }

    /** A lost link does not end an alert. */
    @Test
    fun linkLost() {
        assertEquals(none, alertChanges(setOf("g1"), report(link = MonitorLink.RETRYING)))
        assertEquals(none, alertChanges(setOf("g1"), MonitorStatus()))
    }

    /** A desktop that has just started does not know yet. Nothing changes. */
    @Test
    fun notKnownYet() {
        val message = MonitorMessage(DesktopTelescope(true), emptyList(), alerts = null)
        assertEquals(none, alertChanges(setOf("g1"), MonitorStatus(MonitorLink.CONNECTED, message)))
    }

    /** A stop the phone words itself is not told a second time. */
    @Test
    fun stopToldByThePhone() {
        val stopped = DesktopAlert("telescope_warning:tracking:7", "telescope_warning", "Stopped tracking")
        val ended = DesktopTelescope(true, stop = DesktopStop("tracking_ended", 1L))
        val message = MonitorMessage(ended, emptyList(), listOf(stopped, lost))
        assertEquals(
            AlertChanges(listOf(lost), emptyList(), listOf(stopped.id)),
            alertChanges(emptySet(), MonitorStatus(MonitorLink.CONNECTED, message)),
        )
        // With no words of its own, as for a parked mount, the phone shows the desktop's.
        assertEquals(AlertChanges(listOf(stopped), emptyList()), alertChanges(emptySet(), report(stopped)))
        val dropped = DesktopTelescope(true, stop = DesktopStop("telescope_lost", 1L))
        val after = MonitorMessage(dropped, emptyList(), listOf(stopped))
        assertEquals(listOf(stopped), alertChanges(emptySet(), MonitorStatus(MonitorLink.CONNECTED, after)).toShow)
    }

    /** Only the kinds the user asked for buzz. */
    @Test
    fun buzzes() {
        assertTrue(isBuzzing(lost))
        assertFalse(isBuzzing(lost.copy(kind = "something_new")))
    }
}
