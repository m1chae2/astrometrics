/*
 * Purpose: Tell when the desktop has been out of reach for too long during a session.
 *
 * The session may go on without the desktop, but the phone then hears nothing, lost guiding
 * included. Silence must not look as if all were well. This is the one thing the phone has to
 * decide itself, because the desktop cannot say it.
 */
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus

/** A short loss of Wi-Fi and a restart of the desktop are over by then. */
private const val PATIENCE_MILLIS = 2 * 60 * 1_000L

/** Follows the link to one desktop. All times come from one clock that only moves forward. */
class ContactWatch {
    private var lostAtMillis: Long? = null

    /** True from when the loss is worth telling until the desktop is heard again. */
    var isLost = false
        private set

    /** How long until the loss is worth telling, or null when there is nothing to wait for. */
    var millisUntilLost: Long? = null
        private set

    /** Takes a status, or looks again at the last one after some time. */
    fun update(status: MonitorStatus, nowMillis: Long) {
        if (status.link == MonitorLink.CONNECTED || !status.isSessionRunning) {
            lostAtMillis = null
            isLost = false
            millisUntilLost = null
            return
        }
        // Trying again and again is all one loss.
        val lostAt = lostAtMillis ?: nowMillis.also { lostAtMillis = it }
        val left = PATIENCE_MILLIS - (nowMillis - lostAt)
        isLost = left <= 0
        millisUntilLost = left.takeIf { it > 0 }
    }
}
