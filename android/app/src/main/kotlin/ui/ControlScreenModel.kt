// Purpose: The plain bundles of values and actions that the Control screen is given.
package org.astrometrics.remote.ui

import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.mount.MountStatus
import org.astrometrics.remote.press.Arrow

/**
 * Everything the Control screen shows.
 *
 * @property telescopeName The connected INDI server or desktop.
 * @property status What the telescope last reported.
 * @property heldArrow The arrow being held, or null.
 * @property isLocalNetworkRefused Whether the user refused the local network permission.
 * @property isDesktopOn True when connected through a desktop, false when straight to an INDI server.
 * @property desktopTelescope The desktop's last report of its telescope, or null.
 * @property session The desktop's observing session, or null when it does not tell.
 * @property desktopLink How the link to the desktop is doing.
 * @property isDesktopReadable False while the desktop's reports cannot be read, so that its values are old.
 */
data class ControlState(
    val telescopeName: String,
    val status: MountStatus,
    val heldArrow: Arrow?,
    val isLocalNetworkRefused: Boolean,
    val isDesktopOn: Boolean,
    val desktopTelescope: DesktopTelescope? = null,
    val session: DesktopSession? = null,
    val desktopLink: MonitorLink = MonitorLink.DISCONNECTED,
    val isDesktopReadable: Boolean = true,
)

/** Everything the user can do on the Control screen. Comparable, so that a new report does not redraw the buttons. */
data class ControlActions(
    val disconnect: () -> Unit,
    val scanCode: () -> Unit,
    val press: (Arrow) -> Long?,
    val release: (Long) -> Unit,
    val releaseAll: () -> Unit,
    val blockPresses: () -> Unit,
    val unblockPresses: () -> Unit,
    val nudge: (Arrow) -> Unit,
    val stop: () -> Unit,
    val setSpeed: (String) -> Unit,
    val setMotorPower: (Boolean) -> Unit,
    val setTracking: (Boolean) -> Unit,
    val setParked: (Boolean) -> Unit,
    val startAlignment: () -> Unit,
    val stopAlignment: () -> Unit,
)
