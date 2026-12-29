// Purpose: Check that notifications are sent only on change, at most once a second, unless urgent.
package org.astrometrics.remote.service

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [NotificationPacer]. */
@OptIn(ExperimentalCoroutinesApi::class)
class NotificationPacerTest {
    private val sent = mutableListOf<String>()

    /** A pacer that runs on the test's pretend clock. Text starting with "!" is urgent. */
    private fun TestScope.pacer() = NotificationPacer(
        scope = this,
        elapsedMillis = { currentTime },
        shown = "start",
        isUrgent = { _, new -> new.startsWith("!") },
    ) { sent.add(it) }

    /** Quick changes wait, and only the newest is sent. */
    @Test
    fun atMostOncePerSecond() = runTest {
        val pacer = pacer()
        pacer.offer("first")
        pacer.offer("second")
        advanceTimeBy(999)
        assertEquals(emptyList<String>(), sent)
        advanceTimeBy(2)
        assertEquals(listOf("second"), sent)
    }

    /** The same content is not sent again, and going back cancels the change that was waiting. */
    @Test
    fun onlyChanges() = runTest {
        val pacer = pacer()
        advanceTimeBy(5_000)
        pacer.offer("start")
        pacer.offer("first")
        pacer.offer("first")
        pacer.offer("second")
        pacer.offer("first")
        advanceTimeBy(5_000)
        assertEquals(listOf("first"), sent)
    }

    /** An urgent change goes at once, and nothing older follows it. */
    @Test
    fun urgentAtOnce() = runTest {
        val pacer = pacer()
        pacer.offer("slow")
        pacer.offer("!stopped")
        assertEquals(listOf("!stopped"), sent)
        advanceTimeBy(5_000)
        assertEquals(listOf("!stopped"), sent)
    }

    /** Content shown another way drops the waiting change, and counts as what is on screen. */
    @Test
    fun markShown() = runTest {
        val pacer = pacer()
        pacer.offer("waiting")
        pacer.markShown("newest")
        advanceTimeBy(5_000)
        assertEquals(emptyList<String>(), sent)
        pacer.offer("newest")
        pacer.offer("start")
        assertEquals(listOf("start"), sent)
    }

    /** After cancel nothing waiting is sent. */
    @Test
    fun cancel() = runTest {
        val pacer = pacer()
        pacer.offer("first")
        pacer.cancel()
        advanceTimeBy(5_000)
        assertEquals(emptyList<String>(), sent)
    }
}
