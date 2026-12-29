// Purpose: Check when the notification is hidden and shown, and that a refusal is survived.
package org.astrometrics.remote.service

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for [NotificationHiding] and [ScreenPresence]. */
class NotificationHidingTest {
    private val moves = mutableListOf<String>()
    private var isRefusing = false
    private var refusals = 0

    private val hiding = NotificationHiding(
        leaveForeground = { moves.add("leave") },
        enterForeground = {
            check(!isRefusing) { "not allowed" }
            moves.add("enter")
        },
        onRefused = { refusals++ },
    )

    /** Away from the app the notification stays; on screen it goes, and comes back on leaving. */
    @Test
    fun hidesOnlyWhileOnScreen() {
        hiding.sessionStarted()
        assertEquals(emptyList<String>(), moves)
        assertTrue(hiding.mayPost)
        hiding.setAppOnScreen(true)
        hiding.setAppOnScreen(true)
        assertFalse(hiding.mayPost)
        hiding.setAppOnScreen(false)
        assertTrue(hiding.mayPost)
        assertEquals(listOf("leave", "enter"), moves)
    }

    /** A connection started from the open app is hidden at once. */
    @Test
    fun startedOnScreen() {
        hiding.setAppOnScreen(true)
        hiding.sessionStarted()
        assertEquals(listOf("leave"), moves)
        assertFalse(hiding.mayPost)
    }

    /** Without a connection nothing is shown or removed, also after one has ended. */
    @Test
    fun nothingWithoutSession() {
        hiding.setAppOnScreen(true)
        hiding.setAppOnScreen(false)
        hiding.sessionStarted()
        hiding.sessionEnded()
        hiding.setAppOnScreen(true)
        hiding.setAppOnScreen(false)
        assertEquals(emptyList<String>(), moves)
        assertFalse(hiding.mayPost)
    }

    /** After a refusal the service comes back when it can, and is never hidden again. */
    @Test
    fun refusalEndsHiding() {
        hiding.sessionStarted()
        hiding.setAppOnScreen(true)
        isRefusing = true
        hiding.setAppOnScreen(false)
        assertEquals(1, refusals)
        assertFalse(hiding.mayPost)
        isRefusing = false
        hiding.setAppOnScreen(true)
        assertTrue(hiding.mayPost)
        hiding.setAppOnScreen(false)
        hiding.setAppOnScreen(true)
        assertEquals(listOf("leave", "enter"), moves)
        // A later connection is not hidden either.
        hiding.sessionEnded()
        hiding.sessionStarted()
        assertEquals(listOf("leave", "enter"), moves)
    }

    /** A watcher hears the state at once, on each change, and no more after it stops. */
    @Test
    fun screenPresence() {
        val screen = ScreenPresence()
        val heard = mutableListOf<Boolean>()
        val watcher: (Boolean) -> Unit = { heard.add(it) }
        screen.watch(watcher)
        screen.windowResumed()
        screen.windowPaused()
        screen.unwatch(watcher)
        screen.windowResumed()
        assertEquals(listOf(false, true, false), heard)
        assertTrue(screen.isOnScreen)
    }
}
