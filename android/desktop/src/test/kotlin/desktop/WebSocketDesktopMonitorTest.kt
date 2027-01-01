// Purpose: Check each rule of the desktop link against a small pretend desktop on this computer.
package org.astrometrics.remote.desktop

import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.astrometrics.remote.desktop.wire.AppJob
import org.astrometrics.remote.desktop.wire.SystemAlert
import org.astrometrics.remote.mount.CommandsOffKind
import org.astrometrics.remote.mount.Direction
import org.astrometrics.remote.mount.FailureKind
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountCommand
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

private const val KEY = "K7QF-2MXP-9RTD" // An example key. betterleaks:allow
private const val PATIENCE_MILLIS = 5_000L
private const val REPEAT_MILLIS = 40L

/** A report of the desktop as it pushes it, which is always whole. */
private fun report(processing: List<AppJob> = emptyList(), alerts: List<SystemAlert>? = null, session: String = "null") =
    """{"type":"UI_EVENT","action":"system_state_update",
    "payload":${changed(json(systemState(processing, alerts)), """{"session":$session}""")}}"""

private fun jobEnded(job: AppJob) = """{"type":"UI_EVENT","action":"job:ended","payload":${json(job)}}"""

private val MAY_COMMAND = json(safety("MOUNT_CONTROL", "CAPTURE_ORCHESTRATION", "PLATE_SOLVE_ALIGNMENT"))

private val PICTURE = json(viewerImage("AQID"))

/** Tests for [WebSocketDesktopMonitor]. */
class WebSocketDesktopMonitorTest {
    private val server = MockWebServer()
    private val requests = CopyOnWriteArrayList<RecordedRequest>()
    private val calls = LinkedBlockingQueue<String>()
    private val desktopSockets = LinkedBlockingQueue<WebSocket>()
    private var monitor: WebSocketDesktopMonitor? = null

    /** What the desktop answers, as the "result" of each method. */
    private val answers = HashMap<String, String>()

    /** The error details the desktop answers with, as JSON, for the methods that get an error. */
    private val errors = HashMap<String, String>()

    /** The methods that the desktop does not answer. */
    private val unanswered = HashSet<String>()

    /** Starts the pretend desktop. */
    @Before
    fun startServer() {
        answers["observatory:safety_status"] = MAY_COMMAND
        answers["observatory:get_source"] = json(sourceState())
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests.add(request)
                val isCalls = request.url.encodedPath == "/ws/rpc"
                return MockResponse.Builder().webSocketUpgrade(desktop(isCalls)).build()
            }
        }
        server.start()
    }

    /** One socket of the pretend desktop. */
    private fun desktop(isCalls: Boolean) = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            desktopSockets.add(webSocket)
            if (!isCalls) webSocket.send(report())
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            val call = Json.parseToJsonElement(text).jsonObject
            val method = call.text("method")!!
            if (!method.startsWith("observatory:") && method != "plan:current_schedule") {
                calls.add("$method ${call["params"]}")
            }
            if (method in unanswered) return
            // From then on the plan is read as it was changed.
            if (method == "plan:edit_schedule" && method !in errors) answers["plan:current_schedule"] = answers[method]!!
            val answer = errors[method]?.let { """"error":{"code":"conflict","message":"Refused.","details":$it}""" }
                ?: """"result":${answers[method] ?: "true"}"""
            webSocket.send("""{"id":${call.text("id")},$answer}""")
        }
    }

    /** Closes the link and the pretend desktop. */
    @After
    fun stopServer() {
        monitor?.close()
        desktopSockets.forEach { it.close(1000, null) }
        server.close()
    }

    /** Connects with short waits. */
    private fun connect(retryMillis: Long = 10, refreshMillis: Long = 60_000): WebSocketDesktopMonitor {
        val timings = MonitorTimings(
            retryDelaysMillis = listOf(retryMillis),
            repeatPressMillis = REPEAT_MILLIS,
            refreshMillis = refreshMillis,
            answerMillis = refreshMillis * 2,
        )
        return WebSocketDesktopMonitor(server.hostName, server.port, KEY, timings).also {
            monitor = it
            it.connect()
        }
    }

    /** Sends a message to the phone. The one for calls ignores what is no answer. */
    private fun send(message: String) = desktopSockets.forEach { it.send(message) }

    /** Sends a report with this session, or with none. */
    private fun sendSession(session: String?) = send(report(session = session?.let(::sessionJson) ?: "null"))

    /** Waits until a value passes the test. */
    private fun <T> StateFlow<T>.await(test: (T) -> Boolean): T = runBlocking {
        withTimeout(PATIENCE_MILLIS) { first(test) }
    }

    /** Connects and waits until the telescope may be driven. */
    private fun ready(): WebSocketDesktopMonitor = connect().also { link -> link.mount.status.await { it.canMove } }

    /** The next call the desktop got, or null when none comes. */
    private fun nextCall(waitMillis: Long = PATIENCE_MILLIS): String? = calls.poll(waitMillis, TimeUnit.MILLISECONDS)

    /** Both sockets carry the key and no Origin. */
    @Test
    fun connectsWithKey() {
        val link = connect()
        link.status.await { it.link == MonitorLink.CONNECTED }
        assertEquals(setOf("/ws/events", "/ws/rpc"), requests.map { it.url.encodedPath }.toSet())
        assertTrue(requests.all { it.headers["Authorization"] == "Bearer $KEY" && it.headers["Origin"] == null })
    }

    /** A held corner is one direction, sent again while held, ended once on release. */
    @Test
    fun holdRepeatsAndReleases() {
        val link = ready()
        link.mount.hold(setOf(Direction.NORTH, Direction.WEST))
        assertEquals("""telescope:set_slew_rate {"rate_index":2}""", nextCall())
        repeat(3) { assertEquals("""telescope:manual_move {"direction":"NW","start":true}""", nextCall()) }
        link.mount.hold(emptySet())
        var call = nextCall()!!
        while (call.endsWith("true}")) call = nextCall()!!
        assertEquals("""telescope:manual_move {"direction":"NW","start":false}""", call)
        assertNull(nextCall(REPEAT_MILLIS * 4))
    }

    /** STOP sends the abort, and no press of the held arrow follows it. */
    @Test
    fun stopEndsRepeating() {
        val link = ready()
        link.mount.hold(setOf(Direction.EAST))
        nextCall()
        link.mount.stopEverything()
        var call = nextCall()!!
        while (call.startsWith("telescope:manual_move")) call = nextCall()!!
        assertEquals("telescope:abort_motion {}", call)
        assertNull(nextCall(REPEAT_MILLIS * 4))
    }

    /** Closing while an arrow is held sends the release first. */
    @Test
    fun closeReleases() {
        val link = ready()
        link.mount.hold(setOf(Direction.SOUTH))
        nextCall()
        link.close()
        var call = nextCall()!!
        while (call.endsWith("true}")) call = nextCall()!!
        assertEquals("""telescope:manual_move {"direction":"S","start":false}""", call)
    }

    /** Neither a held arrow nor a press made while down moves anything on the new link. */
    @Test
    fun noMotionAfterReconnect() {
        val link = connect(retryMillis = 300)
        link.mount.status.await { it.canMove }
        link.mount.hold(setOf(Direction.NORTH))
        nextCall()
        desktopSockets.forEach { it.close(1001, null) }
        desktopSockets.clear()
        link.mount.status.await { it.link == LinkState.RETRYING }
        calls.clear()
        link.mount.hold(setOf(Direction.SOUTH))
        link.mount.status.await { it.canMove }
        assertNull(nextCall(REPEAT_MILLIS * 5))
        assertTrue(link.mount.status.value.moving.isEmpty())
    }

    /** Without the right to command the mount nothing is sent, and the reason is given. */
    @Test
    fun commandsOff() {
        answers["observatory:safety_status"] = json(safety())
        val link = connect()
        val status = link.mount.status.await { it.link == LinkState.CONNECTED && it.commandsOff != null }
        Thread.sleep(100)
        assertEquals(false, status.canMove)
        link.mount.hold(setOf(Direction.NORTH))
        assertNull(nextCall(200))
    }

    /** A move refused because the telescope is too low says why. */
    @Test
    fun refusedMoveSaysWhy() {
        errors["telescope:manual_move"] = """{"reason":"below_altitude_limit"}"""
        val link = ready()
        link.mount.hold(setOf(Direction.SOUTH))
        assertEquals("below_altitude_limit", link.mount.status.await { it.failure != null }.failure?.reason)
    }

    /** A call overtaken by a stop is not an error to show; any other refusal is. */
    @Test
    fun supersededIsNotAnError() {
        errors["telescope:manual_move"] = """{"superseded":true}"""
        errors["telescope:park"] = "{}"
        val link = ready()
        link.mount.hold(setOf(Direction.NORTH))
        link.mount.status.await { it.moving.isNotEmpty() }
        link.mount.status.await { it.moving.isEmpty() }
        assertNull(link.mount.status.value.failure)
        link.mount.setParked(true)
        val failed = link.mount.status.await { it.failure != null }
        assertEquals(FailureKind.REFUSED, failed.failure?.kind)
    }

    /** An alignment uses the picked target's coordinates, as the desktop's button does. */
    @Test
    fun alignment() {
        answers["handoff:get_state"] = json(handoff("M 13"))
        answers["target:get"] = json(target("M 13").copy(ra = "16h 41m 41s", dec = "+36° 27′ 37″"))
        ready().mount.startAlignment()
        assertEquals("handoff:get_state {}", nextCall())
        assertEquals("""target:get {"target_id":"M 13","detail":"summary"}""", nextCall())
        assertEquals("""telescope:alignment_start {"target_ra":"16h 41m 41s","target_dec":"+36° 27′ 37″"}""", nextCall())
    }

    /** With no target picked, nothing starts and the screen is told why. */
    @Test
    fun alignmentWithoutTarget() {
        answers["handoff:get_state"] = json(handoff(null))
        val link = ready()
        link.mount.startAlignment()
        link.mount.status.await { it.failure?.kind == FailureKind.NO_TARGET }
        nextCall()
        assertNull(nextCall(200))
    }

    /** The buttons of the night make the desktop's own calls. */
    @Test
    fun nightCommands() {
        val first = observation("a", "M 45", "running", 0.3)
        answers["plan:current_schedule"] = json(schedule(first, observation("b", "M 42", "planned")))
        for (method in listOf("begin", "pause", "skip", "stop")) {
            answers["sequencer:$method"] = sessionJson("""{"state":"idle","controls_locked":false}""")
        }
        val link = ready()
        val night = link.night
        assertEquals(RunState.STOPPED, night.plan.await { it != null }?.run)
        night.start()
        assertEquals("sequencer:begin {}", nextCall())
        night.start(StartChecks(isInDaylight = true))
        assertEquals("""sequencer:begin {"in_daylight":true}""", nextCall())
        night.start(StartChecks(isInDaylight = true, needsSolarFilter = true))
        assertEquals("""sequencer:begin {"in_daylight":true,"solar_filter_attached":true}""", nextCall())
        night.pause()
        assertEquals("sequencer:pause {}", nextCall())
        night.nextTarget("M 45")
        assertEquals("""sequencer:skip {"target_id":"M 45"}""", nextCall())
        night.stop(park = true)
        assertEquals("""sequencer:stop {"park":true}""", nextCall())
        night.plan.await { it?.asked == null }
        assertNull(link.mount.status.value.failure)
    }

    /** A refusal comes with the desktop's own words. */
    @Test
    fun nightRefused() {
        errors["sequencer:begin"] = "{}"
        val link = ready()
        link.night.start()
        assertEquals("Refused.", link.mount.status.await { it.failure != null }.failure?.message)
    }

    /** A move that needs a solar filter is told apart from the other refusals. */
    @Test
    fun refusedNearTheSun() {
        errors["telescope:unpark"] = """{"reason":"cannot_be_checked","confirm":"solar_filter"}"""
        val link = ready()
        link.mount.setParked(false)
        assertEquals(NEAR_SUN, link.mount.status.await { it.failure != null }.failure?.reason)
    }

    /** A plan that does not come makes only the plan old, and an error is no plan either. */
    @Test
    fun planStaysUnanswered() {
        answers["plan:current_schedule"] = json(schedule(observation("a", "M 45", "planned")))
        val link = connect(refreshMillis = 50)
        val going = """{"state":"running","target_id":"M 45","can":{"stop":true},"controls_locked":true}"""
        link.night.plan.await { it != null }
        unanswered += "plan:current_schedule"
        sendSession(going)
        val old = link.night.plan.await { it?.isOld == true }!!
        assertTrue(old.can.stop)
        assertTrue(link.status.value.isAnswering)
        assertEquals(MonitorLink.CONNECTED, link.status.value.link)
        // That answer is lost, so the plan is asked for once more.
        unanswered -= "plan:current_schedule"
        link.night.plan.await { it?.isOld == false }
    }

    /** After an error the plan is asked for again, and is current once it has come. */
    @Test
    fun planComesAfterAnError() {
        answers["plan:current_schedule"] = json(schedule(observation("a", "M 45", "planned")))
        val link = connect(refreshMillis = 50)
        link.night.plan.await { it != null }
        errors["plan:current_schedule"] = "{}"
        sendSession("""{"state":"running","target_id":"M 45","controls_locked":true}""")
        link.night.plan.await { it?.isOld == true }
        errors.remove("plan:current_schedule")
        link.night.plan.await { it?.isOld == false }
    }

    /** A desktop that leaves short questions open is told apart from one with nothing new to say. */
    @Test
    fun notAnswering() {
        val link = connect(refreshMillis = 50)
        assertTrue(link.status.await { it.link == MonitorLink.CONNECTED }.isAnswering)
        unanswered += "observatory:get_source"
        assertEquals(MonitorLink.CONNECTED, link.status.await { !it.isAnswering }.link)
        // The answers that were lost never come, but the next one settles it.
        unanswered -= "observatory:get_source"
        link.status.await { it.isAnswering }
    }

    /** The last picture is large, so it is fetched only while somebody looks. */
    @Test
    fun imageOnlyWhenWatched() {
        answers["images:last"] = PICTURE
        val link = ready()
        link.night.plan.value
        assertNull(nextCall(waitMillis = 200))
        assertEquals("M 45", link.night.lastImage.await { it != null }?.targetName)
        assertEquals("images:last {}", nextCall())
        // Looking again does not fetch the same picture again.
        link.night.lastImage.await { it != null }
        assertNull(nextCall(waitMillis = 200))
    }

    /** Choosing a target fetches its newest picture and what is in it. A refused start tells why. */
    @Test
    fun processing() {
        fun star(id: String, name: String, x: Double, y: Double) =
            """{"id":"$id","name":"$name","x":$x,"y":$y,"reference_width":200,"reference_height":100}"""
        answers["images:list_pictures"] = json(listOf(targetPicture("/new.fits"), targetPicture("/old.fits")))
        answers["images:convert_fits"] = PICTURE
        answers["analysis:get_stack_identification"] = """{"running":false,"job_id":null,"progress":null,"message":null,
            "error":null,"identification":{"named_count":2,"photometry_count":0,
            "stars":[${star("1", "HD 1", 100.5, 50.5)},${star("2", "Gaia DR3 1", 1.0, 1.0)}],
            "objects":[{"name":"M 1","simbad_id":"M 1","kind":"nebula","x":50.5,"y":50.5,"major_axis_px":20,"minor_axis_px":10,
            "angle_deg":30,"ra_deg":0,"dec_deg":0,"major_axis_arcmin":1,"minor_axis_arcmin":1,"shape_assumed":false,
            "members":[],"reference_width":200,"reference_height":100}]}}"""
        errors["processing:stack"] = "{}"
        val processing = ready().processing
        processing.choose("M 1")
        val state = processing.state.await { it?.marks != null }!!
        assertEquals("""images:list_pictures {"target_id":"M 1"}""", nextCall())
        assertEquals("""images:convert_fits {"path":"/new.fits","maxdim":1400}""", nextCall())
        assertEquals("""analysis:get_stack_identification {"target_id":"M 1","stack_path":"/s.fits"}""", nextCall())
        assertEquals(5_000L, state.stack?.madeAtMillis)
        assertEquals(listOf(NamedStar("HD 1", 0.5f, 0.5f)), state.marks?.stars)
        assertEquals(listOf(SkyObject("M 1", 0.25f, 0.5f, 0.1f, 0.05f, 30f)), state.marks?.objects)
        processing.start(ProcessingWork.STACKING)
        assertEquals("Refused.", processing.state.await { it?.problem != null }?.problem)
    }

    /** "job:ended" ends a job: its progress goes, a failure is told, and a success fetches what it made. */
    @Test
    fun jobEnds() {
        answers["images:list_pictures"] = "[]"
        val link = ready()
        link.processing.choose("M 1")
        assertNull(link.processing.state.await { it?.isLoading == false }?.stack)
        assertEquals("""images:list_pictures {"target_id":"M 1"}""", nextCall())
        send(report(processing = listOf(job("stacking", "running"))))
        link.status.await { it.message?.jobs.orEmpty().any { job -> job.type == STACKING_JOB_TYPE } }
        send(jobEnded(job("stacking", "failed", message = "No frames")))
        assertEquals("No frames", link.processing.state.await { it?.problem != null }?.problem)
        assertEquals(emptyList<DesktopJob>(), link.status.await { it.message?.jobs?.isEmpty() == true }.message?.jobs)
        assertNull(nextCall(200))
        // Work on another target changes nothing here.
        send(jobEnded(job("stacking", "completed", target = "M 2")))
        assertNull(nextCall(200))
        send(jobEnded(job("stacking", "completed")))
        assertEquals("""images:list_pictures {"target_id":"M 1"}""", nextCall())
        // The same work has succeeded, so its failure is gone.
        assertNull(link.processing.state.await { it?.problem == null }?.problem)
    }

    /** A job that failed while the link was down is asked about once, as that is not said again. */
    @Test
    fun jobFailedWhileLost() {
        answers["images:list_pictures"] = "[]"
        answers["jobs:query"] = json(jobQuery(job("stacking", "failed", message = "No frames")))
        val link = connect(retryMillis = 300)
        link.mount.status.await { it.canMove }
        link.processing.choose("M 1")
        link.processing.state.await { it?.isLoading == false }
        send(report(processing = listOf(job("stacking", "running"))))
        link.status.await { it.message?.jobs.orEmpty().isNotEmpty() }
        calls.clear()
        desktopSockets.forEach { it.close(1001, null) }
        desktopSockets.clear()
        assertEquals("No frames", link.processing.state.await { it?.problem != null }?.problem)
        assertEquals("""jobs:query {"job_id":"7"}""", nextCall())
    }

    /** A plan that cannot be read is not shown as an empty one: the last good plan stays, marked as old. */
    @Test
    fun unreadablePlan() {
        answers["plan:current_schedule"] = json(schedule(observation("a", "M 45", "planned")))
        val link = ready()
        link.night.plan.await { it != null }
        // Without its observations.
        val whole = Json.parseToJsonElement(json(schedule())).jsonObject
        answers["plan:current_schedule"] = JsonObject(whole - "observations").toString()
        send("""{"type":"UI_EVENT","action":"plan:changed","payload":{}}""")
        val old = link.night.plan.await { it?.isOld == true }!!
        assertEquals(listOf("a"), old.observations.map { it.id })
        assertEquals(MonitorLink.CONNECTED, link.status.value.link)
    }

    /** After a report that cannot be read the values are marked as old, until one comes that can. The link goes on. */
    @Test
    fun unreadableReport() {
        val link = ready()
        send(report(alerts = emptyList()))
        link.status.await { it.message?.alerts != null }
        send("""{"type":"UI_EVENT","action":"system_state_update","payload":{}}""")
        val unread = link.status.await { !it.isReadable }
        assertEquals(MonitorLink.CONNECTED, unread.link)
        assertTrue(unread.message != null)
        send("""{"type":"UI_EVENT","action":"job:ended","payload":{}}""")
        send(report(processing = listOf(job("stacking", "running")), alerts = emptyList()))
        assertTrue(link.status.await { it.message?.jobs.orEmpty().isNotEmpty() }.isReadable)
        assertEquals(1, requests.count { it.url.encodedPath == "/ws/events" })
    }

    /** A button whose answer cannot be read is not called refused, as it may have worked. The plan then tells. */
    @Test
    fun unreadableAnswer() {
        answers["sequencer:begin"] = "{}"
        val link = ready()
        answers["plan:current_schedule"] = json(schedule(observation("a", "M 45", "planned")))
        link.night.start()
        val failed = link.mount.status.await { it.failure != null }.failure
        assertEquals(MountCommand.NIGHT_START, failed?.command)
        assertEquals(FailureKind.UNREADABLE, failed?.kind)
        link.night.plan.await { it != null }
        assertNull(failed?.message)
        assertEquals(LinkState.CONNECTED, link.mount.status.value.link)
    }

    /** A reload that cannot be read keeps the picture that is shown, and writes nothing on the screen. */
    @Test
    fun unreadableReload() {
        answers["images:list_pictures"] = json(listOf(targetPicture("/new.fits")))
        answers["images:convert_fits"] = PICTURE
        answers["analysis:get_stack_identification"] = "{}"
        val link = ready()
        link.processing.choose("M 1")
        link.processing.state.await { it?.marks != null }
        // The list, the picture and the names.
        repeat(3) { nextCall() }
        answers["images:list_pictures"] = "{}"
        send(jobEnded(job("stacking", "completed")))
        assertEquals("""images:list_pictures {"target_id":"M 1"}""", nextCall())
        Thread.sleep(200)
        val shown = link.processing.state.value
        assertEquals("/s.fits", shown?.stack?.stackPath)
        assertNull(shown?.problem)
    }

    /** A simulator that is ready but run by other software is told apart from one that is not ready. */
    @Test
    fun simulatorControl() {
        answers["observatory:safety_status"] = json(safety())
        val launch = mapOf("live_hardware" to JsonPrimitive(false))
        answers["observatory:get_source"] = json(sourceState(launch = launch))
        val watched = connect().mount.status.await { it.commandsOff?.kind == CommandsOffKind.OTHER_SOFTWARE }
        assertEquals(false, watched.canMove)
        monitor?.close()
        answers["observatory:get_source"] = json(sourceState(isReady = false, launch = launch))
        connect().mount.status.await { it.commandsOff?.kind == CommandsOffKind.SIMULATOR }
    }

    /** While the night runs, the arrows are off, although the desktop may command the telescope. */
    @Test
    fun sessionTurnsArrowsOff() {
        val link = ready()
        assertEquals(false, link.mount.status.value.isSessionRunning)
        sendSession("""{"state":"running","controls_locked":true}""")
        val during = link.mount.status.await { it.isSessionRunning }
        assertEquals(false, during.canMove)
        assertNull(during.commandsOff)
    }

    /** Alerts that are not known yet and none at all are two different things. */
    @Test
    fun alertsKnownOrNot() {
        val link = connect()
        assertNull(link.status.await { it.message != null }.message?.alerts)
        send(report(alerts = emptyList()))
        assertEquals(emptyList<DesktopAlert>(), link.status.await { it.message?.alerts != null }.message?.alerts)
        send(report())
        link.status.await { it.message?.alerts == null }
    }

    /** Whether a session was running is still known when the link is lost. */
    @Test
    fun sessionIsRememberedWhenLost() {
        val link = connect(retryMillis = 60_000)
        link.status.await { it.link == MonitorLink.CONNECTED }
        sendSession("""{"state":"running","controls_locked":true}""")
        link.status.await { it.isSessionRunning }
        desktopSockets.forEach { it.close(1001, null) }
        assertEquals(true, link.status.await { it.link == MonitorLink.RETRYING }.isSessionRunning)
    }

    /** With a session from the desktop, only that counts: for the buttons, the lock and what is remembered. */
    @Test
    fun sessionFromDesktop() {
        answers["plan:current_schedule"] = json(schedule(observation("a", "M 45", "planned")))
        val link = connect(retryMillis = 60_000)
        link.status.await { it.link == MonitorLink.CONNECTED }
        // A run among the jobs says nothing about the session.
        send(report(processing = listOf(job("observation_run", "running"))))
        link.status.await { it.message?.jobs.orEmpty().isNotEmpty() }
        assertEquals(SessionActions(), link.night.plan.await { it?.run == RunState.READY }?.can)
        sendSession("""{"state":"paused","target_id":"M 45","can":{"start":true,"stop":true,"park":true},"controls_locked":true}""")
        val paused = link.night.plan.await { it?.run == RunState.PAUSED }!!
        assertEquals(SessionActions(start = true, stop = true, park = true), paused.can)
        assertEquals(true, link.mount.status.await { it.isSessionRunning }.isSessionRunning)
        assertEquals(false, link.status.value.isSessionRunning)
        sendSession("""{"state":"running","target_id":"M 45","step":"imaging","can":{"pause":true},"controls_locked":true}""")
        link.status.await { it.isSessionRunning }
        sendSession("""{"state":"offline","can":{"park":true},"controls_locked":true}""")
        link.night.plan.await { it?.run == RunState.OFFLINE }
        assertEquals(true, link.status.value.isSessionRunning)
    }

    /** While nothing runs, the expected times move on. They are read again when somebody begins to look. */
    @Test
    fun planWhileNothingRuns() {
        fun plan(minute: Int) =
            json(schedule(observation("a", "M 45", "planned").copy(expectedStartUtc = "1970-01-01T00:0$minute:00Z")))
        fun start(plan: NightPlan?) = plan?.observations?.single()?.expectedStartMillis
        answers["plan:current_schedule"] = plan(1)
        val link = connect()
        link.status.await { it.link == MonitorLink.CONNECTED }
        sendSession("""{"state":"idle","controls_locked":false}""")
        link.night.plan.await { start(it) == 60_000L }
        // The look just now asked once more. That answer has to be in first.
        Thread.sleep(300)
        answers["plan:current_schedule"] = plan(2)
        Thread.sleep(300)
        assertEquals(60_000L, start(link.night.plan.value))
        link.night.plan.await { start(it) == 120_000L }
    }

    /** A press shows at once, and until the answer, which brings the session as it is then. */
    @Test
    fun pressShowsAtOnce() {
        val idle = """{"state":"paused","target_id":"M 45","can":{"start":true,"stop":true},"controls_locked":true}"""
        val running = """{"state":"running","target_id":"M 45","can":{"pause":true,"stop":true},"controls_locked":true}"""
        answers["sequencer:begin"] = sessionJson(running)
        errors["sequencer:pause"] = "{}"
        unanswered += "sequencer:stop"
        val link = connect()
        // Also the socket for the calls must be open, or a press is not sent.
        link.status.await { it.link == MonitorLink.CONNECTED }
        sendSession(idle)
        link.night.plan.await { it?.run == RunState.PAUSED }
        link.night.start()
        assertNull(link.night.plan.await { it?.run == RunState.RUNNING }?.asked)
        link.night.pause()
        link.mount.status.await { it.failure != null }
        assertNull(link.night.plan.await { it?.asked == null }?.asked)
        link.night.stop(park = false)
        assertEquals(RunState.RUNNING, link.night.plan.await { it?.asked == NightRequest.STOP }?.run)
    }

    /** A new order shows at once, names every observation, and is taken back when the desktop refuses. */
    @Test
    fun reorder() {
        fun tonight(revision: Long, vararg ids: String) =
            json(schedule(*ids.map { observation(it, "M $it", "planned") }.toTypedArray()).copy(revision = revision))
        fun ids(plan: NightPlan?) = plan?.observations?.map { it.id }
        val idle = """{"state":"idle","can":{"start":true},"controls_locked":false}"""
        answers["plan:current_schedule"] = tonight(4, "1", "2", "3")
        answers["plan:edit_schedule"] = tonight(5, "3", "1", "2")
        val link = connect()
        link.status.await { it.link == MonitorLink.CONNECTED }
        sendSession(idle)
        link.night.plan.await { it?.canReorder == true }
        // One that the phone does not name must not be lost.
        link.night.reorder(listOf("3", "1"))
        assertEquals("""plan:edit_schedule {"night":"2026-12-25","observation_ids":["3","1","2"],"expected_revision":4}""", nextCall())
        assertEquals("3", link.night.plan.await { it?.canReorder == true && ids(it) == listOf("3", "1", "2") }?.currentId)
        errors["plan:edit_schedule"] = "{}"
        link.night.reorder(listOf("2", "3", "1"))
        assertEquals(MountCommand.NIGHT_REORDER, link.mount.status.await { it.failure != null }.failure?.command)
        link.night.plan.await { it?.canReorder == true && ids(it) == listOf("3", "1", "2") }
        // A session has been given its order.
        val running = idle.replace("idle", "running").replace("false", "true")
        sendSession(running)
        assertEquals(false, link.night.plan.await { it?.run == RunState.RUNNING }?.canReorder)
    }

    /** Out of reach at the end of a night is no session that goes on. */
    @Test
    fun offlineAfterTheEnd() {
        val link = connect()
        link.status.await { it.message != null }
        sendSession("""{"state":"running","controls_locked":true}""")
        link.status.await { it.isSessionRunning }
        sendSession("""{"state":"offline","controls_locked":false}""")
        assertEquals(false, link.status.await { !it.isSessionRunning }.isSessionRunning)
    }
}
