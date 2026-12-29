// Purpose: The three by three pad: eight arrows around the STOP button.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import org.astrometrics.remote.mount.LinkState
import org.astrometrics.remote.press.Arrow

private val padGap = Space.navigatorGap

/** The largest button size at which three buttons fit in this much room, kept within limits. */
fun padButtonSize(room: Dp): Dp = ((room - padGap * 2) / 3).coerceIn(Size.smallestPadButton, Size.largestPadButton)

/** The pad. It stays left to right in every language, because left must mean left. */
@Composable
fun ArrowPad(buttonSize: Dp, state: ControlState, actions: ControlActions) {
    val rows = listOf(
        listOf(Arrow.UP_LEFT, Arrow.UP, Arrow.UP_RIGHT),
        listOf(Arrow.LEFT, null, Arrow.RIGHT),
        listOf(Arrow.DOWN_LEFT, Arrow.DOWN, Arrow.DOWN_RIGHT),
    )
    CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Ltr) {
        Column(verticalArrangement = Arrangement.spacedBy(padGap)) {
            for (row in rows) {
                Row(horizontalArrangement = Arrangement.spacedBy(padGap)) {
                    for (arrow in row) {
                        if (arrow == null) {
                            StopButton(
                                size = buttonSize,
                                isEnabled = state.status.link == LinkState.CONNECTED || state.status.isAligning == true,
                                onStop = actions.stop,
                            )
                        } else {
                            ArrowButton(
                                arrow = arrow,
                                size = buttonSize,
                                isEnabled = state.status.canMove,
                                isHeld = state.heldArrow == arrow,
                                actions = actions,
                            )
                        }
                    }
                }
            }
        }
    }
}
