// Purpose: Remember whether the app's own window is on screen, and tell the services when that changes.
package org.astrometrics.remote.service

/**
 * Counts the app's windows that are resumed, which means on screen and in use.
 *
 * It does not depend on the screen being bound to a service, so a service hears
 * about a pause even when the binding has not finished. Use it from the main thread only.
 */
class ScreenPresence {
    private var resumedWindows = 0
    private val watchers = mutableSetOf<(Boolean) -> Unit>()

    /** True while a window of the app is resumed. */
    val isOnScreen: Boolean get() = resumedWindows > 0

    /** Call from the activity's onResume. */
    fun windowResumed() {
        resumedWindows++
        tellWatchers()
    }

    /** Call from the activity's onPause. The watchers run before this returns. */
    fun windowPaused() {
        resumedWindows--
        tellWatchers()
    }

    /** Starts telling [watcher] about changes, and tells it at once how things stand. */
    fun watch(watcher: (isOnScreen: Boolean) -> Unit) {
        watchers.add(watcher)
        watcher(isOnScreen)
    }

    /** Stops telling [watcher]. */
    fun unwatch(watcher: (isOnScreen: Boolean) -> Unit) {
        watchers.remove(watcher)
    }

    /** Passes the present state to every watcher. */
    private fun tellWatchers() {
        for (watcher in watchers) watcher(isOnScreen)
    }
}

/** The one presence of this app's window, shared by the activity and the services. */
val appScreen = ScreenPresence()
