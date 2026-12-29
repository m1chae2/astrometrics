// Purpose: The one place that knows which arrow is held. Safety code: every doubt ends the move.
package org.astrometrics.remote.press

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.astrometrics.remote.mount.Direction

/**
 * Keeps track of the single held arrow and tells the mount about it.
 *
 * Use it from the main thread only.
 *
 * @param mayPress Asked before a hold begins. False refuses the press.
 * @param send Passes the directions to the mount. An empty set ends the move.
 */
class HeldArrow(private val mayPress: () -> Boolean = { true }, private val send: (Set<Direction>) -> Unit) {
    private val heldState = MutableStateFlow<Arrow?>(null)
    private var latestPressNumber = 0L
    private var isBlocked = false

    /** The arrow being held, or null. The screen lights this one up. */
    val held: StateFlow<Arrow?> = heldState.asStateFlow()

    /**
     * Starts holding an arrow.
     *
     * A press while another arrow is held is refused and also ends that hold,
     * because two presses at once leave no clear wish.
     *
     * @return A number to give back to [release], or null when refused.
     */
    fun press(arrow: Arrow): Long? {
        if (isBlocked) return null
        if (heldState.value != null) {
            releaseAll()
            return null
        }
        if (!mayPress()) return null
        heldState.value = arrow
        latestPressNumber += 1
        var isSent = false
        try {
            send(arrow.directions)
            isSent = true
        } finally {
            if (!isSent) releaseAll()
        }
        return latestPressNumber
    }

    /** Ends the hold that [press] started. A number from an older press does nothing. */
    fun release(pressNumber: Long) {
        if (pressNumber == latestPressNumber && heldState.value != null) releaseAll()
    }

    /** Ends any hold. The empty set is sent even when nothing seems to be held. */
    fun releaseAll() {
        heldState.value = null
        send(emptySet())
    }

    /** Ends any hold and refuses new ones. Used while more than one finger is on the screen. */
    fun block() {
        isBlocked = true
        releaseAll()
    }

    /** Allows presses again, once all fingers are up. */
    fun unblock() {
        isBlocked = false
    }
}
