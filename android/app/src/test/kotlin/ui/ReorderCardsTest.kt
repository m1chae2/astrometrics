// Purpose: Check when a dragged card changes places with its neighbors.
package org.astrometrics.remote.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Tests for [placeOf] and [movedBy]. */
class ReorderCardsTest {
    private val order = listOf("a", "b", "c")
    private val heights = mapOf("a" to 90, "b" to 90, "c" to 190)

    private fun drag(id: String, offset: Float) = placeOf(id, DragPlace(order, offset), heights, gap = 10f)

    /** A neighbor makes room once it is covered by half. The card stays under the finger. */
    @Test
    fun drag() {
        assertEquals(DragPlace(order, 50f), drag("a", 50f))
        assertEquals(DragPlace(listOf("b", "a", "c"), -40f), drag("a", 60f))
        assertEquals(DragPlace(listOf("b", "c", "a"), -50f), drag("a", 250f))
        assertEquals(DragPlace(listOf("c", "a", "b"), -10f), drag("c", -210f))
        // Past the ends there is nothing to change places with.
        assertEquals(DragPlace(order, -500f), drag("a", -500f))
        assertEquals(DragPlace(order, 60f), drag("gone", 60f))
    }

    /** A note between two cards makes the way longer, and stays at its place. */
    @Test
    fun notes() {
        val notes = mapOf(1 to 30)
        assertEquals(DragPlace(order, 60f), placeOf("a", DragPlace(order, 60f), heights, 10f, notes))
        assertEquals(DragPlace(listOf("b", "a", "c"), -60f), placeOf("a", DragPlace(order, 80f), heights, 10f, notes))
        assertEquals(DragPlace(listOf("b", "a", "c"), 60f), placeOf("b", DragPlace(order, -80f), heights, 10f, notes))
        assertEquals(DragPlace(listOf("a", "c", "b"), -90f), placeOf("b", DragPlace(order, 110f), heights, 10f, notes))
    }

    /** One place earlier or later, for a screen reader. */
    @Test
    fun moves() {
        assertEquals(listOf("b", "a", "c"), movedBy(-1, "b", order))
        assertEquals(listOf("a", "c", "b"), movedBy(1, "b", order))
        assertNull(movedBy(-1, "a", order))
        assertNull(movedBy(1, "c", order))
    }
}
