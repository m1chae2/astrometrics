// Purpose: Choose how fast the telescope moves.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import org.astrometrics.remote.R
import org.astrometrics.remote.mount.Speed

/** Slowest first, as the mount lists its speeds. */
private val plainNames =
    listOf(R.string.speed_slowest, R.string.speed_slow, R.string.speed_fast, R.string.speed_fastest)

/**
 * One choice per speed the mount offers. Shows nothing when it offers none.
 * Choices that do not fit on one line go to the next, so none is ever hidden.
 */
@Composable
fun SpeedPicker(speeds: List<Speed>, selectedSpeedId: String?, isEnabled: Boolean, onChoose: (String) -> Unit) {
    if (speeds.isEmpty()) return
    // Drivers use names such as "Guide" and "Find". With the usual four, plain words say more.
    val names = if (speeds.size == plainNames.size) plainNames.map { stringResource(it) } else speeds.map { it.label }
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Text(
            text = stringResource(R.string.slew_speed),
            color = look.textDim,
            style = MaterialTheme.typography.labelMedium,
            modifier = Modifier.padding(horizontal = Space.one),
        )
        EvenRows(Modifier.fillMaxWidth().selectableGroup(), gap = Space.two) {
            speeds.forEachIndexed { index, speed ->
                // Each button is at least as wide as its word needs, so no name is ever cut off.
                ToggleButton(
                    label = names[index],
                    isSelected = speed.id == selectedSpeedId,
                    onClick = { onChoose(speed.id) },
                    modifier = Modifier.widthIn(min = Size.speedButton),
                    spokenLabel = stringResource(R.string.speed_description, names[index]),
                    isEnabled = isEnabled,
                )
            }
        }
    }
}
