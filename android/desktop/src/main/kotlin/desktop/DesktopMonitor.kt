// Purpose: Say what the app needs from a link to the desktop app.
package org.astrometrics.remote.desktop

import kotlinx.coroutines.flow.StateFlow
import org.astrometrics.remote.mount.MountConnection

/** How the link to the desktop app is doing. KEY_REFUSED is not retried: the desktop's code must be scanned again. */
enum class MonitorLink { DISCONNECTED, CONNECTING, CONNECTED, RETRYING, KEY_REFUSED }

/**
 * What the app knows about the desktop.
 *
 * @property link The state of the link.
 * @property message What was last heard, kept while the link is lost.
 * @property heardAtMillis When that arrived, as clock time in milliseconds.
 * @property isAnswering False while the link is up, but the desktop leaves short questions unanswered. It only
 *   reports what changes, so its silence alone says nothing.
 * @property isReadable False once a report came that this app cannot read, until the next one that it can. [message]
 *   is then the one before.
 * @property isSessionRunning Whether a session was running when the desktop was last heard. Kept while the link is lost.
 */
data class MonitorStatus(
    val link: MonitorLink = MonitorLink.DISCONNECTED,
    val message: MonitorMessage? = null,
    val heardAtMillis: Long? = null,
    val isSessionRunning: Boolean = false,
    val isAnswering: Boolean = true,
    val isReadable: Boolean = true,
)

/** A link to one desktop app. No function here waits for the network. */
interface DesktopMonitor {
    val status: StateFlow<MonitorStatus>

    /**
     * The desktop's telescope, driven through the desktop as its own buttons do.
     * It shares this link: [connect] and [close] here are the ones that count.
     */
    val mount: MountConnection

    /** Tonight's plan and the last picture, over this same link. */
    val night: DesktopNight

    /** Image processing, over this same link. */
    val processing: DesktopProcessing

    /** Opens the link, and keeps trying when it cannot be reached or is lost. */
    fun connect()

    /** Ends a held move, then closes the link for good. */
    fun close()

    /**
     * Connects again at once when the link may be dead: nothing has been heard
     * for longer than the ping interval, or a retry is being waited for.
     */
    fun checkNow()
}
