// Purpose: Decide when a service's notification is hidden because the app itself is on screen.
package org.astrometrics.remote.service

/**
 * Hides a foreground service's notification while the app is on screen, by
 * leaving the foreground state, and enters it again when the user leaves.
 *
 * Keeping the service alive matters more than hiding. If Android ever refuses to
 * let the service back into the foreground, it tries again the next time the app
 * is on screen, and from then on the notification is never hidden.
 *
 * Use it from the main thread only.
 *
 * @param leaveForeground Removes the notification and leaves the foreground state.
 * @param enterForeground Shows the newest notification and enters the foreground state.
 * @param onRefused Told why Android did not allow the service back in.
 */
class NotificationHiding(
    private val leaveForeground: () -> Unit,
    private val enterForeground: () -> Unit,
    private val onRefused: (RuntimeException) -> Unit,
) {
    private var hasSession = false
    private var isAppOnScreen = false
    private var isInForeground = false
    private var wasRefused = false

    /** True when the notification is showing, so it may be sent again with new content. */
    val mayPost: Boolean get() = hasSession && isInForeground

    /** Call after a connection has started and the service has entered the foreground. */
    fun sessionStarted() {
        hasSession = true
        isInForeground = true
        update()
    }

    /** Call when the connection is closed. Nothing is shown or hidden after this. */
    fun sessionEnded() {
        hasSession = false
        isInForeground = false
    }

    /** Call when the app comes on screen or leaves it. */
    fun setAppOnScreen(isOnScreen: Boolean) {
        isAppOnScreen = isOnScreen
        update()
    }

    /** Moves into or out of the foreground, whichever is now right. */
    private fun update() {
        if (!hasSession) return
        val shouldHide = isAppOnScreen && !wasRefused
        if (shouldHide && isInForeground) {
            leaveForeground()
            isInForeground = false
        } else if (!shouldHide && !isInForeground) {
            tryToEnter()
        }
    }

    /** Enters the foreground. A refusal is caught, so that the connection lives on. */
    private fun tryToEnter() {
        try {
            enterForeground()
            isInForeground = true
        } catch (exception: RuntimeException) {
            // Android refuses with several kinds of RuntimeException, and none may end the service.
            wasRefused = true
            onRefused(exception)
        }
    }
}
