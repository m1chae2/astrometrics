// Purpose: The red STOP button in the middle of the pad.
package org.astrometrics.remote.ui

import android.view.HapticFeedbackConstants
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import org.astrometrics.remote.R

/** Stops the telescope as soon as a finger touches it, without waiting for the finger to lift. */
@Composable
fun StopButton(size: Dp, isEnabled: Boolean, onStop: () -> Unit) {
    val latestOnStop by rememberUpdatedState(onStop)
    val view = LocalView.current
    val description = stringResource(R.string.stop_description)
    // Sized from the button, so a large font setting cannot cut the word off.
    val textSize = with(LocalDensity.current) { (size / 4.5f).toSp() }
    val colors = if (isEnabled) look.danger else look.disabled
    Surface(
        shape = look.padShape,
        color = colors.fill,
        contentColor = colors.content,
        modifier = Modifier
            .size(size)
            .pointerInput(isEnabled) {
                if (!isEnabled) return@pointerInput
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false).consume()
                    view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
                    latestOnStop()
                }
            }
            .clearAndSetSemantics {
                contentDescription = description
                role = Role.Button
                if (isEnabled) {
                    onClick {
                        latestOnStop()
                        true
                    }
                } else {
                    disabled()
                }
            },
    ) {
        Box(contentAlignment = Alignment.Center) {
            Text(stringResource(R.string.stop_button), fontSize = textSize, fontWeight = FontWeight.Bold)
        }
    }
}
