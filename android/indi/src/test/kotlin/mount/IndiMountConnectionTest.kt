/*
 * Purpose: Check the stop rules and the status of the INDI mount connection against a fake server.
 */
package org.astrometrics.remote.mount

import java.io.IOException
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.atomic.AtomicBoolean
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests of [IndiMountConnection]. */
class IndiMountConnectionTest {
    private val server = FakeIndiServer()
    private val connections = mutableListOf<IndiMountConnection>()
    private val north = "$NS MOTION_NORTH"
    private val northSouthOff = "$NS off"
    private val westEastOff = "$WE off"
    private val bothOff = listOf(northSouthOff, westEastOff)

    /** Closes every connection and the server, and checks that no thread stays behind. */
    @After
    fun cleanUp() {
        connections.forEach { it.close() }
        connections.forEach { assertTrue("threads still running", it.awaitClosed(5_000)) }
        server.close()
    }

    /** A connection to the fake server. */
    private fun connection(timings: IndiTimings = testTimings, newSocket: () -> Socket = ::Socket) =
        IndiMountConnection("127.0.0.1", server.port, timings, newSocket = newSocket).also { connections.add(it) }

    /** Connects and returns once the mount is ready to move. */
    private fun ready(timings: IndiTimings = testTimings): Pair<IndiMountConnection, FakeClient> {
        val mount = connection(timings)
        mount.connect()
        val client = server.accept()
        client.send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.canMove }
        return mount to client
    }

    /** The next [count] commands the client sends. */
    private fun FakeClient.commands(count: Int) = List(count) { nextCommand() }

    /** The first message asks for properties, and the status shows what the mount says. */
    @Test
    fun reportsTheMount() {
        val mount = connection()
        mount.connect()
        val client = server.accept()
        assertEquals("getProperties", client.next().name)
        client.send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.isMountReady }
        val status = mount.status.value
        assertEquals("Test Mount", status.mountName)
        assertEquals(listOf("SLEW_GUIDE", "SLEW_MAX"), status.speeds.map { it.id })
        assertEquals("SLEW_MAX", status.selectedSpeedId)
        assertEquals(true, status.isMotorPowerOn)
        client.send(motion("set", NS, "MOTION_NORTH", "Busy"))
        awaitTrue("moving") { mount.status.value.moving == setOf(Direction.NORTH) }
        client.send("<delProperty device='Test Mount'/>")
        awaitTrue("gone") { !mount.status.value.isMountReady }
    }

    /** Where the mount points is read from the standard properties, when the driver has them. */
    @Test
    fun reportsWhereItPoints() {
        val (mount, client) = ready()
        assertNull(mount.status.value.rightAscensionHours)
        assertNull(mount.status.value.altitudeDegrees)
        client.send(
            numbers("def", "EQUATORIAL_EOD_COORD", mapOf("RA" to "16.6872", "DEC" to "36:28:46")) +
                numbers("def", "HORIZONTAL_COORD", mapOf("ALT" to "30", "AZ" to "292.94")),
        )
        awaitTrue("position") { mount.status.value.azimuthDegrees == 292.94 }
        assertEquals(16.6872, mount.status.value.rightAscensionHours!!, 0.0)
        assertEquals(36.47944, mount.status.value.declinationDegrees!!, 0.00001)
        assertEquals(30.0, mount.status.value.altitudeDegrees!!, 0.0)
        client.send(numbers("set", "HORIZONTAL_COORD", mapOf("ALT" to "nan", "AZ" to "10")))
        awaitTrue("changed") { mount.status.value.azimuthDegrees == 10.0 }
        assertNull(mount.status.value.altitudeDegrees)
        client.send("<delProperty device='Test Mount' name='EQUATORIAL_EOD_COORD'/>")
        awaitTrue("gone") { mount.status.value.declinationDegrees == null }
    }

    /** Without Alt and Az from the mount, they are worked out from RA, Dec, the site and the time. */
    @Test
    fun worksOutAltAndAzWhenTheMountSendsNone() {
        // The textbook example of HorizontalPositionTest.
        val mount = IndiMountConnection("127.0.0.1", server.port, testTimings, utcMillis = { 545_080_860_000 })
        connections.add(mount)
        mount.connect()
        val client = server.accept()
        client.send(mountDefinitions())
        client.send(numbers("def", "EQUATORIAL_EOD_COORD", mapOf("RA" to "23:09:16.641", "DEC" to "-6:43:11.61")))
        awaitTrue("stars") { mount.status.value.declinationDegrees != null }
        assertNull(mount.status.value.altitudeDegrees)
        // Longitude is counted eastward from 0 to 360, so 77 degrees west is 282 and a bit.
        client.send(numbers("def", "GEOGRAPHIC_COORD", mapOf("LAT" to "38:55:17", "LONG" to "282.93444")))
        awaitTrue("computed") { mount.status.value.azimuthDegrees != null }
        assertEquals(15.1249, mount.status.value.altitudeDegrees!!, 0.01)
        assertEquals(248.0337, mount.status.value.azimuthDegrees!!, 0.01)
        assertEquals(38.9214, mount.status.value.site!!.latitudeDegrees, 0.001)
        // A driver that was never told where it is says 0 and 0.
        client.send(numbers("set", "GEOGRAPHIC_COORD", mapOf("LAT" to "0", "LONG" to "0")))
        awaitTrue("unset site") { mount.status.value.site == null }
        client.send("<delProperty device='Test Mount' name='GEOGRAPHIC_COORD'/>")
        awaitTrue("no site") { mount.status.value.azimuthDegrees == null }
        assertNull(mount.status.value.altitudeDegrees)
    }

    /** A position report does not stand in for the mount saying that it stopped. */
    @Test
    fun positionReportsDoNotChangeTheStopRules() {
        val (mount, client) = ready()
        client.send(numbers("def", "GEOGRAPHIC_COORD", mapOf("LAT" to "45", "LONG" to "249")))
        client.send(numbers("def", "HORIZONTAL_COORD", mapOf("ALT" to "30", "AZ" to "1")))
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        mount.hold(emptySet())
        assertEquals(bothOff, client.commands(2))
        client.send(numbers("set", "HORIZONTAL_COORD", mapOf("ALT" to "31", "AZ" to "1")))
        awaitTrue("position") { mount.status.value.altitudeDegrees == 31.0 }
        // The stop is still owed, so it is sent again on the next link.
        client.drop()
        val second = server.accept()
        second.send(mountDefinitions())
        assertEquals(bothOff, second.commands(2))
    }

    /** Tracking and parking are offered only by a mount that has the switches, and send them. */
    @Test
    fun tracksAndParks() {
        val (mount, client) = ready()
        assertNull(mount.status.value.isTracking)
        assertNull(mount.status.value.isParked)
        client.send(
            switches("def", "TELESCOPE_TRACK_STATE", mapOf("TRACK_ON" to false, "TRACK_OFF" to true)) +
                switches("def", "TELESCOPE_PARK", mapOf("PARK" to false, "UNPARK" to true)),
        )
        awaitTrue("switches") { mount.status.value.isParked == false }
        assertEquals(false, mount.status.value.isTracking)
        mount.setTracking(true)
        assertEquals("TELESCOPE_TRACK_STATE TRACK_ON", client.nextCommand())
        mount.setTracking(false)
        assertEquals("TELESCOPE_TRACK_STATE TRACK_OFF", client.nextCommand())
        mount.setParked(true)
        assertEquals("TELESCOPE_PARK PARK", client.nextCommand())
        mount.setParked(false)
        assertEquals("TELESCOPE_PARK UNPARK", client.nextCommand())
        client.send(switches("set", "TELESCOPE_PARK", mapOf("PARK" to true, "UNPARK" to false), "Ok"))
        awaitTrue("parked") { mount.status.value.isParked == true }
    }

    /** Numbers may be plain or written with minutes and seconds. */
    @Test
    fun readsNumbers() {
        assertEquals(-0.5, parseIndiNumber("-0:30")!!, 0.0)
        assertEquals(12.5, parseIndiNumber(" 12 30 00 ")!!, 0.0)
        assertEquals(-12.25, parseIndiNumber("-12.25")!!, 0.0)
        assertNull(parseIndiNumber(""))
        assertNull(parseIndiNumber("NaN"))
        assertNull(parseIndiNumber("twelve"))
        assertNull(parseIndiNumber("1:2:3:4"))
    }

    /** A computer that also announces addresses on which its server does not listen is still reached. */
    @Test
    fun triesEveryAddressOfTheHost() {
        val addresses = listOf("::1", "127.0.0.2", "127.0.0.1").map(InetAddress::getByName)
        val mount = IndiMountConnection("telescope.local", server.port, testTimings, findAddresses = { addresses })
        connections.add(mount)
        mount.connect()
        server.accept().send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.canMove }
    }

    /** A mount that is switched off in INDI is asked to connect, once. */
    @Test
    fun connectsTheMountOnce() {
        val mount = connection()
        mount.connect()
        val client = server.accept()
        client.send(mountDefinitions(isConnected = false))
        assertEquals("CONNECTION CONNECT", client.nextCommand())
        client.send(switches("def", "CONNECTION", mapOf("CONNECT" to false, "DISCONNECT" to true)))
        client.send(motion("set", NS, "MOTION_NORTH"))
        awaitTrue("both handled") { mount.status.value.moving.isNotEmpty() }
        mount.close()
        assertEquals(emptyList<String>(), client.commandsUntilEnd())
    }

    /** A driver that restarts while the server stays up is asked to connect again. */
    @Test
    fun connectsAgainAfterTheDriverRestarts() {
        val (mount, client) = ready()
        client.send("<delProperty device='Test Mount'/>")
        awaitTrue("gone") { !mount.status.value.isMountReady }
        client.send(mountDefinitions(isConnected = false))
        assertEquals("CONNECTION CONNECT", client.nextCommand())
    }

    /** A first connection never stops a move that another program started. */
    @Test
    fun leavesOtherMotionAloneOnFirstConnect() {
        val mount = connection()
        mount.connect()
        val client = server.accept()
        client.send(mountDefinitions() + motion("set", NS, "MOTION_NORTH", "Busy"))
        awaitTrue("moving") { mount.status.value.moving.isNotEmpty() }
        mount.close()
        assertEquals(emptyList<String>(), client.commandsUntilEnd())
    }

    /** Held directions are sent again and again, both axes for a corner. */
    @Test
    fun repeatsTheHeldDirections() {
        val (mount, client) = ready()
        mount.hold(setOf(Direction.NORTH, Direction.EAST))
        val press = listOf(north, "$WE MOTION_EAST")
        assertEquals(press + press + press, client.commands(6))
        mount.hold(emptySet())
    }

    /** Changing direction stops the axis that is no longer held. */
    @Test
    fun stopsTheAxisNoLongerHeld() {
        val (mount, client) = ready(testTimings.copy(repeatPress = 60_000))
        mount.hold(setOf(Direction.NORTH, Direction.EAST))
        assertEquals(listOf(north, "$WE MOTION_EAST"), client.commands(2))
        mount.hold(setOf(Direction.SOUTH))
        assertEquals(listOf("$NS MOTION_SOUTH", westEastOff), client.commands(2))
    }

    /** Ending a hold never stops a move that another program started. */
    @Test
    fun emptyHoldLeavesOtherMotionAlone() {
        val (mount, client) = ready()
        client.send(motion("set", NS, "MOTION_NORTH", "Busy"))
        awaitTrue("moving") { mount.status.value.moving.isNotEmpty() }
        mount.hold(emptySet())
        mount.close()
        assertEquals(emptyList<String>(), client.commandsUntilEnd())
    }

    /** A release is sent again as long as the mount has not reported that it stands still. */
    @Test
    fun repeatsTheStopUntilTheMountIsStill() {
        val (mount, client) = ready(testTimings.copy(repeatPress = 60_000))
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        mount.hold(emptySet())
        assertEquals(bothOff, client.commands(2))
        mount.hold(emptySet())
        assertEquals(bothOff, client.commands(2))
    }

    /** A quick press and release never leaves a press as the last word. */
    @Test
    fun releaseAlwaysWins() {
        val (mount, client) = ready(testTimings.copy(repeatPress = 1))
        repeat(200) {
            mount.hold(setOf(Direction.NORTH))
            mount.hold(emptySet())
        }
        mount.setSpeed("SLEW_GUIDE")
        client.nextMatching { it.attributes["name"] == "TELESCOPE_SLEW_RATE" }
        mount.close()
        client.commandsUntilEnd()
        val lastNorthSouth = client.history.lastOrNull { it.attributes["name"] == NS }
        assertTrue(lastNorthSouth == null || lastNorthSouth.children.none { it.text == "On" })
    }

    /** The abort command goes out with the stop of both axes. */
    @Test
    fun stopEverythingAbortsAndStops() {
        val (mount, client) = ready(testTimings.copy(repeatPress = 60_000))
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        mount.stopEverything()
        assertEquals(listOf("TELESCOPE_ABORT_MOTION ABORT") + bothOff, client.commands(3))
    }

    /** An abort the mount never answered is sent again on the next link, and an answered one is not. */
    @Test
    fun sendsAnUnansweredAbortAgain() {
        val (mount, first) = ready()
        mount.stopEverything()
        assertEquals(listOf("TELESCOPE_ABORT_MOTION ABORT") + bothOff, first.commands(3))
        first.drop()
        val second = server.accept()
        second.send(mountDefinitions())
        assertEquals("TELESCOPE_ABORT_MOTION ABORT", second.nextCommand())
        second.send(switches("set", "TELESCOPE_ABORT_MOTION", mapOf("ABORT" to false), "Ok"))
        second.send(motion("set", NS, "MOTION_NORTH", "Busy"))
        awaitTrue("answer handled") { mount.status.value.moving.isNotEmpty() }
        second.drop()
        val third = server.accept()
        third.send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.canMove }
        mount.setSpeed("SLEW_GUIDE")
        assertEquals("TELESCOPE_SLEW_RATE SLEW_GUIDE", third.nextCommand())
    }

    /** After a lost link the old hold is gone, and the first motion command is a stop. */
    @Test
    fun neverResumesAfterReconnecting() {
        val (mount, first) = ready()
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, first.nextCommand())
        first.drop()
        val second = server.accept()
        second.send(mountDefinitions())
        assertEquals(bothOff, second.commands(2))
        awaitTrue("ready") { mount.status.value.canMove }
        mount.setSpeed("SLEW_GUIDE")
        assertEquals("TELESCOPE_SLEW_RATE SLEW_GUIDE", second.nextCommand())
        mount.close()
        assertEquals(emptyList<String>(), second.commandsUntilEnd())
    }

    /** A lost link without a move of ours brings no stop with the new link. */
    @Test
    fun sendsNoStopAfterReconnectingWhenStill() {
        val (mount, first) = ready()
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, first.nextCommand())
        mount.hold(emptySet())
        first.nextMatching { element -> element.attributes["name"] == WE && element.children.none { it.text == "On" } }
        first.send(motion("set", NS) + motion("set", WE) + motion("set", WE, "MOTION_EAST", "Busy"))
        awaitTrue("handled") { mount.status.value.moving == setOf(Direction.EAST) }
        first.drop()
        val second = server.accept()
        second.send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.canMove }
        mount.setSpeed("SLEW_GUIDE")
        assertEquals("TELESCOPE_SLEW_RATE SLEW_GUIDE", second.nextCommand())
    }

    /** An Alert drops the hold, stops both axes, and shows why until a command succeeds. */
    @Test
    fun alertDropsTheHold() {
        val (mount, client) = ready(testTimings.copy(repeatPress = 60_000))
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        client.send(motion("set", NS, state = "Alert", message = "axis is stuck"))
        assertEquals(bothOff, client.commands(2))
        awaitTrue("problem") { mount.status.value.problem == "axis is stuck" }
        client.send(motion("set", NS) + motion("set", WE))
        mount.hold(setOf(Direction.SOUTH))
        assertEquals("$NS MOTION_SOUTH", client.nextCommand())
        assertEquals("axis is stuck", mount.status.value.problem)
        client.send(motion("set", NS, "MOTION_SOUTH", "Busy"))
        awaitTrue("cleared") { mount.status.value.problem == null }
    }

    /** Losing motor power ends the hold, and no further press is accepted. */
    @Test
    fun powerLossDropsTheHold() {
        val (mount, client) = ready()
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        client.send(switches("set", "MOTOR_POWER", mapOf("ON" to false, "OFF" to true), "Ok"))
        client.nextMatching { element -> element.attributes["name"] == WE && element.children.none { it.text == "On" } }
        awaitTrue("problem") { mount.status.value.problem == "motor power is off" }
        assertFalse(mount.status.value.canMove)
        mount.hold(setOf(Direction.NORTH))
        mount.setMotorPower(true)
        assertEquals("MOTOR_POWER ON", client.nextCommand())
    }

    /** A mount that stops being connected ends the hold. */
    @Test
    fun disconnectedMountDropsTheHold() {
        val (mount, client) = ready()
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        client.send(switches("set", "CONNECTION", mapOf("CONNECT" to false, "DISCONNECT" to true)))
        client.nextMatching { element -> element.attributes["name"] == WE && element.children.none { it.text == "On" } }
        assertEquals("the mount is not connected", mount.status.value.problem)
    }

    /** Closing while a direction is held sends the stop first, and nothing after. */
    @Test
    fun closeStopsAHeldMove() {
        val (mount, client) = ready(testTimings.copy(repeatPress = 60_000))
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, client.nextCommand())
        mount.close()
        mount.hold(setOf(Direction.NORTH))
        mount.stopEverything()
        mount.setSpeed("SLEW_GUIDE")
        assertEquals(bothOff, client.commandsUntilEnd())
        assertEquals(LinkState.DISCONNECTED, mount.status.value.link)
    }

    /** Closing just after a reconnect still waits for the chance to send the stop that is owed. */
    @Test
    fun closeSendsAnOwedStop() {
        val (mount, first) = ready()
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, first.nextCommand())
        first.drop()
        val second = server.accept()
        assertEquals("getProperties", second.next().name)
        mount.close()
        second.send(mountDefinitions())
        assertEquals(bothOff, second.commandsUntilEnd())
    }

    /** A silent server is asked a question, and then given up as lost. */
    @Test
    fun givesUpOnASilentServer() {
        val mount = connection(testTimings.copy(quietBeforeCheck = 100, quietAfterCheck = 200))
        mount.connect()
        val first = server.accept()
        first.send(mountDefinitions())
        val check = first.nextMatching { it.name == "getProperties" && it.attributes["name"] == "CONNECTION" }
        assertEquals("Test Mount", check.attributes["device"])
        server.accept()
        awaitTrue("first closed") { first.isEnded }
    }

    /** A stuck send does not delay a stop call. The link is dropped and the stop follows on the next one. */
    @Test
    fun abandonsABlockedSend() {
        val isStuck = AtomicBoolean(false)
        var socketCount = 0
        // Only the first socket gets stuck.
        val mount = connection(testTimings.copy(blockedWrite = 300)) {
            StickingSocket(if (socketCount++ == 0) isStuck else AtomicBoolean(false))
        }
        mount.connect()
        val first = server.accept()
        first.send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.canMove }
        mount.hold(setOf(Direction.NORTH))
        assertEquals(north, first.nextCommand())
        isStuck.set(true)
        val before = System.nanoTime()
        mount.hold(emptySet())
        mount.stopEverything()
        assertTrue("caller was held up", System.nanoTime() - before < 200_000_000)
        val second = server.accept()
        second.send(mountDefinitions())
        assertEquals(listOf("TELESCOPE_ABORT_MOTION ABORT") + bothOff, second.commands(3))
    }

    /** Closing returns at once and ends even when a send is stuck. */
    @Test
    fun closeDoesNotHangOnABlockedSend() {
        val isStuck = AtomicBoolean(false)
        val mount = connection(testTimings.copy(closing = 200, blockedWrite = 60_000)) { StickingSocket(isStuck) }
        mount.connect()
        server.accept().send(mountDefinitions())
        awaitTrue("ready") { mount.status.value.canMove }
        isStuck.set(true)
        mount.hold(setOf(Direction.NORTH))
        mount.close()
        assertTrue(mount.awaitClosed(2_000))
    }

    /** A server that is not there is a status, not a problem. */
    @Test
    fun retriesAnUnreachableServer() {
        val unused = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { it.localPort }
        val mount = IndiMountConnection("127.0.0.1", unused, testTimings).also { connections.add(it) }
        assertEquals(LinkState.DISCONNECTED, mount.status.value.link)
        mount.connect()
        awaitTrue("retrying") { mount.status.value.link == LinkState.RETRYING }
        assertNull(mount.status.value.problem)
        mount.hold(setOf(Direction.NORTH))
    }

    /** A broken server drops the link instead of crashing. */
    @Test
    fun dropsALinkThatSendsNonsense() {
        val mount = connection()
        mount.connect()
        server.accept().send("<a></b>")
        server.accept()
    }
}

/** A socket whose sends stop returning while [isStuck] is true, until it is closed. */
private class StickingSocket(private val isStuck: AtomicBoolean) : Socket() {
    private val closed = CountDownLatch(1)

    /** A stream that passes bytes on until it is told to stick. */
    override fun getOutputStream(): OutputStream {
        val real = super.getOutputStream()
        return object : OutputStream() {
            /** Sends one byte through the same path as many. */
            override fun write(value: Int) = write(byteArrayOf(value.toByte()), 0, 1)

            /** Sends the bytes, or waits for the socket to close and then fails. */
            override fun write(bytes: ByteArray, offset: Int, length: Int) {
                if (isStuck.get()) {
                    closed.await()
                    throw IOException("socket closed")
                }
                real.write(bytes, offset, length)
            }

            /** Passes the flush on. */
            override fun flush() = real.flush()
        }
    }

    /** Closes the socket and frees any stuck send. */
    override fun close() {
        super.close()
        closed.countDown()
    }
}
