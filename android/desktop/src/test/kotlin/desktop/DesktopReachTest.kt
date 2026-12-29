// Purpose: Check when a desktop counts as reachable.
package org.astrometrics.remote.desktop

import java.net.InetAddress
import java.net.ServerSocket
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [isDesktopReachable]. */
class DesktopReachTest {
    private val here: String = InetAddress.getLoopbackAddress().hostAddress!!

    /** It is found by its address or by its name, and no longer once it is closed. */
    @Test
    fun reach() = runBlocking {
        val server = ServerSocket(0, 1, InetAddress.getLoopbackAddress())
        val port = server.localPort
        assertEquals(true, isDesktopReachable("no-such-desktop.invalid", port, here))
        assertEquals(true, isDesktopReachable(here, port, null))
        server.close()
        assertEquals(false, isDesktopReachable(here, port, here))
        assertEquals(false, isDesktopReachable("no-such-desktop.invalid", port, null))
    }
}
