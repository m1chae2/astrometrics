// Purpose: Check when a lost desktop is worth a buzz, and above all when it is not.
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for [ContactWatch]. Times are in seconds. */
class ContactWatchTest {
    private val watch = ContactWatch()

    /** The link at this time, and whether the loss is told. */
    private fun at(seconds: Int, link: MonitorLink, isSession: Boolean = true): Boolean {
        watch.update(MonitorStatus(link, isSessionRunning = isSession), seconds * 1_000L)
        return watch.isLost
    }

    /** Told after two minutes, however often the phone tries again, and over once the desktop is heard. */
    @Test
    fun lostDuringSession() {
        assertFalse(at(0, MonitorLink.CONNECTED))
        assertFalse(at(10, MonitorLink.RETRYING))
        assertEquals(120_000L, watch.millisUntilLost)
        assertFalse(at(100, MonitorLink.CONNECTING))
        assertEquals(30_000L, watch.millisUntilLost)
        assertTrue(at(130, MonitorLink.RETRYING))
        assertNull(watch.millisUntilLost)
        assertTrue(at(900, MonitorLink.RETRYING))
        assertFalse(at(910, MonitorLink.CONNECTED))
    }

    /** A short loss is quiet, and the next one waits its full time. */
    @Test
    fun shortLoss() {
        at(0, MonitorLink.RETRYING)
        assertFalse(at(110, MonitorLink.CONNECTED))
        assertFalse(at(115, MonitorLink.RETRYING))
        assertFalse(at(234, MonitorLink.RETRYING))
        assertTrue(at(235, MonitorLink.RETRYING))
    }

    /** Without a session there is nothing to miss. */
    @Test
    fun noSession() {
        assertFalse(at(0, MonitorLink.RETRYING, isSession = false))
        assertNull(watch.millisUntilLost)
        assertFalse(at(900, MonitorLink.RETRYING, isSession = false))
    }
}
