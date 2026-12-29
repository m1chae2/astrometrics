// Purpose: Decide which short words describe the mount, for the screen and the notification.
package org.astrometrics.remote.service

import org.astrometrics.remote.R
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.mount.MountStatus

/**
 * The things the app can say about the mount in a word or two.
 *
 * @property textResource The words.
 * @property chipResource A very short form, for the status bar chip.
 */
enum class StatusWording(val textResource: Int, val chipResource: Int) {
    DISCONNECTED(R.string.status_disconnected, R.string.chip_off),
    CONNECTING(R.string.status_connecting, R.string.chip_wait),
    RETRYING(R.string.status_retrying, R.string.chip_wait),
    CONNECTED(R.string.status_connected, R.string.chip_ready),
    MOVING(R.string.status_moving, R.string.chip_moving),
    MOUNT_NOT_READY(R.string.status_mount_not_ready, R.string.chip_wait),
    MOTORS_OFF(R.string.status_motors_off, R.string.chip_off),
    ;

    /** True when a telescope answers. Without one, the lock screen shows nothing. */
    val isTelescopeConnected: Boolean get() = this in setOf(CONNECTED, MOVING, MOTORS_OFF)
}

/** The color of a state's dot and words, the same on screen and in the notification. Null is plain gray. */
fun partTone(wording: StatusWording): PartTone? = when (wording) {
    StatusWording.DISCONNECTED, StatusWording.CONNECTING, StatusWording.MOVING -> null
    StatusWording.CONNECTED -> PartTone.GOOD
    StatusWording.RETRYING,
    StatusWording.MOUNT_NOT_READY,
    StatusWording.MOTORS_OFF,
    -> PartTone.CAUTION
}

/** The line of the telescope notification: a colored dot and the state. */
fun mountStateParts(wording: StatusWording, words: Words): List<TextPart> =
    stateParts(words.text(wording.textResource), partTone(wording), words)

/** Picks the words for a status. A reported move wins over "not ready", so motion is never hidden. */
fun statusWording(status: MountStatus): StatusWording = when (status.link) {
    LinkState.DISCONNECTED -> StatusWording.DISCONNECTED
    LinkState.CONNECTING -> StatusWording.CONNECTING
    LinkState.RETRYING -> StatusWording.RETRYING
    LinkState.CONNECTED -> when {
        status.moving.isNotEmpty() -> StatusWording.MOVING
        !status.isMountReady -> StatusWording.MOUNT_NOT_READY
        status.isMotorPowerOn == false -> StatusWording.MOTORS_OFF
        else -> StatusWording.CONNECTED
    }
}
