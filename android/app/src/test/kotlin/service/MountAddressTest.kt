// Purpose: Check which addresses a telescope connection is given to try.
package org.astrometrics.remote.service

import java.net.InetAddress
import java.net.UnknownHostException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests for finding the addresses of a telescope's computer. */
class MountAddressTest {
    private val byName = InetAddress.getByName("192.168.1.30")
    private val saved = InetAddress.getByName("192.168.1.20")

    /** The saved address follows what the name leads to. */
    @Test
    fun nameAndSavedAddress() {
        assertEquals(listOf(byName, saved), findAddresses("desk.local", "192.168.1.20") { listOf(byName) })
    }

    /** A name that cannot be found leaves the saved address. */
    @Test
    fun unknownName() {
        assertEquals(listOf(saved), findAddresses("desk.local", "192.168.1.20") { throw UnknownHostException() })
    }

    /** With no saved address, only the name counts. */
    @Test
    fun noSavedAddress() {
        assertEquals(listOf(byName), findAddresses("desk.local", null) { listOf(byName) })
        assertThrows(UnknownHostException::class.java) {
            findAddresses("desk.local", null) { throw UnknownHostException() }
        }
    }
}
