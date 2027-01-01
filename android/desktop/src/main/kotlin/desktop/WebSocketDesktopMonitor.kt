/*
 * Purpose: Watch the Astrometrics desktop app and drive its telescope, over the
 * same two web sockets and calls that the desktop's own screen uses.
 *
 * /ws/events pushes the status. /ws/rpc carries the calls. The two live and die
 * together. The phone key goes once in each opening request and is never written
 * to a log. The connection is not encrypted.
 *
 * Safety: a command is sent at once or not at all. Nothing is kept for a later
 * link, so nothing moves after a reconnect until the user presses again.
 */
package org.astrometrics.remote.desktop

import java.net.InetAddress
import java.net.Proxy
import java.util.concurrent.TimeUnit
import java.util.logging.Logger
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.put
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.astrometrics.remote.desktop.wire.AppJob
import org.astrometrics.remote.desktop.wire.HandoffState
import org.astrometrics.remote.desktop.wire.JobQueryResult
import org.astrometrics.remote.desktop.wire.ObservationSchedule
import org.astrometrics.remote.desktop.wire.ObservatorySourceState
import org.astrometrics.remote.desktop.wire.SafetyStatus
import org.astrometrics.remote.desktop.wire.SessionState
import org.astrometrics.remote.desktop.wire.StackIdentificationState
import org.astrometrics.remote.desktop.wire.SystemState
import org.astrometrics.remote.desktop.wire.TargetCameraIndex
import org.astrometrics.remote.desktop.wire.TargetPicture
import org.astrometrics.remote.desktop.wire.TargetTransfer
import org.astrometrics.remote.desktop.wire.ViewerImage
import org.astrometrics.remote.mount.CommandFailure
import org.astrometrics.remote.mount.CommandsOff
import org.astrometrics.remote.mount.CommandsOffKind
import org.astrometrics.remote.mount.Direction
import org.astrometrics.remote.mount.FailureKind
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountCommand
import org.astrometrics.remote.mount.MountConnection
import org.astrometrics.remote.mount.MountStatus
import org.astrometrics.remote.mount.Speed

/** The close code the desktop uses for a wrong or replaced phone key. */
private const val CLOSE_KEY_REFUSED = 4401

/** The largest message accepted. A status with a long guiding history stays far below. */
private const val MAXIMUM_MESSAGE_BYTES = 8L * 1024 * 1024

/** The same for an answer. The last picture comes twice in one message, about 8 million bytes for a 9 megapixel camera. */
private const val MAXIMUM_ANSWER_BYTES = 24L * 1024 * 1024

/** The desktop's words while a picture is taken or read out. */

/** The longest side of a stack's picture: enough to zoom in on a phone, and far below the largest answer in color. */
private const val STACK_PICTURE_PIXELS = 1_400

private const val MILLIS_PER_SECOND = 1_000

/** Said in place of the desktop's own words when it cannot be reached. */
private const val NOT_REACHABLE = "The desktop cannot be reached."

/** Said once for every job that ends. It is the only sign of that. */
private const val JOB_ENDED_EVENT = "job:ended"

/** The events after which tonight's plan is read again. */
private val PLAN_EVENTS = setOf("plan:changed", "observations:changed", "library:changed", JOB_ENDED_EVENT, FRAMES_EVENT)

/** Goes to Android's own log. */
private val log = Logger.getLogger("DesktopMonitor")

/** The reason of a [org.astrometrics.remote.mount.CommandFailure] for a move that would come too close to the Sun. */
const val NEAR_SUN = "near_sun"

/** How many times longer than usual the phone waits for a plan before it asks again. The desktop gives up after a minute. */
private const val LOST_AFTER_ANSWER_TIMES = 6

/** Said when new pictures are in the library. */
private const val FRAMES_EVENT = "library:frames_updated"

/** While the night runs, the plan is also read at every so many refreshes, as not all progress is told. */
private const val REFRESHES_PER_PLAN = 6

/** The desktop's slew rates, by its own numbers. */
private val SPEEDS = listOf(Speed("0", "Guide"), Speed("1", "Center"), Speed("2", "Find"), Speed("3", "Max"))

/** The speed the desktop's own slider starts at. */
private const val DEFAULT_SPEED_ID = "2"

/**
 * An error answer.
 *
 * @property reason The desktop's code for why it refused a move, or null.
 * @property message What went wrong, in the desktop's words, or null.
 * @property isSuperseded True when a stop reached the desktop first, so a motion call was rightly left undone.
 * @property isUnreadable True when it is no error of the desktop, but an answer that this app cannot read.
 */
private class RpcError(
    val reason: String?,
    val message: String?,
    val isSuperseded: Boolean,
    val isUnreadable: Boolean = false,
)

/**
 * A call waiting for its answer.
 *
 * @property dueMillis When the answer should be there at the latest, or null when it may take its time.
 */
private class PendingCall(
    val method: String,
    val command: MountCommand?,
    val dueMillis: Long?,
    val onAnswer: (result: JsonElement?, error: RpcError?) -> Unit,
)

/** The answer or event in its type. A field that is missing raises a SerializationException. */
private inline fun <reified T> decode(json: JsonElement?): T = wireJson.decodeFromJsonElement<T>(json ?: JsonNull)

/** Logs what could not be read, and gives the error to handle it as: a call that failed, without words. */
private fun unreadable(exception: SerializationException): RpcError {
    log.warning("The desktop sent what this app cannot read: ${exception.message}")
    return RpcError(null, null, isSuperseded = false, isUnreadable = true)
}

/** What an event carries, or null when it cannot be read. What was heard before then stays. */
private inline fun <reified T> payload(event: JsonObject): T? = try {
    decode<T>(event["payload"])
} catch (exception: SerializationException) {
    unreadable(exception)
    null
}

/** Reads a message as a JSON object, or null when it is something else. */
private fun parseObject(text: String): JsonObject? = try {
    Json.parseToJsonElement(text) as? JsonObject
} catch (exception: IllegalArgumentException) {
    null
}

/**
 * A [DesktopMonitor] that uses the OkHttp library.
 *
 * All changes run one at a time on [scope], in the order asked, so no locks are
 * needed and calls leave in that order.
 *
 * @param elapsedMillis A clock that only moves forward, for measuring silence.
 *   On a phone it must keep counting while the phone sleeps.
 * @param wallMillis The time of day.
 * @param savedAddress The desktop's IPv4 address, tried after its name, or null.
 * @param lookupName Asks the network what a name leads to. Tests replace it.
 */
class WebSocketDesktopMonitor(
    private val host: String,
    private val port: Int,
    private val phoneKey: String,
    private val timings: MonitorTimings = MonitorTimings(),
    private val elapsedMillis: () -> Long = { System.nanoTime() / 1_000_000 },
    private val wallMillis: () -> Long = System::currentTimeMillis,
    savedAddress: String? = null,
    lookupName: (String) -> List<InetAddress> = { InetAddress.getAllByName(it).toList() },
) : DesktopMonitor {
    private val statusState = MutableStateFlow(MonitorStatus())
    override val status: StateFlow<MonitorStatus> = statusState.asStateFlow()

    private val mountState = MutableStateFlow(MountStatus())
    override val mount: MountConnection = BackendMount()

    private val planState = MutableStateFlow<NightPlan?>(null)
    private val imageState = MutableStateFlow<LastImage?>(null)
    override val night: DesktopNight = BackendNight()

    private val targetsState = MutableStateFlow<List<LibraryTarget>?>(null)
    private val processingState = MutableStateFlow<ProcessingState?>(null)
    override val processing: DesktopProcessing = BackendProcessing()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO.limitedParallelism(1))
    private var events: WebSocket? = null
    private var calls: WebSocket? = null
    private var isCallsOpen = false
    private var retryJob: Job? = null
    private var refreshJob: Job? = null
    private var failureCount = 0
    private var lastSignOfLifeMillis = 0L
    private var lastCallId = 0
    private val pending = HashMap<Int, PendingCall>()

    // What the desktop has said on the present link, or on the last one.
    private var link = MonitorLink.DISCONNECTED
    private var telescope: DesktopTelescope? = null
    private var isReportFresh = false

    /** False after a report that could not be read. What is shown is then the one before. */
    private var isReportReadable = true
    private var alerts: List<DesktopAlert>? = null

    // The desktop decides about the session.
    private var session: DesktopSession? = null
    private var jobs = emptyList<DesktopJob>()

    /** The work on the shown target when the link was lost. Its end may have been missed. */
    private var lostJobIds = emptySet<String>()

    /** The target and kind of the failed job whose reason is shown, or null. */
    private var failedWork: Pair<String, String>? = null
    private var safety: SafetyStatus? = null
    private var source: ObservatorySourceState? = null
    private var heardAtMillis: Long? = null
    private var wasSessionRunning = false

    // What the user has asked for.
    private var heldDirection: String? = null
    private var heldDirections = emptySet<Direction>()
    private var repeatJob: Job? = null
    private var holdNumber = 0
    private var selectedSpeedId = DEFAULT_SPEED_ID

    /** False until this link has set the speed. The desktop does not say which one is in use. */
    private var isSpeedSet = false
    private var failure: CommandFailure? = null
    private var isAlignmentAsked = false

    // Tonight.
    private var plan: ObservationSchedule? = null
    private var isPlanAsked = false
    private var planDueMillis = 0L

    /** True after an error instead of a plan. What is shown is then the one before. */
    private var isPlanMissed = false

    /** The button of the night whose answer is awaited. Shown at once, because an answer can take seconds. */
    private var nightAsked: NightRequest? = null
    private var isPlanStale = false

    /** True while the answer to a new order is awaited. */
    private var isOrderAsked = false
    private var refreshCount = 0
    private var isImageAsked = false
    private var isImageStale = true

    /** Raised by every stop, so that an alignment still being prepared is not started after it. */
    private var stopCount = 0

    private val baseClient = OkHttpClient.Builder()
        .pingInterval(timings.pingIntervalMillis, TimeUnit.MILLISECONDS)
        // The key must only ever go to the desktop itself.
        .proxy(Proxy.NO_PROXY)
        .dns(HostThenAddressDns(host, savedAddress, timings.lookupTimeoutMillis, lookupName))
        .followRedirects(false)
        .addInterceptor(Interceptor { chain -> chain.proceed(withoutCompression(chain.request())) })
        .build()

    override fun connect() {
        scope.launch {
            if (events != null || retryJob != null) return@launch
            open(MonitorLink.CONNECTING)
        }
        // The picture is fetched when somebody begins to look at it.
        scope.launch {
            imageState.subscriptionCount.map { it > 0 }.distinctUntilChanged().collect { refreshImage() }
        }
        // The times of a plan that nobody looked at may be old.
        scope.launch {
            planState.subscriptionCount.map { it > 0 }.distinctUntilChanged().collect { isWatched -> if (isWatched) refreshPlan() }
        }
    }

    override fun close() {
        scope.launch {
            endHold()
            // A close, unlike a cancel, first sends what is waiting, such as that stop.
            calls?.close(1000, null)
            calls = null
            dropSockets()
            link = MonitorLink.DISCONNECTED
            publish()
            scope.cancel()
        }
    }

    override fun checkNow() {
        scope.launch {
            val silentMillis = elapsedMillis() - lastSignOfLifeMillis
            when (link) {
                MonitorLink.CONNECTED ->
                    if (silentMillis > timings.pingIntervalMillis) open(MonitorLink.CONNECTING)
                MonitorLink.RETRYING -> open(MonitorLink.RETRYING)
                else -> Unit
            }
        }
    }

    /** Drops any old sockets and opens new ones. */
    private fun open(newLink: MonitorLink) {
        dropSockets()
        link = newLink
        publish()
        try {
            events = openSocket("ws/events")
            calls = openSocket("ws/rpc", MAXIMUM_ANSWER_BYTES)
        } catch (exception: IllegalArgumentException) {
            // The saved address cannot be used. The message is not logged, as it could hold the key.
            lose(MonitorLink.RETRYING)
        }
    }

    /** Opens one socket. The request carries the key and no Origin header. */
    private fun openSocket(path: String, maximumBytes: Long = MAXIMUM_MESSAGE_BYTES): WebSocket {
        val limit = ReceiveLimit(maximumBytes)
        val client = baseClient.newBuilder().socketFactory(LimitedSocketFactory(limit)).build()
        val address = HttpUrl.Builder().scheme("http").host(host).port(port).addPathSegments(path).build()
        val request = Request.Builder().url(address).header("Authorization", "Bearer $phoneKey").build()
        return client.newWebSocket(request, Listener(limit))
    }

    /** Forgets the sockets and everything that belongs to them, any held arrow included. */
    private fun dropSockets() {
        retryJob?.cancel()
        retryJob = null
        refreshJob?.cancel()
        refreshJob = null
        repeatJob?.cancel()
        repeatJob = null
        // The desktop stops a held move by itself when the socket closes.
        heldDirection = null
        heldDirections = emptySet()
        events?.cancel()
        events = null
        calls?.cancel()
        calls = null
        isCallsOpen = false
        isSpeedSet = false
        isReportFresh = false
        isAlignmentAsked = false
        isPlanAsked = false
        isPlanMissed = false
        nightAsked = null
        isOrderAsked = false
        isImageAsked = false
        isImageStale = true
        pending.values.lastOrNull { it.command != null }?.command?.let {
            failure = CommandFailure(it, FailureKind.NO_ANSWER)
        }
        pending.clear()
        processingState.value?.targetId?.let { shown ->
            lostJobIds += jobs.filter { it.targetName == shown }.map { it.id }
        }
        safety = null
        source = null
    }

    /** Handles a link that ended. A refusal stops all retries. */
    private fun lose(newLink: MonitorLink) {
        dropSockets()
        link = newLink
        publish()
        if (newLink != MonitorLink.RETRYING) return
        val delayMillis = timings.retryDelayMillis(failureCount)
        failureCount += 1
        retryJob = scope.launch {
            delay(delayMillis)
            // Forget this job first, so that opening does not cancel the job it is running in.
            retryJob = null
            open(MonitorLink.RETRYING)
        }
    }

    /**
     * Sends one call, or returns false when the link is not up.
     *
     * @param isShort True for a question that is usually answered at once.
     */
    private fun call(
        method: String,
        params: JsonObject = JsonObject(emptyMap()),
        command: MountCommand? = null,
        isShort: Boolean = false,
        onAnswer: (result: JsonElement?, error: RpcError?) -> Unit = { _, _ -> },
    ): Boolean {
        val socket = calls?.takeIf { isCallsOpen } ?: return false
        val id = ++lastCallId
        val message = buildJsonObject {
            put("id", id)
            put("method", method)
            put("params", params)
        }
        pending[id] = PendingCall(method, command, if (isShort) elapsedMillis() + timings.answerMillis else null, onAnswer)
        val isSent = socket.send(message.toString())
        if (!isSent) pending.remove(id)
        return isSent
    }

    /**
     * As [call], with the answer read in its type. One that does not fit counts as a failed call, as a
     * refusal does.
     */
    private inline fun <reified T> read(
        method: String,
        params: JsonObject = JsonObject(emptyMap()),
        command: MountCommand? = null,
        isShort: Boolean = false,
        crossinline onAnswer: (answer: T?, error: RpcError?) -> Unit,
    ): Boolean = call(method, params, command, isShort) { result, refused ->
        var error = refused
        var answer: T? = null
        if (refused == null) {
            try {
                answer = decode<T>(result)
            } catch (exception: SerializationException) {
                error = unreadable(exception)
            }
        }
        onAnswer(answer, error)
    }

    /** Sends what the user asked for. A false answer or an error becomes the failure to show. */
    private fun command(
        command: MountCommand,
        method: String,
        params: JsonObject = JsonObject(emptyMap()),
        onAnswer: (JsonElement?) -> Unit = {},
        onDone: () -> Unit = {},
    ) {
        failure = null
        val isSent = call(method, params, command) { result, refused ->
            var error = refused
            // An answer that cannot be read is told, too.
            try {
                onAnswer(result)
            } catch (exception: SerializationException) {
                error = unreadable(exception)
            }
            if (error != null || result?.toString() == "false") {
                val isUnreadable = error?.isUnreadable == true
                if (error?.isSuperseded != true) {
                    val kind = if (isUnreadable) FailureKind.UNREADABLE else FailureKind.REFUSED
                    failure = CommandFailure(command, kind, error?.reason, error?.message)
                }
                if (command == MountCommand.ALIGNMENT_START) isAlignmentAsked = false
                // It may have been done all the same.
                if (isUnreadable) onDone()
            } else {
                onDone()
            }
            publish()
        }
        if (!isSent) failure = CommandFailure(command, FailureKind.NOT_SENT)
        publish()
    }

    /** Asks for what the desktop does not push. */
    private fun refresh() {
        read<SafetyStatus>("observatory:safety_status", isShort = true) { status, _ ->
            safety = status
            publish()
        }
        read<ObservatorySourceState>("observatory:get_source", isShort = true) { state, _ ->
            source = state
            publish()
        }
        val isPlanLost = isPlanAsked && elapsedMillis() > planDueMillis + timings.answerMillis * LOST_AFTER_ANSWER_TIMES
        if (isPlanLost) isPlanAsked = false
        if (isPlanLost || isPlanMissed || session?.isGoing == true && refreshCount++ % REFRESHES_PER_PLAN == 0) refreshPlan()
    }

    /** Reads tonight's plan. A change while the answer is awaited has it read once more. */
    private fun refreshPlan() {
        isPlanStale = isPlanAsked
        if (isPlanAsked) return
        planDueMillis = elapsedMillis() + timings.answerMillis
        isPlanAsked = read<ObservationSchedule?>("plan:current_schedule") { schedule, error ->
            isPlanAsked = false
            isPlanMissed = error != null
            // One read before a new order was saved would show the old order again.
            if (error == null && !isOrderAsked) {
                plan = schedule
            }
            publish()
            if (isPlanStale) refreshPlan()
        }
    }

    /** Fetches the last picture if there may be a newer one and somebody is looking. */
    private fun refreshImage() {
        if (isImageAsked || !isImageStale || imageState.subscriptionCount.value == 0) return
        isImageAsked = read<ViewerImage?>("images:last") { image, error ->
            isImageAsked = false
            if (error == null) imageState.value = image?.let(::readLastImage) ?: imageState.value
            refreshImage()
        }
        if (isImageAsked) isImageStale = false
    }

    /** Takes in one pushed event. */
    private fun receiveEvent(message: JsonObject) {
        if (message.text("type") != "UI_EVENT") return
        val action = message.text("action")
        if (action in PLAN_EVENTS) refreshPlan()
        if (action == FRAMES_EVENT) {
            isImageStale = true
            refreshImage()
        }
        when (action) {
            "system_state_update" -> receiveState(payload<SystemState>(message))
            JOB_ENDED_EVENT -> jobEnded(payload<AppJob>(message) ?: return)
        }
    }

    /** Takes in the desktop's status, which is always whole, or null for one that cannot be read. */
    private fun receiveState(state: SystemState?) {
        isReportReadable = state != null
        if (state == null) {
            publish()
            return
        }
        telescope = readTelescope(state.telescope)
        // Null while the desktop has just started, and does not know yet.
        alerts = state.alerts?.let(::readAlerts)
        jobs = state.processing.mapNotNull { it.toDesktopJob() }
        receiveSession(state.session?.let(::readSession))
        isReportFresh = true
        heardAtMillis = wallMillis()
        if (state.telescope.alignmentActive == true) isAlignmentAsked = false
        publish()
    }

    /**
     * Takes in the session. The plan's numbers are read again when it has gone on.
     *
     * @param now Null for a moment after the desktop has started. Then nothing is known, and no button is offered.
     */
    private fun receiveSession(now: DesktopSession?) {
        val before = session
        session = now
        // The step, too: with it a setup in the plan begins or ends.
        val hasGoneOn = before?.phase != now?.phase || before?.targetId != now?.targetId ||
            before?.step != now?.step || before?.stepLabel != now?.stepLabel ||
            before?.exposure?.copy(secondsLeft = 0) != now?.exposure?.copy(secondsLeft = 0)
        if (hasGoneOn) refreshPlan()
    }

    /** Takes in one answer. */
    private fun receiveAnswer(message: JsonObject) {
        val id = message.text("id")?.toIntOrNull() ?: return
        val call = pending.remove(id) ?: return
        // An earlier one of the same short questions whose answer was lost no longer counts.
        if (call.dueMillis != null) pending.entries.removeAll { it.key < id && it.value.method == call.method }
        val error = message.child("error")
        call.onAnswer(message["result"], error?.let {
            RpcError(refusalReason(it), it.text("message"), isSuperseded(it))
        })
    }

    /** The desktop's code for why, or [NEAR_SUN] when it wants a solar filter confirmed. */
    private fun refusalReason(error: JsonObject): String? {
        val details = error.child("details")
        return if (details?.text("confirm") == "solar_filter") NEAR_SUN else details?.text("reason")
    }

    /** Whether the desktop marked this error as one that a stop caused. */
    private fun isSuperseded(error: JsonObject): Boolean =
        (error.child("details")?.get("superseded") as? JsonPrimitive)?.content == "true"

    /** May this app command this part? The same rule as useCommandAvailability.ts, with its reason. */
    private fun commandsOff(capability: String): CommandsOff? {
        val from = source
        val isSettled = from != null && !from.starting && from.ready
        val isAuthoritative = safety?.delegationPolicy?.capabilityDelegations.orEmpty()
            .any { it.capability == capability && it.state == "AUTHORITATIVE" }
        val isFailed = from?.failed == true
        if (isAuthoritative && isSettled && !isFailed) return null
        val isSimulator = (from?.launch?.get("live_hardware") as? JsonPrimitive)?.booleanOrNull == false
        return when {
            // One that is ready and still may not be commanded is run by other software, as a real telescope can be.
            isSimulator && (!isSettled || isFailed) -> CommandsOff(CommandsOffKind.SIMULATOR)
            safety == null -> CommandsOff(CommandsOffKind.CHECKING)
            else -> CommandsOff(CommandsOffKind.OTHER_SOFTWARE)
        }
    }

    /** Rebuilds both statuses from what is known here. */
    private fun publish() {
        if (link != MonitorLink.KEY_REFUSED && isReportFresh && isCallsOpen) link = MonitorLink.CONNECTED
        val telescope = telescope
        val message = telescope?.let { MonitorMessage(it, jobs, alerts, session) }
        val isLocked = session?.areControlsLocked == true
        // While the telescope is out of reach, the desktop does not say whether the session goes on.
        // One that has no lock on the controls is over in any case.
        session?.takeIf { link == MonitorLink.CONNECTED && (it.phase != SessionPhase.OFFLINE || !it.areControlsLocked) }
            ?.let { wasSessionRunning = it.isGoing }
        val now = elapsedMillis()
        val isAnswering = pending.values.none { it.dueMillis != null && it.dueMillis < now }
        statusState.value = MonitorStatus(link, message, heardAtMillis, wasSessionRunning, isAnswering, isReportReadable)

        val nightPlan = readNight(plan, session ?: DesktopSession(SessionPhase.IDLE))
        planState.value = nightPlan?.copy(
            asked = nightAsked,
            isOld = isPlanMissed || isPlanAsked && planDueMillis < now,
            canReorder = nightPlan.canReorder && !isOrderAsked && link == MonitorLink.CONNECTED,
        )

        val mountOff = if (link == MonitorLink.CONNECTED) commandsOff("MOUNT_CONTROL") else null
        val tracking = telescope?.tracking
        mountState.value = MountStatus(
            link = when (link) {
                MonitorLink.CONNECTING -> LinkState.CONNECTING
                MonitorLink.CONNECTED -> LinkState.CONNECTED
                MonitorLink.RETRYING -> LinkState.RETRYING
                else -> LinkState.DISCONNECTED
            },
            isMountReady = telescope?.isConnected == true,
            moving = heldDirections,
            speeds = if (telescope == null) emptyList() else SPEEDS,
            selectedSpeedId = selectedSpeedId,
            isTracking = tracking?.let { it == "Tracking" },
            // Parked at the wrong place is neither parked nor unparked.
            isParked = tracking?.takeIf { it != "Parked elsewhere" }?.let { it == "Parked" },
            hasTracking = telescope != null,
            hasPark = telescope != null,
            isAligning = telescope?.let { isAlignmentAsked || it.alignmentActive == true },
            commandsOff = mountOff,
            isSessionRunning = link == MonitorLink.CONNECTED && isLocked,
            alignmentOff = if (link == MonitorLink.CONNECTED) commandsOff("PLATE_SOLVE_ALIGNMENT") else null,
            failure = failure,
        )
    }

    /** Sends a press or a release of a direction, as the desktop's pad does. */
    private fun move(direction: String, isStart: Boolean) {
        val params = buildJsonObject {
            put("direction", direction)
            put("start", isStart)
        }
        val hold = holdNumber
        call("telescope:manual_move", params) { result, error ->
            // An answer about an earlier hold says nothing about this one.
            val isThisHold = isStart && hold == holdNumber && heldDirection == direction
            if (isThisHold && (error != null || result?.toString() == "false")) {
                if (error?.isSuperseded != true) {
                    failure = CommandFailure(MountCommand.MOVE, FailureKind.REFUSED, error?.reason)
                }
                endHold()
                publish()
            }
        }
    }

    /** Releases the held direction, if any. */
    private fun endHold() {
        repeatJob?.cancel()
        repeatJob = null
        val direction = heldDirection ?: return
        heldDirection = null
        heldDirections = emptySet()
        move(direction, isStart = false)
    }

    /** Starts holding these directions. A corner is one direction for the desktop, such as "NW". */
    private fun startHold(directions: Set<Direction>) {
        val northSouth = listOf(Direction.NORTH, Direction.SOUTH).singleOrNull { it in directions }
        val westEast = listOf(Direction.WEST, Direction.EAST).singleOrNull { it in directions }
        val direction = listOfNotNull(northSouth, westEast).joinToString("") { it.name.take(1) }
        if (direction.isEmpty() || direction == heldDirection || !mountState.value.canMove) return
        endHold()
        failure = null
        // The first press sets the speed the screen shows, so that the two always agree.
        if (!isSpeedSet) sendSpeed(selectedSpeedId)
        holdNumber++
        heldDirection = direction
        heldDirections = directions.toSet()
        move(direction, isStart = true)
        repeatJob = scope.launch {
            while (true) {
                delay(timings.repeatPressMillis)
                // While earlier messages still wait to leave, none is added: the desktop then stops by itself.
                if (calls?.queueSize() == 0L) move(direction, isStart = true)
            }
        }
        publish()
    }

    /** Sets how fast the arrows move the telescope, and shows it once the desktop has done it. */
    private fun sendSpeed(id: String) {
        val rate = id.toIntOrNull() ?: return
        command(MountCommand.SPEED, "telescope:set_slew_rate", buildJsonObject { put("rate_index", rate) }) {
            selectedSpeedId = id
            isSpeedSet = true
        }
    }

    /** Does what the desktop's Start Alignment button does: the picked target, its coordinates, then the start. */
    private fun align() {
        if (isAlignmentAsked) return
        failure = null
        val stopsBefore = stopCount

        /** Gives up, with something to show. */
        fun fail(kind: FailureKind, reason: String? = null) {
            isAlignmentAsked = false
            failure = CommandFailure(MountCommand.ALIGNMENT_START, kind, reason)
            publish()
        }

        isAlignmentAsked = true
        val isSent = read<HandoffState>("handoff:get_state", command = MountCommand.ALIGNMENT_START) { state, stateError ->
            val targetId = state?.selectedTarget?.ifEmpty { null }
            when {
                stopCount != stopsBefore -> Unit
                stateError != null -> fail(FailureKind.REFUSED, stateError.reason)
                targetId == null -> fail(FailureKind.NO_TARGET)
                else -> {
                    val params = buildJsonObject {
                        put("target_id", targetId)
                        put("detail", "summary")
                    }
                    read<TargetTransfer?>("target:get", params, MountCommand.ALIGNMENT_START) { target, error ->
                        val rightAscension = target?.ra?.ifEmpty { null }
                        val declination = target?.dec?.ifEmpty { null }
                        when {
                            stopCount != stopsBefore -> Unit
                            error != null -> fail(FailureKind.REFUSED, error.reason)
                            rightAscension == null || declination == null ->
                                fail(FailureKind.NO_COORDINATES)
                            else -> command(
                                MountCommand.ALIGNMENT_START,
                                "telescope:alignment_start",
                                buildJsonObject {
                                    put("target_ra", rightAscension)
                                    put("target_dec", declination)
                                },
                            )
                        }
                    }
                }
            }
        }
        if (!isSent) fail(FailureKind.NOT_SENT) else publish()
    }

    /** The desktop's telescope as the screens see any telescope. */
    private inner class BackendMount : MountConnection {
        override val status: StateFlow<MountStatus> = mountState.asStateFlow()

        override fun connect() = this@WebSocketDesktopMonitor.connect()

        override fun close() = this@WebSocketDesktopMonitor.close()

        override fun hold(directions: Set<Direction>) {
            scope.launch {
                if (directions.isEmpty()) {
                    endHold()
                    publish()
                } else {
                    startHold(directions)
                }
            }
        }

        override fun stopEverything() {
            scope.launch {
                stopCount++
                isAlignmentAsked = false
                // The abort ends every move, so no release is needed before it.
                repeatJob?.cancel()
                repeatJob = null
                heldDirection = null
                heldDirections = emptySet()
                command(MountCommand.STOP, "telescope:abort_motion")
            }
        }

        override fun setSpeed(id: String) {
            scope.launch {
                sendSpeed(id)
            }
        }

        /** The desktop has no motor power switch. */
        override fun setMotorPower(isOn: Boolean) = Unit

        override fun setTracking(isOn: Boolean) {
            scope.launch {
                val command = if (isOn) MountCommand.TRACKING_ON else MountCommand.TRACKING_OFF
                command(command, "telescope:set_tracking", buildJsonObject { put("enabled", isOn) })
            }
        }

        override fun setParked(isParked: Boolean) {
            scope.launch {
                if (isParked) {
                    command(MountCommand.PARK, "telescope:park")
                } else {
                    command(MountCommand.UNPARK, "telescope:unpark")
                }
            }
        }

        override fun startAlignment() {
            scope.launch { align() }
        }

        override fun stopAlignment() {
            scope.launch {
                stopCount++
                isAlignmentAsked = false
                failure = null
                // "False" only means that none was running.
                val isSent = call("telescope:alignment_stop", command = MountCommand.ALIGNMENT_STOP) { _, error ->
                    if (error != null && !error.isSuperseded) {
                        failure = CommandFailure(MountCommand.ALIGNMENT_STOP, FailureKind.REFUSED, error.reason)
                        publish()
                    }
                }
                if (!isSent) {
                    failure = CommandFailure(MountCommand.ALIGNMENT_STOP, FailureKind.NOT_SENT)
                }
                publish()
            }
        }
    }

    /** Changes what is shown of a target, unless another one was chosen meanwhile. */
    private fun changeProcessing(targetId: String, change: (ProcessingState) -> ProcessingState) {
        val shown = processingState.value
        if (shown?.targetId == targetId) processingState.value = change(shown)
    }

    /** Fetches a target's newest picture, and then what astrometry found in it. */
    private fun loadStack(targetId: String) {
        fun params(vararg values: Pair<String, String>) = buildJsonObject {
            put("target_id", targetId)
            for ((name, value) in values) put(name, value)
        }

        fun give(stack: StackPicture?, error: RpcError?) = changeProcessing(targetId) {
            val problem = error?.message ?: it.problem
            // After a call that failed, the picture that is shown stays.
            if (stack == null && error != null) {
                it.copy(isLoading = false, problem = problem)
            } else {
                it.copy(isLoading = false, stack = stack, marks = null, problem = problem)
            }
        }
        read<List<TargetPicture>>("images:list_pictures", params()) { pictures, listError ->
            // The newest comes first.
            val newest = pictures?.firstOrNull()
            if (newest == null) {
                give(null, listError)
                return@read
            }
            val picture = buildJsonObject {
                put("path", newest.path)
                put("maxdim", STACK_PICTURE_PIXELS)
            }
            read<ViewerImage>("images:convert_fits", picture) { drawn, drawError ->
                val bytes = drawn?.let { readPicture(it.imageData) }
                val madeAt = (newest.madeTime * MILLIS_PER_SECOND).toLong()
                give(bytes?.let { StackPicture(newest.stackPath, madeAt, it) }, drawError)
                if (bytes == null) return@read
                val marked = params("stack_path" to newest.stackPath)
                read<StackIdentificationState>("analysis:get_stack_identification", marked) { found, error ->
                    changeProcessing(targetId) {
                        it.copy(marks = readMarks(found?.identification), problem = error?.message ?: it.problem)
                    }
                }
            }
        }
    }

    /** A job has ended. When it worked on the shown target, tells why it failed or fetches what it made. */
    private fun jobEnded(job: AppJob) {
        jobs = jobs.filterNot { it.id == job.id }
        val targetId = processingState.value?.targetId
        val told = job.toDesktopJob()
        // Only the jobs that the phone tells of change what it shows.
        if (targetId != null && told?.targetName == targetId) {
            if (job.status == "failed") {
                failedWork = targetId to told.type
                changeProcessing(targetId) { it.copy(problem = told.message) }
            } else {
                // The same work has succeeded, so its failure no longer counts.
                if (job.status == "completed" && failedWork == targetId to told.type) {
                    failedWork = null
                    changeProcessing(targetId) { it.copy(problem = null) }
                }
                loadStack(targetId)
            }
        }
        publish()
    }

    /** Asks once whether work failed while the link was down, as that is not said again. */
    private fun readLostJob(id: String) {
        read<JobQueryResult>("jobs:query", buildJsonObject { put("job_id", id) }) { answer, _ ->
            answer?.job?.takeIf { it.status == "failed" }?.let(::jobEnded)
        }
    }

    /** Image processing, through the calls of the desktop's own buttons. */
    private inner class BackendProcessing : DesktopProcessing {
        override val targets: StateFlow<List<LibraryTarget>?> = targetsState.asStateFlow()
        override val state: StateFlow<ProcessingState?> = processingState.asStateFlow()

        override fun refreshTargets() {
            scope.launch {
                read<List<TargetTransfer>>("target:get", buildJsonObject { put("detail", "summary") }) { found, _ ->
                    if (found == null) return@read
                    read<TargetCameraIndex>("target:get_camera_index") { index, _ ->
                        targetsState.value = readTargets(found, index)
                    }
                }
            }
        }

        override fun choose(targetId: String) {
            scope.launch {
                if (processingState.value?.targetId == targetId) return@launch
                processingState.value = ProcessingState(targetId)
                loadStack(targetId)
            }
        }

        override fun start(work: ProcessingWork) = ask(
            when (work) {
                ProcessingWork.ANALYSIS -> "analysis:analyze_image"
                ProcessingWork.STACKING -> "processing:stack"
            },
        )

        override fun cancel(work: ProcessingWork) = ask(
            when (work) {
                ProcessingWork.ANALYSIS -> "analysis:cancel"
                ProcessingWork.STACKING -> "processing:cancel"
            },
        )

        /** Makes a call about the chosen target, and shows why when it is refused. */
        private fun ask(method: String) {
            scope.launch {
                val targetId = processingState.value?.targetId ?: return@launch
                changeProcessing(targetId) { it.copy(problem = null) }
                val isSent = call(method, buildJsonObject { put("target_id", targetId) }) { _, error ->
                    if (error != null) changeProcessing(targetId) { it.copy(problem = error.message) }
                }
                if (!isSent) changeProcessing(targetId) { it.copy(problem = NOT_REACHABLE) }
            }
        }
    }

    /** Has the desktop take tonight's observations in another order. */
    private fun saveOrder(ids: List<String>) {
        val before = plan ?: return
        if (isOrderAsked) return
        val changed = inOrder(before, ids)
        // Shown at once, and taken back if the desktop refuses.
        plan = changed
        isOrderAsked = true
        val params = buildJsonObject {
            put("night", before.night)
            put("observation_ids", JsonArray(changed.observations.map { JsonPrimitive(it.id) }))
            // Refused when the plan has changed meanwhile, so that nothing new is lost.
            put("expected_revision", before.revision)
        }
        command(MountCommand.NIGHT_REORDER, "plan:edit_schedule", params, onAnswer = { answer ->
            isOrderAsked = false
            plan = before
            refreshPlan()
            // Only the new version number is taken from the answer. The plan itself is read again.
            if (answer != null) plan = changed.copy(revision = decode<ObservationSchedule>(answer).revision)
        })
        if (failure?.kind == FailureKind.NOT_SENT) {
            isOrderAsked = false
            plan = before
            publish()
        }
    }

    /** Tonight on the desktop, through the calls of its own buttons. */
    private inner class BackendNight : DesktopNight {
        override val plan: StateFlow<NightPlan?> = planState.asStateFlow()
        override val lastImage: StateFlow<LastImage?> = imageState.asStateFlow()

        override fun start(confirmed: StartChecks) =
            ask(
                NightRequest.START,
                MountCommand.NIGHT_START,
                "sequencer:begin",
                buildJsonObject {
                    if (confirmed.isInDaylight) put("in_daylight", true)
                    if (confirmed.needsSolarFilter) put("solar_filter_attached", true)
                },
            )

        override fun pause() = ask(NightRequest.PAUSE, MountCommand.NIGHT_PAUSE, "sequencer:pause")

        override fun nextTarget(targetId: String?) =
            ask(
                NightRequest.NEXT_TARGET,
                MountCommand.NIGHT_SKIP,
                "sequencer:skip",
                buildJsonObject { targetId?.let { put("target_id", it) } },
            )

        override fun stop(park: Boolean) =
            // Told apart, because a stop that did not park needs the user.
            ask(
                NightRequest.STOP,
                if (park) MountCommand.NIGHT_STOP_AND_PARK else MountCommand.NIGHT_STOP,
                "sequencer:stop",
                buildJsonObject { put("park", park) },
            )

        override fun takeDarks() =
            // It parks, so a failure is told as for a park.
            ask(NightRequest.STOP, MountCommand.NIGHT_STOP_AND_PARK, "sequencer:take_darks", buildJsonObject {})

        override fun reorder(ids: List<String>) {
            scope.launch { saveOrder(ids) }
        }

        /** Sends a command, and then reads what came of it. */
        private fun ask(
            request: NightRequest,
            command: MountCommand,
            method: String,
            params: JsonObject = JsonObject(emptyMap()),
        ) {
            scope.launch {
                nightAsked = request
                command(command, method, params, onAnswer = { answer ->
                    // A stop pressed meanwhile is still awaited.
                    if (nightAsked == request) nightAsked = null
                    // The answer is the session as it is now, and may come before the next report.
                    if (answer != null) session = readSession(decode<SessionState>(answer))
                }) {
                    refreshPlan()
                }
                if (failure?.kind == FailureKind.NOT_SENT) {
                    nightAsked = null
                    publish()
                }
            }
        }
    }

    /** Hears from one socket. Anything from a socket already dropped is ignored. */
    private inner class Listener(private val limit: ReceiveLimit) : WebSocketListener() {
        // Opening is not yet "connected": that waits for the first status, so that
        // old values are never shown as current ones.
        override fun onOpen(webSocket: WebSocket, response: Response) {
            limit.reset()
            ifCurrent(webSocket) {
                lastSignOfLifeMillis = elapsedMillis()
                if (webSocket === calls) {
                    isCallsOpen = true
                    refresh()
                    lostJobIds.forEach(::readLostJob)
                    lostJobIds = emptySet()
                    refreshPlan()
                    refreshImage()
                    // The picture may have changed while the link was down, and an answer may have been lost.
                    processingState.value?.let { loadStack(it.targetId) }
                    refreshJob = scope.launch {
                        while (true) {
                            delay(timings.refreshMillis)
                            refresh()
                            // Also ages out an old guiding value.
                            publish()
                        }
                    }
                    publish()
                }
            }
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            limit.reset()
            ifCurrent(webSocket) {
                lastSignOfLifeMillis = elapsedMillis()
                val message = parseObject(text) ?: return@ifCurrent
                failureCount = 0
                if (webSocket === events) receiveEvent(message) else receiveAnswer(message)
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = ifCurrent(webSocket) {
            lose(if (code == CLOSE_KEY_REFUSED) MonitorLink.KEY_REFUSED else MonitorLink.RETRYING)
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            val isKeyRefused = response?.code == 401 || response?.code == 403
            ifCurrent(webSocket) {
                lose(if (isKeyRefused) MonitorLink.KEY_REFUSED else MonitorLink.RETRYING)
            }
        }

        /** Runs the action on [scope], if this socket is still one in use. */
        private fun ifCurrent(webSocket: WebSocket, action: () -> Unit) {
            scope.launch {
                if (webSocket === events || webSocket === calls) action()
            }
        }
    }
}

/** Asks for no compression, so that the size limit counts a message as it really is. */
private fun withoutCompression(request: Request): Request =
    request.newBuilder().removeHeader("Sec-WebSocket-Extensions").build()
