// Purpose: Say in one short line that something the user pressed did not work, and go away again.
package org.astrometrics.remote.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import kotlinx.coroutines.delay
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.NEAR_SUN
import org.astrometrics.remote.mount.CommandFailure
import org.astrometrics.remote.mount.FailureKind
import org.astrometrics.remote.mount.MountCommand

private const val SHOWN_MILLIS = 4_000L

/** The desktop's codes for a move that would lead too low. */
private val tooLow = setOf("below_altitude_limit", "path_below_horizon", "park_below_horizon")

/** The commands after which the user counts on a parked telescope. */
private val parkCommands = setOf(MountCommand.PARK, MountCommand.NIGHT_STOP_AND_PARK)

/** The line, for a few seconds after each new failure. That the telescope is not parked stays until it is read. */
@Composable
fun FailureNote(failure: CommandFailure?) {
    var isShown by remember(failure) { mutableStateOf(failure != null) }
    val isNotParked = failure?.command in parkCommands
    LaunchedEffect(failure) {
        if (isNotParked) return@LaunchedEffect
        delay(SHOWN_MILLIS)
        isShown = false
    }
    if (failure == null || !isShown) return
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = look.panelShape,
        color = look.menu,
        border = BorderStroke(Size.border, if (isNotParked) look.bad else look.menuEdge),
    ) {
        if (isNotParked) {
            NotParked(failure) { isShown = false }
            return@Surface
        }
        // As high as the top line and the gap below it, so that it does not cover the panel.
        Box(Modifier.heightIn(min = Size.topLine + Space.two).padding(horizontal = Space.three), Alignment.CenterStart) {
            Text(
                text = nightReason(failure) ?: stringResource(failureText(failure)),
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
    }
}

/** That the telescope is not parked, why, and a button once it is read. */
@Composable
private fun NotParked(failure: CommandFailure, onRead: () -> Unit) {
    Row(
        Modifier.padding(Space.three),
        horizontalArrangement = Arrangement.spacedBy(Space.three),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f).semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Assertive }) {
            // Without a clear answer it may be on its way to the park position after all.
            val isUnknown = failure.kind == FailureKind.NO_ANSWER || failure.kind == FailureKind.UNREADABLE
            Text(
                stringResource(if (isUnknown) R.string.maybe_not_parked else R.string.not_parked),
                color = look.bad,
                fontWeight = FontWeight.Bold,
            )
            val reason = when {
                failure.kind == FailureKind.UNREADABLE -> stringResource(R.string.answer_unreadable)
                failure.kind != FailureKind.REFUSED -> stringResource(R.string.desktop_not_reachable)
                failure.reason in tooLow -> stringResource(R.string.too_low)
                else -> failure.message
            }
            if (reason != null) Text(reason)
        }
        SecondaryButton(stringResource(R.string.ok), onRead)
    }
}

private val nightCommands =
    setOf(
        MountCommand.NIGHT_START,
        MountCommand.NIGHT_PAUSE,
        MountCommand.NIGHT_SKIP,
        MountCommand.NIGHT_REORDER,
        MountCommand.NIGHT_STOP,
    )

/** Why the desktop refused a button of the night, in its own words, or null. */
private fun nightReason(failure: CommandFailure): String? =
    failure.message?.takeIf { failure.kind == FailureKind.REFUSED && failure.command in nightCommands }

/** The words for a failure. */
private fun failureText(failure: CommandFailure): Int = when (failure.kind) {
    FailureKind.NOT_SENT, FailureKind.NO_ANSWER -> R.string.desktop_not_reachable
    FailureKind.UNREADABLE -> R.string.answer_unreadable
    FailureKind.NO_TARGET -> R.string.choose_target
    FailureKind.NO_COORDINATES -> R.string.target_no_coordinates
    FailureKind.REFUSED -> when (failure.reason) {
        in tooLow -> R.string.too_low
        NEAR_SUN -> R.string.too_near_sun
        else -> refusedText(failure.command)
    }
}

private fun refusedText(command: MountCommand): Int = when (command) {
    MountCommand.MOVE -> R.string.move_failed
    MountCommand.STOP -> R.string.stop_failed
    MountCommand.SPEED -> R.string.speed_failed
    MountCommand.TRACKING_ON -> R.string.tracking_on_failed
    MountCommand.TRACKING_OFF -> R.string.tracking_off_failed
    MountCommand.PARK -> R.string.park_failed
    MountCommand.UNPARK -> R.string.unpark_failed
    MountCommand.ALIGNMENT_START -> R.string.alignment_start_failed
    MountCommand.ALIGNMENT_STOP -> R.string.alignment_stop_failed
    MountCommand.NIGHT_START -> R.string.night_start_failed
    MountCommand.NIGHT_PAUSE -> R.string.night_pause_failed
    MountCommand.NIGHT_SKIP -> R.string.night_skip_failed
    MountCommand.NIGHT_REORDER -> R.string.night_reorder_failed
    MountCommand.NIGHT_STOP, MountCommand.NIGHT_STOP_AND_PARK -> R.string.night_stop_failed
}
