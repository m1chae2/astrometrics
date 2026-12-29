// Purpose: Check the words chosen for each mount status.
package org.astrometrics.remote.service

import org.astrometrics.remote.mount.Direction
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountStatus
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [statusWording]. */
class StatusWordingTest {
    private val ready = MountStatus(link = LinkState.CONNECTED, isMountReady = true)

    /** Each link state has its own words. */
    @Test
    fun linkStates() {
        assertEquals(StatusWording.DISCONNECTED, statusWording(MountStatus()))
        assertEquals(StatusWording.CONNECTING, statusWording(MountStatus(link = LinkState.CONNECTING)))
        assertEquals(StatusWording.RETRYING, statusWording(MountStatus(link = LinkState.RETRYING)))
        assertEquals(StatusWording.CONNECTED, statusWording(ready))
    }

    /** A reported move is shown even when the mount says it is not ready. */
    @Test
    fun moving() {
        val moving = ready.copy(isMountReady = false, moving = setOf(Direction.EAST))
        assertEquals(StatusWording.MOVING, statusWording(moving))
    }

    /** A mount that cannot be moved says why. */
    @Test
    fun cannotMove() {
        assertEquals(StatusWording.MOUNT_NOT_READY, statusWording(ready.copy(isMountReady = false)))
        assertEquals(StatusWording.MOTORS_OFF, statusWording(ready.copy(isMotorPowerOn = false)))
    }

    /** The lock screen shows a telescope only while one answers. */
    @Test
    fun onlyAConnectedTelescopeIsOnTheLockScreen() {
        val shown = StatusWording.entries.filter { it.isTelescopeConnected }
        assertEquals(listOf(StatusWording.CONNECTED, StatusWording.MOVING, StatusWording.MOTORS_OFF), shown)
    }
}
