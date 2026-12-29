// Purpose: One hold-to-move arrow. Safety code: every way of letting go must end the move.
package org.astrometrics.remote.ui

import android.view.HapticFeedbackConstants
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntSize
import org.astrometrics.remote.R
import org.astrometrics.remote.press.Arrow

/** The words a screen reader says for each arrow. */
private fun descriptionResource(arrow: Arrow): Int = when (arrow) {
    Arrow.UP_LEFT -> R.string.arrow_up_left
    Arrow.UP -> R.string.arrow_up
    Arrow.UP_RIGHT -> R.string.arrow_up_right
    Arrow.LEFT -> R.string.arrow_left
    Arrow.RIGHT -> R.string.arrow_right
    Arrow.DOWN_LEFT -> R.string.arrow_down_left
    Arrow.DOWN -> R.string.arrow_down
    Arrow.DOWN_RIGHT -> R.string.arrow_down_right
}

/** True while the finger is still on the button. */
private fun isInside(position: Offset, size: IntSize): Boolean =
    position.x >= 0f && position.y >= 0f && position.x < size.width && position.y < size.height

/** An arrow that moves the telescope for as long as a finger stays on it. */
@Composable
fun ArrowButton(arrow: Arrow, size: Dp, isEnabled: Boolean, isHeld: Boolean, actions: ControlActions) {
    val latestActions by rememberUpdatedState(actions)
    val view = LocalView.current
    val description = stringResource(descriptionResource(arrow))
    val nudgeLabel = stringResource(R.string.nudge_action)

    // Ends the move if this button is removed or switched off while held.
    DisposableEffect(arrow, isEnabled) {
        onDispose { latestActions.releaseAll() }
    }

    val press = Modifier.pointerInput(arrow, isEnabled) {
        if (!isEnabled) return@pointerInput
        awaitEachGesture {
            val down = awaitFirstDown()
            // Taking the touch keeps the page from scrolling under the finger.
            down.consume()
            var pressNumber: Long? = null
            try {
                pressNumber = latestActions.press(arrow)
                if (pressNumber != null) {
                    view.performHapticFeedback(HapticFeedbackConstants.CONTEXT_CLICK)
                    while (true) {
                        val event = awaitPointerEvent()
                        val finger = event.changes.firstOrNull { it.id == down.id } ?: break
                        val isStillHolding = finger.pressed &&
                            !finger.isConsumed &&
                            event.changes.count { it.pressed } == 1 &&
                            isInside(finger.position, this.size)
                        event.changes.forEach { it.consume() }
                        if (!isStillHolding) break
                    }
                }
            } finally {
                pressNumber?.let { latestActions.release(it) }
            }
        }
    }

    // Screen reader users cannot hold, so both actions give one short nudge.
    val spoken = Modifier.clearAndSetSemantics {
        contentDescription = description
        role = Role.Button
        if (isEnabled) {
            onClick(label = nudgeLabel) {
                latestActions.nudge(arrow)
                true
            }
            customActions = listOf(
                CustomAccessibilityAction(nudgeLabel) {
                    latestActions.nudge(arrow)
                    true
                },
            )
        } else {
            disabled()
        }
    }

    // While held it takes the lighter color of a command in progress.
    val colors = when {
        !isEnabled -> look.disabled
        isHeld -> look.held
        look.style == AppStyle.MATERIAL -> look.neutral
        else -> look.primary
    }
    Surface(
        shape = look.padShape,
        color = colors.fill,
        contentColor = colors.content,
        border = BorderStroke(Size.border, colors.edge),
        modifier = Modifier
            .size(size)
            .then(press)
            .then(spoken),
    ) {
        Box(contentAlignment = Alignment.Center) {
            Icon(
                painter = painterResource(R.drawable.ic_arrow_up),
                contentDescription = null,
                modifier = Modifier.size(size / 2).rotate(arrow.rotationDegrees),
            )
        }
    }
}
