/*
 * Purpose: Control a telescope mount through an INDI server, keeping the stop
 * rules of MountConnection.
 *
 * Each link uses two threads. The reader thread opens the socket, reads what the
 * server says, and watches for a dead link. The writer thread is the only one
 * that sends. It holds no list of commands: it looks at what is wanted now, so
 * a stop replaces any move that has not been sent yet.
 */
package org.astrometrics.remote.mount

import java.io.IOException
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.thread
import kotlin.concurrent.withLock
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * How long the connection waits for things, all in milliseconds.
 *
 * @property repeatPress How often a held direction is sent again.
 * @property connect The longest wait for the server to accept the link.
 * @property quietBeforeCheck Silence after which the connection asks the server a question.
 * @property quietAfterCheck Further silence after which the link counts as lost.
 * @property blockedWrite The longest one send may take.
 * @property closing The longest [IndiMountConnection.close] spends sending the last stop.
 * @property retryDelays The waits between tries to open the link. The last one repeats.
 * @property tick How often the reader wakes to check the times above.
 */
data class IndiTimings(
    val repeatPress: Long = 500,
    val connect: Int = 5_000,
    val quietBeforeCheck: Long = 5_000,
    val quietAfterCheck: Long = 10_000,
    val blockedWrite: Long = 2_000,
    val closing: Long = 1_000,
    val retryDelays: List<Long> = listOf(1_000, 2_000, 4_000, 5_000),
    val tick: Int = 250,
)

/**
 * A [MountConnection] to the first device on an INDI server that can be moved.
 *
 * @param host The name or address of the telescope's computer.
 * @param port The port of the INDI server.
 * @param timings How long to wait for things.
 * @param clock A steady clock in milliseconds.
 * @param newSocket Makes an unconnected socket. Tests use it to fake a stuck network.
 * @param findAddresses Looks up every address of a host name.
 * @param utcMillis The time of day, used to work out Alt and Az.
 */
class IndiMountConnection(
    private val host: String,
    private val port: Int = 7624,
    private val timings: IndiTimings = IndiTimings(),
    private val clock: () -> Long = { System.nanoTime() / 1_000_000 },
    private val newSocket: () -> Socket = ::Socket,
    private val findAddresses: (String) -> List<InetAddress> = { InetAddress.getAllByName(it).toList() },
    private val utcMillis: () -> Long = System::currentTimeMillis,
) : MountConnection {
    /** The two axes of the mount, each with its INDI property and its two switches. */
    private enum class Axis(val property: String, val positive: Direction, val negative: Direction) {
        NORTH_SOUTH("TELESCOPE_MOTION_NS", Direction.NORTH, Direction.SOUTH),
        WEST_EAST("TELESCOPE_MOTION_WE", Direction.WEST, Direction.EAST),
    }

    /** What the server last said about one property. */
    private class Property(
        var state: String,
        val values: LinkedHashMap<String, String>,
        val labels: Map<String, String>,
    ) {
        /** True when the switch with this name is on. */
        fun isOn(member: String) = values[member] == "On"

        /** The number with this name, or null. */
        fun number(member: String) = values[member]?.let(::parseIndiNumber)
    }

    /** Everything that belongs to one socket, and is forgotten when that link ends. */
    private class Link(val socket: Socket, now: Long) {
        val devices = HashMap<String, HashMap<String, Property>>()
        var mountName: String? = null
        var lastMessage: String? = null
        var lastReceivedAt = now
        var checkSentAt: Long? = null
        var isCheckWanted = false
        var isHelloWanted = true
        var isConnectWanted = false
        var hasAskedToConnect = false
        var speedWanted: String? = null
        var powerWanted: Boolean? = null
        var trackingWanted: Boolean? = null
        var parkWanted: Boolean? = null
        var hasSentAbort = false

        @Volatile
        var writeStartedAt: Long? = null

        /** A property of the mount, or null when it has not been defined. */
        fun mountProperty(name: String): Property? = mountName?.let { devices[it]?.get(name) }

        /** True once both motion properties of the mount are known, so a stop can be sent. */
        val canAddressMotion get() = Axis.entries.all { mountProperty(it.property) != null }

        /** True when the mount accepts commands. */
        val isMountReady get() = canAddressMotion && mountProperty("CONNECTION")?.isOn("CONNECT") == true

        /** Whether the motors have power, or null when there is no such switch. */
        val isMotorPowerOn get() = mountProperty("MOTOR_POWER")?.isOn("ON")
    }

    private val lock = ReentrantLock()
    private val changed = lock.newCondition()
    private val mutableStatus = MutableStateFlow(MountStatus())
    override val status: StateFlow<MountStatus> = mutableStatus.asStateFlow()

    // Everything below is read and written only while holding the lock.
    private var session: Thread? = null
    private var link: Link? = null
    private var linkState = LinkState.DISCONNECTED
    private var mountName: String? = null
    private var problem: String? = null

    /** The properties whose next good report clears [problem]. */
    private var awaitingSuccess = emptySet<String>()
    private var held = emptySet<Direction>()
    private var isPressDue = false
    private var lastPressAt = 0L
    private var isStopWanted = false

    /** True from [stopEverything] until the mount answers the abort, so a lost link cannot swallow it. */
    private var isAbortWanted = false

    /** The axes whose last sent command was a press. */
    private val pressedAxes = HashSet<Axis>()

    /** The axes this connection has moved and the mount has not yet reported as still. */
    private val unconfirmedAxes = HashSet<Axis>()

    /** True when a link was lost while the mount might have been moving because of us. */
    private var isStopOwed = false
    private var closeRequestedAt: Long? = null
    private val isClosing get() = closeRequestedAt != null

    /** Starts the reader thread. A second call does nothing. */
    override fun connect(): Unit = lock.withLock {
        if (session != null || isClosing) return
        linkState = LinkState.CONNECTING
        publish()
        session = thread(name = "indi-reader", isDaemon = true) { runSession() }
    }

    /** Asks for a last stop if one is needed, and returns without waiting for it. */
    override fun close(): Unit = lock.withLock {
        if (isClosing) return
        closeRequestedAt = clock()
        if (held.isNotEmpty() || unconfirmedAxes.isNotEmpty() || isStopOwed) isStopWanted = true
        held = emptySet()
        linkState = LinkState.DISCONNECTED
        publish()
        changed.signalAll()
    }

    /** Records the wanted directions for the writer. It replaces any that were not sent. */
    override fun hold(directions: Set<Direction>): Unit = lock.withLock {
        if (isClosing) return
        if (directions.isEmpty()) {
            // The app ends holds often, such as when its window loses focus. Only a move of our own
            // is stopped, so that this never interrupts a move another program started.
            if (held.isNotEmpty() || unconfirmedAxes.isNotEmpty() || isStopOwed) isStopWanted = true
            held = emptySet()
        } else {
            if (!mutableStatus.value.canMove || directions == held) return
            held = directions.toSet()
            isPressDue = true
            awaitingSuccess = Axis.entries
                .filter { it.positive in held || it.negative in held }
                .mapTo(HashSet()) { it.property }
        }
        changed.signalAll()
    }

    /** Ends any hold, and asks for the abort and a stop of both axes. */
    override fun stopEverything(): Unit = lock.withLock {
        if (isClosing) return
        held = emptySet()
        isStopWanted = true
        // Kept even while the link is down: a stop asked for by the user is safe to send late.
        isAbortWanted = true
        link?.hasSentAbort = false
        link?.trackingWanted = null
        link?.parkWanted = null
        changed.signalAll()
    }

    /** Asks for a speed the mount offers. It is forgotten if the link is lost first. */
    override fun setSpeed(id: String): Unit = lock.withLock {
        val current = link
        if (isClosing || current == null) return
        if (current.mountProperty("TELESCOPE_SLEW_RATE")?.values?.containsKey(id) != true) return
        current.speedWanted = id
        awaitingSuccess = setOf("TELESCOPE_SLEW_RATE")
        changed.signalAll()
    }

    /** Asks for motor power on or off. Turning it off also ends any hold. */
    override fun setMotorPower(isOn: Boolean): Unit = lock.withLock {
        val current = link
        if (isClosing || current == null || !current.isMountReady || current.isMotorPowerOn == null) return
        if (!isOn && held.isNotEmpty()) dropHold(null)
        current.powerWanted = isOn
        awaitingSuccess = setOf("MOTOR_POWER")
        changed.signalAll()
    }

    /** Asks for tracking on or off. It is forgotten if the link is lost first. */
    override fun setTracking(isOn: Boolean): Unit = lock.withLock {
        val current = link ?: return
        if (isClosing || !current.isMountReady || current.mountProperty(TRACKING) == null) return
        current.trackingWanted = isOn
        awaitingSuccess = setOf(TRACKING)
        changed.signalAll()
    }

    /** Asks to park or unpark. It is forgotten if the link is lost first. */
    override fun setParked(isParked: Boolean): Unit = lock.withLock {
        val current = link ?: return
        if (isClosing || !current.isMountReady || current.mountProperty(PARKING) == null) return
        current.parkWanted = isParked
        awaitingSuccess = setOf(PARKING)
        changed.signalAll()
    }

    /** Waits for the connection's threads to end after [close]. For tests. */
    internal fun awaitClosed(milliseconds: Long): Boolean {
        val reader = lock.withLock { session } ?: return true
        reader.join(milliseconds)
        return !reader.isAlive
    }

    /** Opens the link again and again until [close]. Runs on the reader thread. */
    private fun runSession() {
        var failureCount = 0
        while (lock.withLock { !isClosing }) {
            if (runLink()) failureCount = 0
            lock.withLock {
                if (isClosing) return
                linkState = LinkState.RETRYING
                publish()
                val delay = timings.retryDelays[minOf(failureCount, timings.retryDelays.lastIndex)]
                var remaining = TimeUnit.MILLISECONDS.toNanos(delay)
                while (remaining > 0 && !isClosing) remaining = changed.awaitNanos(remaining)
            }
            failureCount++
        }
    }

    /**
     * Connects to the first address of the host that answers.
     *
     * A name can have several addresses, and an INDI server often listens only
     * on the IPv4 one, so those are tried first.
     */
    private fun openSocket(): Socket {
        var failure = IOException("no address found for the telescope's computer")
        for (address in findAddresses(host).sortedBy { it !is Inet4Address }) {
            if (lock.withLock { isClosing }) break
            val candidate = newSocket()
            try {
                candidate.tcpNoDelay = true
                candidate.keepAlive = true
                candidate.connect(InetSocketAddress(address, port), timings.connect)
                return candidate
            } catch (error: IOException) {
                candidate.close()
                failure = error
            }
        }
        throw failure
    }

    /** Opens one socket and reads from it until it ends. Returns true when the server was heard from. */
    private fun runLink(): Boolean {
        var socket: Socket? = null
        var current: Link? = null
        var writer: Thread? = null
        var wasHeard = false
        try {
            val opened = openSocket()
            socket = opened
            opened.soTimeout = timings.tick
            val newLink = lock.withLock {
                if (isClosing) return false
                Link(opened, clock()).also {
                    link = it
                    linkState = LinkState.CONNECTED
                    publish()
                }
            }
            current = newLink
            writer = thread(name = "indi-writer", isDaemon = true) { runWriter(newLink) }
            val input = opened.getInputStream().reader(Charsets.UTF_8)
            val parser = IndiStreamReader()
            val buffer = CharArray(4096)
            while (true) {
                try {
                    val count = input.read(buffer)
                    if (count < 0) break
                    val elements = parser.feed(buffer, count)
                    wasHeard = true
                    lock.withLock { receive(newLink, elements) }
                } catch (_: SocketTimeoutException) {
                    // Nothing arrived during this tick. The checks below still run.
                }
                if (lock.withLock { isLinkDead(newLink) }) break
            }
        } catch (_: Exception) {
            // An unreachable or broken server is a status, shown as RETRYING.
        } finally {
            endLink(socket, current)
            writer?.join(timings.blockedWrite)
        }
        return wasHeard
    }

    /** Checks the times that show a dead or closing link, and asks the server a question when quiet. */
    private fun isLinkDead(current: Link): Boolean {
        val now = clock()
        closeRequestedAt?.let { if (now - it >= timings.closing) return true }
        current.writeStartedAt?.let { if (now - it >= timings.blockedWrite) return true }
        val checkSentAt = current.checkSentAt
        if (checkSentAt != null) return now - checkSentAt >= timings.quietAfterCheck
        if (now - current.lastReceivedAt >= timings.quietBeforeCheck) {
            current.checkSentAt = now
            current.isCheckWanted = true
            changed.signalAll()
        }
        return false
    }

    /** Closes the socket and forgets everything about its link, including any held direction. */
    private fun endLink(socket: Socket?, current: Link?) {
        val isDiscardingUnsent = lock.withLock { !isClosing || current?.writeStartedAt != null }
        try {
            // Throw away unsent bytes, so that an old press cannot arrive after the link is given up.
            if (isDiscardingUnsent) socket?.setSoLinger(true, 0)
        } catch (_: IOException) {
            // The socket is already closed.
        }
        try {
            socket?.close()
        } catch (_: IOException) {
            // Nothing more can be done with it.
        }
        if (current == null) return
        lock.withLock {
            if (unconfirmedAxes.isNotEmpty()) isStopOwed = true
            unconfirmedAxes.clear()
            pressedAxes.clear()
            held = emptySet()
            isStopWanted = false
            awaitingSuccess = emptySet()
            problem = null
            link = null
            publish()
            changed.signalAll()
        }
    }

    /** Sends whatever is wanted now, and nothing else. Runs on the writer thread. */
    private fun runWriter(current: Link) {
        try {
            val output = current.socket.getOutputStream()
            while (true) {
                val message = lock.withLock { awaitMessage(current) } ?: return
                if (message.isEmpty()) {
                    // Closing, with nothing left to send. The reader then waits for the server to hang up.
                    current.socket.shutdownOutput()
                    return
                }
                current.writeStartedAt = clock()
                output.write(message.toByteArray(Charsets.UTF_8))
                output.flush()
                current.writeStartedAt = null
            }
        } catch (_: IOException) {
            try {
                current.socket.close()
            } catch (_: IOException) {
                // The reader sees the closed socket and ends the link.
            }
        }
    }

    /**
     * Waits until there is something to send.
     *
     * Returns null when the link has ended, and empty text when closing is done.
     */
    private fun awaitMessage(current: Link): String? {
        while (link === current) {
            val message = buildMessage(current)
            // When closing, a stop that cannot be sent yet is waited for. The reader limits how long.
            if (message.isNotEmpty() || isClosing && !isStopWanted) return message
            if (held.isEmpty()) {
                changed.await()
            } else {
                changed.await(maxOf(1, lastPressAt + timings.repeatPress - clock()), TimeUnit.MILLISECONDS)
            }
        }
        return null
    }

    /** Collects the commands that are due, in the order they must arrive. */
    private fun buildMessage(current: Link): String = buildString {
        if (current.isHelloWanted && !isClosing) {
            append("<getProperties version='1.7'/>\n")
            current.isHelloWanted = false
        }
        if (current.isConnectWanted && !isClosing) {
            appendSwitches(current, "CONNECTION", "CONNECT")
            current.isConnectWanted = false
        }
        if (current.canAddressMotion) {
            if (isAbortWanted && !current.hasSentAbort) {
                appendSwitches(current, "TELESCOPE_ABORT_MOTION", "ABORT")
                current.hasSentAbort = true
                // A mount without an abort command has nothing to answer.
                if (current.mountProperty("TELESCOPE_ABORT_MOTION") == null) isAbortWanted = false
            }
            if (isStopWanted) {
                Axis.entries.forEach { appendSwitches(current, it.property, null) }
                pressedAxes.clear()
                isStopWanted = false
                if (current.isMountReady) isStopOwed = false
            }
        }
        if (isClosing) return@buildString
        if (held.isNotEmpty() && (isPressDue || clock() - lastPressAt >= timings.repeatPress)) {
            for (axis in Axis.entries) {
                val isPositive = axis.positive in held
                val isNegative = axis.negative in held
                if (isPositive != isNegative) {
                    val direction = if (isPositive) axis.positive else axis.negative
                    appendSwitches(current, axis.property, "MOTION_${direction.name}")
                    pressedAxes.add(axis)
                    unconfirmedAxes.add(axis)
                } else if (pressedAxes.remove(axis)) {
                    appendSwitches(current, axis.property, null)
                }
            }
            isPressDue = false
            lastPressAt = clock()
        }
        current.speedWanted?.let { appendSwitches(current, "TELESCOPE_SLEW_RATE", it) }
        current.speedWanted = null
        current.powerWanted?.let { appendSwitches(current, "MOTOR_POWER", if (it) "ON" else "OFF") }
        current.powerWanted = null
        current.trackingWanted?.let { appendSwitches(current, TRACKING, if (it) "TRACK_ON" else "TRACK_OFF") }
        current.trackingWanted = null
        current.parkWanted?.let { appendSwitches(current, PARKING, if (it) "PARK" else "UNPARK") }
        current.parkWanted = null
        if (current.isCheckWanted) {
            val device = current.mountName
            if (device == null) {
                append("<getProperties version='1.7'/>\n")
            } else {
                append("<getProperties version='1.7' device='${escape(device)}' name='CONNECTION'/>\n")
            }
            current.isCheckWanted = false
        }
    }

    /** Adds a command that turns [onMember] on and every other switch of the property off. */
    private fun StringBuilder.appendSwitches(current: Link, property: String, onMember: String?) {
        val device = current.mountName ?: return
        val members = current.mountProperty(property)?.values?.keys ?: return
        append("<newSwitchVector device='${escape(device)}' name='$property'>")
        for (member in members) {
            val value = if (member == onMember) "On" else "Off"
            append("<oneSwitch name='${escape(member)}'>$value</oneSwitch>")
        }
        append("</newSwitchVector>\n")
    }

    /** Makes text safe to put inside XML. */
    private fun escape(text: String) =
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&apos;")

    /** Takes in what the server said, then acts on the new state of the mount. */
    private fun receive(current: Link, elements: List<IndiElement>) {
        current.lastReceivedAt = clock()
        current.checkSentAt = null
        for (element in elements) receiveElement(current, element)
        publish()
        changed.signalAll()
    }

    /** Records one element, and applies the rules that follow from it. */
    private fun receiveElement(current: Link, element: IndiElement) {
        val device = element.attributes["device"] ?: return
        val name = element.attributes["name"]
        val message = element.attributes["message"]?.takeIf { it.isNotBlank() }
        val isDefinition = element.name.startsWith("def")
        when {
            element.name == "message" -> {
                if (device == current.mountName) current.lastMessage = message
                return
            }
            element.name == "delProperty" -> {
                if (name == null) {
                    current.devices.remove(device)
                    // The driver has ended. If it starts again, it must be asked to connect again.
                    if (device == current.mountName) current.hasAskedToConnect = false
                } else {
                    current.devices[device]?.remove(name)
                }
            }
            name == null || name !in USED_PROPERTIES -> return
            isDefinition -> define(current, device, name, element)
            element.name.startsWith("set") -> {
                val property = current.devices[device]?.get(name) ?: return
                element.attributes["state"]?.let { property.state = it }
                for (member in element.children) {
                    val memberName = member.attributes["name"] ?: continue
                    if (memberName in property.values) property.values[memberName] = member.text
                }
            }
            else -> return
        }
        // Where the mount points and stands is only shown. It must not reach the rules below, which stop moves.
        if (name in POSITION_PROPERTIES) return
        if (name == "TELESCOPE_MOTION_NS" && isDefinition && current.mountName == null) {
            current.mountName = device
            mountName = device
        }
        if (device != current.mountName) return
        if (element.name.startsWith("set") && name == "TELESCOPE_ABORT_MOTION" && current.hasSentAbort) {
            isAbortWanted = false
        }
        if (message != null) current.lastMessage = message
        if (element.name.startsWith("set") && name != null) applyState(current, name, element, message)
        applyMount(current, message)
    }

    /** Stores a property the server has just described. */
    private fun define(current: Link, device: String, name: String, element: IndiElement) {
        if (device !in current.devices && current.devices.size >= MAXIMUM_DEVICES) return
        val values = LinkedHashMap<String, String>()
        val labels = HashMap<String, String>()
        for (member in element.children) {
            val memberName = member.attributes["name"] ?: continue
            values[memberName] = member.text
            labels[memberName] = member.attributes["label"]?.takeIf { it.isNotBlank() } ?: memberName
        }
        current.devices.getOrPut(device) { HashMap() }[name] =
            Property(element.attributes["state"] ?: "Idle", values, labels)
    }

    /** Sets or clears [problem] from the state the mount gave a property it changed. */
    private fun applyState(current: Link, name: String, element: IndiElement, message: String?) {
        val state = element.attributes["state"] ?: return
        val isMotion = Axis.entries.any { it.property == name }
        if (state == "Alert" && (isMotion || name in awaitingSuccess)) {
            val reason = message ?: current.lastMessage ?: "the mount reported a problem"
            if (held.isNotEmpty()) dropHold(reason) else problem = reason
            awaitingSuccess = emptySet()
        } else if (name in awaitingSuccess && (state == "Ok" || state == "Busy")) {
            problem = null
            awaitingSuccess = emptySet()
        }
    }

    /** Applies the rules that depend on the whole state of the mount. */
    private fun applyMount(current: Link, message: String?) {
        for (axis in Axis.entries) {
            val property = current.mountProperty(axis.property) ?: continue
            if (axis !in pressedAxes && property.values.values.none { it == "On" }) unconfirmedAxes.remove(axis)
        }
        val connection = current.mountProperty("CONNECTION")
        if (!current.hasAskedToConnect && connection != null && !connection.isOn("CONNECT")) {
            current.hasAskedToConnect = true
            current.isConnectWanted = true
        }
        if (held.isNotEmpty()) {
            if (!current.isMountReady) dropHold(message ?: "the mount is not connected")
            else if (current.isMotorPowerOn == false) dropHold(message ?: "motor power is off")
        }
        if (isStopOwed && current.isMountReady) isStopWanted = true
    }

    /** Ends a held move after a failure, so that only a new press can move the mount again. */
    private fun dropHold(reason: String?) {
        held = emptySet()
        // A failure on one axis can leave the other turning, so stop both.
        isStopWanted = true
        if (reason != null) problem = reason
    }

    /** Rebuilds [status] from the state held here. */
    private fun publish() {
        val current = link?.takeIf { !isClosing }
        if (current == null) {
            mutableStatus.value = MountStatus(link = linkState, mountName = mountName)
            return
        }
        val speeds = current.mountProperty("TELESCOPE_SLEW_RATE")
        val isMotorPowerOn = current.isMotorPowerOn
        val moving = HashSet<Direction>()
        if (isMotorPowerOn != false) {
            for (direction in Direction.entries) {
                val axis = Axis.entries.first { it.positive == direction || it.negative == direction }
                if (current.mountProperty(axis.property)?.isOn("MOTION_${direction.name}") == true) moving.add(direction)
            }
        }
        // A mount that is not connected to its driver has no position to trust.
        val stars = current.mountProperty("EQUATORIAL_EOD_COORD")?.takeIf { current.isMountReady }
        val horizon = current.mountProperty("HORIZONTAL_COORD")?.takeIf { current.isMountReady }
        // Some drivers send no Alt and Az, so work them out from RA, Dec and the site.
        val computed = if (horizon == null) computedPosition(current, stars) else null
        mutableStatus.value = MountStatus(
            link = linkState,
            mountName = mountName,
            isMountReady = current.isMountReady,
            moving = moving,
            speeds = speeds?.values?.keys?.map { Speed(it, speeds.labels.getValue(it)) }.orEmpty(),
            selectedSpeedId = speeds?.values?.entries?.firstOrNull { it.value == "On" }?.key,
            isMotorPowerOn = isMotorPowerOn,
            isTracking = current.mountProperty(TRACKING)?.takeIf { current.isMountReady }?.isOn("TRACK_ON"),
            isParked = current.mountProperty(PARKING)?.takeIf { current.isMountReady }?.isOn("PARK"),
            problem = problem,
            rightAscensionHours = stars?.number("RA"),
            declinationDegrees = stars?.number("DEC"),
            altitudeDegrees = if (horizon != null) horizon.number("ALT") else computed?.altitudeDegrees,
            azimuthDegrees = if (horizon != null) horizon.number("AZ") else computed?.azimuthDegrees,
            site = site(current),
        )
    }

    /** Where the mount stands, or null. A driver that was never told says 0 and 0, which is in the sea. */
    private fun site(current: Link): Site? {
        val place = current.mountProperty("GEOGRAPHIC_COORD") ?: return null
        val latitude = place.number("LAT") ?: return null
        val longitude = place.number("LONG") ?: return null
        return Site(latitude, longitude).takeUnless { latitude == 0.0 && longitude == 0.0 }
    }

    /** Alt and Az from where the mount points and where it stands, or null if any part is missing. */
    private fun computedPosition(current: Link, stars: Property?): HorizontalPosition? {
        val site = current.mountProperty("GEOGRAPHIC_COORD") ?: return null
        return horizontalPosition(
            rightAscensionHours = stars?.number("RA") ?: return null,
            declinationDegrees = stars.number("DEC") ?: return null,
            latitudeDegrees = site.number("LAT") ?: return null,
            longitudeDegrees = site.number("LONG") ?: return null,
            utcMillis = utcMillis(),
        )
    }

    private companion object {
        const val MAXIMUM_DEVICES = 64
        const val TRACKING = "TELESCOPE_TRACK_STATE"
        const val PARKING = "TELESCOPE_PARK"
        val POSITION_PROPERTIES = setOf("EQUATORIAL_EOD_COORD", "HORIZONTAL_COORD", "GEOGRAPHIC_COORD")
        val USED_PROPERTIES = POSITION_PROPERTIES + setOf(
            "CONNECTION",
            "TELESCOPE_MOTION_NS",
            "TELESCOPE_MOTION_WE",
            "TELESCOPE_SLEW_RATE",
            "TELESCOPE_ABORT_MOTION",
            "MOTOR_POWER",
            TRACKING,
            PARKING,
        )
    }
}
