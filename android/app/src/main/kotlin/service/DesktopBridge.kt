// Purpose: Let the telescope service see whether a desktop connection is on, and end it.
package org.astrometrics.remote.service

import kotlinx.coroutines.flow.MutableStateFlow

/**
 * One place for the whole app. A saved telescope and a desktop are never in use
 * together. Everything here runs on the main thread.
 */
class DesktopBridge {
    /** True while a desktop connection is on. */
    val isOn = MutableStateFlow(false)

    /** Ends the desktop connection and its notification. Set by MonitorService while one is on. */
    var disconnect: (() -> Unit)? = null

    /** Says that the desktop connection has ended. */
    fun clear() {
        disconnect = null
        isOn.value = false
    }
}

/** The one the services use. */
val desktopBridge = DesktopBridge()
