// Purpose: Check that a move near the Sun waits for the answer about a solar filter, and that a stop never does.
package org.astrometrics.remote.service

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import org.astrometrics.remote.mount.Direction
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountConnection
import org.astrometrics.remote.mount.MountStatus
import org.astrometrics.remote.mount.SunRisk
import org.astrometrics.remote.press.Arrow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

/** Writes down what it is asked to do. */
private class FakeMount : MountConnection {
    override val status = MutableStateFlow(MountStatus(link = LinkState.CONNECTED, isMountReady = true, isParked = false))
    val asked = mutableListOf<String>()

    override fun connect() = Unit

    override fun close() = Unit

    override fun hold(directions: Set<Direction>) {
        if (directions.isNotEmpty()) asked += "hold" else if (asked.lastOrNull() == "hold") asked += "end"
    }

    override fun stopEverything() {
        asked += "stop"
    }

    override fun setSpeed(id: String) = Unit

    override fun setMotorPower(isOn: Boolean) = Unit

    override fun setTracking(isOn: Boolean) = Unit

    override fun setParked(isParked: Boolean) {
        asked += if (isParked) "park" else "unpark"
    }
}

/** Tests for the question about a solar filter in [MountController]. */
class MountControllerTest {
    private var risk = SunRisk.MAYBE_UP
    private val mount = FakeMount()
    private val controller = MountController(CoroutineScope(Dispatchers.Unconfined)) { _, _ -> risk }.apply { attach(mount) }

    /** An arrow does nothing until the user has answered, and is then never asked about again. */
    @Test
    fun arrowAsksOnce() {
        assertNull(controller.heldArrow.press(Arrow.UP))
        assertNull(controller.heldArrow.held.value)
        assertEquals(SunQuestion(AskedMove.ARROW, SunRisk.MAYBE_UP), controller.sunQuestion.value)
        // Cancel: the next press asks again.
        controller.dismissSunQuestion()
        assertNull(controller.heldArrow.press(Arrow.UP))
        assertEquals(emptyList<String>(), mount.asked)
        // The answer alone moves nothing.
        controller.confirmSolarFilter()
        assertEquals(emptyList<String>(), mount.asked)
        assertNotNull(controller.heldArrow.press(Arrow.UP))
        assertNull(controller.sunQuestion.value)
        assertEquals(listOf("hold"), mount.asked)
    }

    /** A park goes on by itself once it is confirmed. Unparking and a stop never ask. */
    @Test
    fun parkAsks() {
        controller.setParked(true)
        assertEquals(AskedMove.PARK, controller.sunQuestion.value?.move)
        controller.stopEverything()
        controller.setParked(false)
        assertEquals(listOf("stop", "unpark"), mount.asked)
        controller.confirmSolarFilter()
        assertEquals("park", mount.asked.last())
    }

    /** A held arrow that comes near the Sun ends, and the question opens. */
    @Test
    fun holdEndsNearTheSun() {
        risk = SunRisk.NONE
        assertNotNull(controller.heldArrow.press(Arrow.UP))
        risk = SunRisk.NEAR
        mount.status.value = mount.status.value.copy(altitudeDegrees = 30.0)
        assertNull(controller.heldArrow.held.value)
        assertEquals(listOf("hold", "end"), mount.asked)
        assertEquals(SunRisk.NEAR, controller.sunQuestion.value?.risk)
    }

    /** The answer counts for one connection. */
    @Test
    fun nextConnectionAsksAgain() {
        controller.setParked(true)
        controller.confirmSolarFilter()
        controller.attach(FakeMount())
        assertNull(controller.heldArrow.press(Arrow.UP))
        assertNotNull(controller.sunQuestion.value)
    }
}
