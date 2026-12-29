/*
 * Purpose: Say what the app needs from any telescope mount.
 *
 * The screens and the notification know only this file. Today the one
 * implementation talks to an INDI server. A later one can talk to the
 * Astrometrics backend without any change to the screens.
 */
package org.astrometrics.remote.mount

import kotlinx.coroutines.flow.StateFlow

/** A direction the mount can turn. The two axes are independent, so a corner is one of each. */
enum class Direction { NORTH, SOUTH, EAST, WEST }

/** How the link to the telescope's computer is doing. An unreachable telescope is a status, not an error. */
enum class LinkState { DISCONNECTED, CONNECTING, CONNECTED, RETRYING }

/** One speed the mount offers. [id] is the mount's own name for it. */
data class Speed(val id: String, val label: String)

/** Something a user asked of a telescope that can fail with a message. */
enum class MountCommand {
    MOVE,
    STOP,
    SPEED,
    TRACKING_ON,
    TRACKING_OFF,
    PARK,
    UNPARK,
    ALIGNMENT_START,
    ALIGNMENT_STOP,
    NIGHT_START,
    NIGHT_PAUSE,
    NIGHT_SKIP,
    NIGHT_REORDER,
    NIGHT_STOP,
    NIGHT_STOP_AND_PARK,
}

/** Why a command did not do what was asked. */
enum class FailureKind {
    /** The link was not up, so nothing was sent. */
    NOT_SENT,

    /** The link ended before an answer came. */
    NO_ANSWER,

    /** The desktop answered that it could not. */
    REFUSED,

    /** The desktop answered in a way that this app cannot read, so it may have done it. */
    UNREADABLE,

    /** An alignment needs a target picked on the computer, and none is. */
    NO_TARGET,

    /** The picked target has no coordinates. */
    NO_COORDINATES,
}

/**
 * One failed command.
 *
 * @property reason The desktop's code for why it refused, such as "below_altitude_limit", or null.
 * @property message Why it refused, in the desktop's own words, or null.
 */
data class CommandFailure(
    val command: MountCommand,
    val kind: FailureKind,
    val reason: String? = null,
    val message: String? = null,
)

/** Why this app may not command a part of the telescope. */
enum class CommandsOffKind {
    /** Not known yet. */
    CHECKING,

    /** Other software controls the equipment. */
    OTHER_SOFTWARE,

    /** The simulator is up, but the app has no command of it yet. */
    SIMULATOR,
}

/** The commands are off, for this reason. */
data class CommandsOff(val kind: CommandsOffKind)

/**
 * Everything the screens show about the mount, as the mount last reported it.
 *
 * @property link The state of the link to the telescope's computer.
 * @property mountName The mount's name, or null until one is found.
 * @property isMountReady True when the mount itself accepts commands.
 * @property moving The directions the mount reports it is turning.
 * @property speeds The speeds the mount offers, slowest first. Empty when it has no speed setting.
 * @property selectedSpeedId The speed in use, or null when not known.
 * @property isMotorPowerOn Whether the motors have power, or null when the mount has no such switch.
 * @property isTracking Whether the mount follows the sky, or null when it has no tracking switch.
 * @property isParked Whether the mount is parked, or parking, or null when it cannot park.
 * @property hasTracking Whether there is tracking to turn on and off.
 * @property hasPark Whether the mount can be parked.
 * @property isAligning Whether an alignment is running, or null when this link cannot align.
 * @property commandsOff Why the mount may not be moved from here, or null when it may.
 * @property alignmentOff Why an alignment may not be started from here, or null when it may.
 * @property isSessionRunning True while a session runs or is paused. Only a stop and a park are then allowed.
 * @property failure The last command that failed with something to say, or null.
 * @property problem Why the last command failed, in the mount's words, or null.
 * @property rightAscensionHours Where the mount points among the stars, east to west, in hours, or null.
 * @property declinationDegrees The same, north to south, in degrees, or null.
 * @property altitudeDegrees How high the mount points above the horizon, or null.
 * @property azimuthDegrees The compass direction it points, clockwise from north, or null.
 * @property site Where the mount says it stands, or null.
 */
data class MountStatus(
    val link: LinkState = LinkState.DISCONNECTED,
    val mountName: String? = null,
    val isMountReady: Boolean = false,
    val moving: Set<Direction> = emptySet(),
    val speeds: List<Speed> = emptyList(),
    val selectedSpeedId: String? = null,
    val isMotorPowerOn: Boolean? = null,
    val isTracking: Boolean? = null,
    val isParked: Boolean? = null,
    val hasTracking: Boolean = isTracking != null,
    val hasPark: Boolean = isParked != null,
    val isAligning: Boolean? = null,
    val commandsOff: CommandsOff? = null,
    val alignmentOff: CommandsOff? = null,
    val isSessionRunning: Boolean = false,
    val failure: CommandFailure? = null,
    val problem: String? = null,
    val rightAscensionHours: Double? = null,
    val declinationDegrees: Double? = null,
    val altitudeDegrees: Double? = null,
    val azimuthDegrees: Double? = null,
    val site: Site? = null,
) {
    /** True when an arrow press can be expected to move the mount. */
    val canMove: Boolean
        get() = link == LinkState.CONNECTED && isMountReady && isMotorPowerOn != false && isFree

    /** True when nothing else has the mount: no other software, and no session. */
    val isFree: Boolean get() = commandsOff == null && !isSessionRunning
}

/**
 * A link to one mount.
 *
 * No function here waits for the network: each returns at once, and [status]
 * tells what came of it. They may be called from any thread.
 *
 * Rules every implementation keeps:
 * - A stop always wins. It overtakes and cancels any move not sent yet.
 * - A move is never remembered: after a lost link comes back, nothing moves
 *   until [hold] is called again, and the first thing sent is a stop.
 * - While directions are held, the press is repeated, so that a mount which
 *   watches for the repeats can stop by itself when the phone is gone.
 */
interface MountConnection {
    val status: StateFlow<MountStatus>

    /** Opens the link, and keeps trying when it cannot be reached or is lost. */
    fun connect()

    /** Stops the mount if this connection was moving it, then closes the link for good. */
    fun close()

    /**
     * Turns the mount in these directions until the next call. Does nothing when the mount cannot move.
     * An empty set ends a move this connection started, and leaves a move of another program alone.
     * [stopEverything] ends every move.
     */
    fun hold(directions: Set<Direction>)

    /** Sends the mount's own abort command as well as the end of any move. */
    fun stopEverything()

    /** Chooses one of [MountStatus.speeds]. */
    fun setSpeed(id: String)

    /** Turns motor power on or off, where the mount has such a switch. */
    fun setMotorPower(isOn: Boolean)

    /** Turns tracking of the sky on or off, where the mount has such a switch. */
    fun setTracking(isOn: Boolean)

    /** Parks or unparks, where the mount can. A stop cancels a park not sent yet. */
    fun setParked(isParked: Boolean)

    /** Aligns the telescope on the target picked on the computer, where the link can. */
    fun startAlignment() = Unit

    /** Ends an alignment, where the link can. */
    fun stopAlignment() = Unit
}
