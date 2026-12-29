// Purpose: The alignment, tracking and park buttons, each pair in a column, so that two rows hold them all.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import org.astrometrics.remote.R
import org.astrometrics.remote.mount.LinkState

/** The panel. A pair is left out when the telescope cannot do it, and so is an empty panel. */
@Composable
fun MountButtons(state: ControlState, actions: ControlActions) {
    val status = state.status
    val isAligning = status.isAligning
    if (isAligning == null && !status.hasTracking && !status.hasPark) return
    val isReady = status.link == LinkState.CONNECTED && status.isMountReady
    val canCommand = isReady && status.isFree
    val canAlign = isReady && status.alignmentOff == null && !status.isSessionRunning
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Space.two)) {
            if (isAligning != null) {
                ButtonPair {
                    StateButton(
                        label = stringResource(R.string.alignment_start),
                        onClick = actions.startAlignment,
                        modifier = Modifier.fillMaxWidth(),
                        isSelected = isAligning,
                        isEnabled = canAlign && !isAligning,
                    )
                    StateButton(
                        label = stringResource(R.string.alignment_stop),
                        onClick = actions.stopAlignment,
                        modifier = Modifier.fillMaxWidth(),
                        isEnabled = canAlign && isAligning,
                        isDanger = true,
                    )
                }
            }
            if (status.hasTracking) {
                ButtonPair {
                    StateButton(
                        label = stringResource(R.string.tracking_on),
                        onClick = { if (status.isTracking != true) actions.setTracking(true) },
                        modifier = Modifier.fillMaxWidth(),
                        isSelected = status.isTracking == true,
                        isEnabled = canCommand,
                    )
                    StateButton(
                        label = stringResource(R.string.tracking_off),
                        onClick = { if (status.isTracking != false) actions.setTracking(false) },
                        modifier = Modifier.fillMaxWidth(),
                        isSelected = status.isTracking == false,
                        isEnabled = canCommand,
                    )
                }
            }
            if (status.hasPark) {
                ButtonPair {
                    StateButton(
                        label = stringResource(R.string.park),
                        onClick = { if (status.isParked != true) actions.setParked(true) },
                        modifier = Modifier.fillMaxWidth(),
                        isSelected = status.isParked == true,
                        // Like STOP, always there: it brings the telescope to safety.
                        isEnabled = isReady,
                    )
                    StateButton(
                        label = stringResource(R.string.unpark),
                        onClick = { if (status.isParked != false) actions.setParked(false) },
                        modifier = Modifier.fillMaxWidth(),
                        isSelected = status.isParked == false,
                        isEnabled = canCommand,
                    )
                }
            }
        }
    }
}

/** Two buttons, one above the other, in one of the panel's equal columns. */
@Composable
private fun RowScope.ButtonPair(buttons: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(Space.two), content = buttons)
}
