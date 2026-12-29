/*
 * Purpose: Help the tests: wait for things with a time limit, and stand in for an INDI server.
 */
package org.astrometrics.remote.mount

import java.io.Closeable
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import org.junit.Assert.fail

/** Checks [condition] again and again until it is true, and fails after [milliseconds]. */
internal fun awaitTrue(what: String, milliseconds: Long = 5_000, condition: () -> Boolean) {
    val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(milliseconds)
    while (!condition()) {
        if (System.nanoTime() > deadline) fail("Timed out waiting for $what")
        Thread.sleep(2)
    }
}

/** Short waits, so that tests of timeouts run quickly. The long ones stay out of the way. */
internal val testTimings = IndiTimings(
    repeatPress = 40,
    quietBeforeCheck = 60_000,
    quietAfterCheck = 60_000,
    retryDelays = listOf(20),
    tick = 10,
)

/** One connection that a client made to the [FakeIndiServer]. */
internal class FakeClient(private val socket: Socket) {
    private val received = LinkedBlockingQueue<IndiElement>()

    /** Every element received so far, in order. */
    val history = mutableListOf<IndiElement>()

    /** True once the client has closed its side. */
    @Volatile
    var isEnded = false
        private set

    init {
        thread(isDaemon = true) {
            val reader = IndiStreamReader()
            val buffer = CharArray(1024)
            try {
                val input = socket.getInputStream().reader()
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    reader.feed(buffer, count).forEach(received::add)
                }
            } catch (_: Exception) {
                // A reset from the client also ends the connection.
            }
            isEnded = true
            // Hang up too, as a real INDI server does.
            socket.close()
        }
    }

    /** The next element from the client, failing when none arrives in time. */
    fun next(milliseconds: Long = 5_000): IndiElement {
        val element = received.poll(milliseconds, TimeUnit.MILLISECONDS)
            ?: throw AssertionError("Nothing arrived from the client. So far: $history")
        history.add(element)
        return element
    }

    /** Reads until an element matches, and returns it. */
    fun nextMatching(condition: (IndiElement) -> Boolean): IndiElement {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
        while (System.nanoTime() < deadline) {
            val element = next()
            if (condition(element)) return element
        }
        throw AssertionError("No matching element. Received: $history")
    }

    /** The next command that changes something, passing over questions. */
    fun nextCommand(): String = describe(nextMatching { it.name == "newSwitchVector" })

    /** Waits for the client to close, then returns the commands not read before. */
    fun commandsUntilEnd(): List<String> {
        awaitTrue("the client to close") { isEnded }
        return generateSequence { received.poll() }
            .filter { it.name == "newSwitchVector" }
            .map(::describe)
            .toList()
    }

    /** Sends text to the client. */
    fun send(text: String) {
        try {
            socket.getOutputStream().write(text.toByteArray())
        } catch (_: SocketException) {
            // The client has gone, which some tests expect.
        }
    }

    /** Ends the connection from the server's side. */
    fun drop() = socket.close()

    /** A command as short text, such as `TELESCOPE_MOTION_NS MOTION_NORTH` or `... off`. */
    private fun describe(element: IndiElement): String {
        val on = element.children.filter { it.text == "On" }.joinToString { it.attributes.getValue("name") }
        return "${element.attributes["name"]} ${on.ifEmpty { "off" }}"
    }
}

/** A server on this computer only, which sends what each test tells it to. */
internal class FakeIndiServer : Closeable {
    private val server = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val clients = LinkedBlockingQueue<FakeClient>()
    private val all = mutableListOf<FakeClient>()

    /** The port the server listens on. */
    val port: Int get() = server.localPort

    init {
        thread(isDaemon = true) {
            try {
                while (true) clients.add(FakeClient(server.accept()).also { synchronized(all) { all.add(it) } })
            } catch (_: SocketException) {
                // The test has ended.
            }
        }
    }

    /** The next client to connect. */
    fun accept(): FakeClient =
        clients.poll(5, TimeUnit.SECONDS) ?: throw AssertionError("No client connected")

    /** Stops listening and ends every connection. */
    override fun close() {
        server.close()
        synchronized(all) { all.forEach { it.drop() } }
    }
}

/** Builds the XML of a switch property, either a definition (`def`) or a change (`set`). */
internal fun switches(
    kind: String,
    property: String,
    members: Map<String, Boolean>,
    state: String = "Idle",
    message: String? = null,
): String {
    val element = if (kind == "def") "defSwitch" else "oneSwitch"
    val body = members.entries.joinToString("") { (name, isOn) ->
        "<$element name='$name'>\n  ${if (isOn) "On" else "Off"}\n</$element>"
    }
    val note = message?.let { " message='$it'" } ?: ""
    return "<${kind}SwitchVector device='Test Mount' name='$property' state='$state'$note>$body</${kind}SwitchVector>\n"
}

/** The motion property for one axis, with the named direction on. */
internal fun motion(kind: String, property: String, on: String? = null, state: String = "Idle", message: String? = null): String {
    val names = if (property == NS) listOf("MOTION_NORTH", "MOTION_SOUTH") else listOf("MOTION_WEST", "MOTION_EAST")
    return switches(kind, property, names.associateWith { it == on }, state, message)
}

internal const val NS = "TELESCOPE_MOTION_NS"
internal const val WE = "TELESCOPE_MOTION_WE"

/** Builds the XML of a number property, either a definition (`def`) or a change (`set`). */
internal fun numbers(kind: String, property: String, members: Map<String, String>): String {
    val element = if (kind == "def") "defNumber" else "oneNumber"
    val body = members.entries.joinToString("") { (name, value) -> "<$element name='$name'>\n  $value\n</$element>" }
    return "<${kind}NumberVector device='Test Mount' name='$property' state='Ok'>$body</${kind}NumberVector>\n"
}

/** Everything a motorized mount says about itself. */
internal fun mountDefinitions(isConnected: Boolean = true, isPowerOn: Boolean = true): String =
    switches("def", "CONNECTION", mapOf("CONNECT" to isConnected, "DISCONNECT" to !isConnected)) +
        switches("def", "MOTOR_POWER", mapOf("ON" to isPowerOn, "OFF" to !isPowerOn)) +
        motion("def", NS) +
        motion("def", WE) +
        switches("def", "TELESCOPE_ABORT_MOTION", mapOf("ABORT" to false)) +
        switches("def", "TELESCOPE_SLEW_RATE", mapOf("SLEW_GUIDE" to false, "SLEW_MAX" to true))
