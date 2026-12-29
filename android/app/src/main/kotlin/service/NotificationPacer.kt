// Purpose: Keep a notification from being sent more often than is useful.
package org.astrometrics.remote.service

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val SHORTEST_GAP_MILLIS = 1_000L

/**
 * Sends a notification's content only when it changes, and at most once a
 * second. A change that comes too soon waits, and only the newest one is sent.
 *
 * Use it from one thread only.
 *
 * @param T What can be seen in the notification.
 * @param shown The content already on the screen.
 * @param isUrgent True for a change that must be sent at once.
 * @param post Sends the notification.
 */
class NotificationPacer<T>(
    private val scope: CoroutineScope,
    private val elapsedMillis: () -> Long,
    private var shown: T,
    private val isUrgent: (old: T, new: T) -> Boolean,
    private val post: (T) -> Unit,
) {
    private var lastPostMillis = elapsedMillis()
    private var waiting: Job? = null

    /** Takes the newest content, and sends it now or a little later. */
    fun offer(content: T) {
        cancel()
        if (content == shown) return
        val waitMillis = lastPostMillis + SHORTEST_GAP_MILLIS - elapsedMillis()
        if (waitMillis <= 0 || isUrgent(shown, content)) {
            send(content)
        } else {
            waiting = scope.launch {
                delay(waitMillis)
                send(content)
            }
        }
    }

    /** Records that [content] was shown in another way, and forgets a waiting change. */
    fun markShown(content: T) {
        cancel()
        shown = content
        lastPostMillis = elapsedMillis()
    }

    /** Forgets a change that is still waiting. */
    fun cancel() {
        waiting?.cancel()
        waiting = null
    }

    /** Sends the content and remembers when. */
    private fun send(content: T) {
        shown = content
        lastPostMillis = elapsedMillis()
        post(content)
    }
}
