// Purpose: Turn motor power on or off, as a pair of buttons like the desktop's "Tracking ON" and "OFF".
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import org.astrometrics.remote.R

/** The two buttons. Pressing the one already in use does nothing. */
@Composable
fun MotorPower(isOn: Boolean, onChange: (Boolean) -> Unit) {
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        FlowRow(
            modifier = Modifier.fillMaxWidth().selectableGroup(),
            horizontalArrangement = Arrangement.spacedBy(Space.two),
        ) {
            ToggleButton(
                label = stringResource(R.string.motors_on),
                isSelected = isOn,
                onClick = { if (!isOn) onChange(true) },
                modifier = Modifier.weight(1f),
            )
            ToggleButton(
                label = stringResource(R.string.motors_off),
                isSelected = !isOn,
                onClick = { if (isOn) onChange(false) },
                modifier = Modifier.weight(1f),
            )
        }
    }
}
