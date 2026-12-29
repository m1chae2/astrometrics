// Purpose: Check that only one arrow is ever held and that every release sends a stop.
package org.astrometrics.remote.press

import org.astrometrics.remote.mount.Direction
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests for [HeldArrow]. */
class HeldArrowTest {
    private val sent = mutableListOf<Set<Direction>>()
    private val heldArrow = HeldArrow { sent.add(it) }

    /** A press sends its directions and a release sends the empty set. */
    @Test
    fun pressThenRelease() {
        val pressNumber = heldArrow.press(Arrow.UP_RIGHT)!!
        assertEquals(Arrow.UP_RIGHT, heldArrow.held.value)
        heldArrow.release(pressNumber)
        assertNull(heldArrow.held.value)
        assertEquals(listOf(setOf(Direction.NORTH, Direction.EAST), emptySet()), sent)
    }

    /** A second press is refused and ends the first. */
    @Test
    fun secondPressEndsTheHold() {
        heldArrow.press(Arrow.UP)
        assertNull(heldArrow.press(Arrow.LEFT))
        assertNull(heldArrow.held.value)
        assertEquals(emptySet<Direction>(), sent.last())
    }

    /** A late release from an earlier press leaves the newer hold alone. */
    @Test
    fun oldReleaseIsIgnored() {
        val first = heldArrow.press(Arrow.UP)!!
        heldArrow.releaseAll()
        heldArrow.press(Arrow.DOWN)
        heldArrow.release(first)
        assertEquals(Arrow.DOWN, heldArrow.held.value)
    }

    /** Releasing everything sends a stop even when nothing is held. */
    @Test
    fun releaseAllAlwaysSends() {
        heldArrow.releaseAll()
        assertEquals(listOf(emptySet<Direction>()), sent)
    }

    /** While blocked nothing can be pressed; afterwards it can. */
    @Test
    fun blockRefusesPresses() {
        heldArrow.press(Arrow.UP)
        heldArrow.block()
        assertNull(heldArrow.held.value)
        assertNull(heldArrow.press(Arrow.UP))
        heldArrow.unblock()
        heldArrow.press(Arrow.UP)
        assertEquals(Arrow.UP, heldArrow.held.value)
    }

    /** When sending a move fails, a stop is still sent and nothing stays held. */
    @Test
    fun failedSendReleases() {
        val failing = HeldArrow { directions ->
            sent.add(directions)
            check(directions.isEmpty()) { "Could not send" }
        }
        assertThrows(IllegalStateException::class.java) { failing.press(Arrow.UP) }
        assertNull(failing.held.value)
        assertEquals(emptySet<Direction>(), sent.last())
    }

    /** Right is east and left is west, as in the Astrometrics pad. */
    @Test
    fun arrowDirections() {
        assertEquals(setOf(Direction.EAST), Arrow.RIGHT.directions)
        assertEquals(setOf(Direction.WEST), Arrow.LEFT.directions)
        assertEquals(setOf(Direction.NORTH), Arrow.UP.directions)
        assertEquals(setOf(Direction.SOUTH), Arrow.DOWN.directions)
    }
}
