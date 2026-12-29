// Purpose: The eight arrows of the pad and the mount directions each one stands for.
package org.astrometrics.remote.press

import org.astrometrics.remote.mount.Direction

/**
 * One arrow of the pad. On a Dobsonian telescope north and south move it up and
 * down, and east and west move it right and left. A corner arrow is one of each.
 *
 * @property directions The mount directions held while this arrow is held.
 * @property rotationDegrees How far the upward arrow picture is turned, clockwise.
 */
enum class Arrow(val directions: Set<Direction>, val rotationDegrees: Float) {
    UP_LEFT(setOf(Direction.NORTH, Direction.WEST), 315f),
    UP(setOf(Direction.NORTH), 0f),
    UP_RIGHT(setOf(Direction.NORTH, Direction.EAST), 45f),
    LEFT(setOf(Direction.WEST), 270f),
    RIGHT(setOf(Direction.EAST), 90f),
    DOWN_LEFT(setOf(Direction.SOUTH, Direction.WEST), 225f),
    DOWN(setOf(Direction.SOUTH), 180f),
    DOWN_RIGHT(setOf(Direction.SOUTH, Direction.EAST), 135f),
}
