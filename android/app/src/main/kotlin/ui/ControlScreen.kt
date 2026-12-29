/*
 * Purpose: Lay out the Control screen for upright and sideways phones.
 *
 * Safety: the pad must never move while a finger is on it. Upright, it is fixed
 * to the bottom, and everything that can change is above it, in a space of its
 * own. Sideways and in a large window, it is fixed at the left, and everything else is beside it.
 */
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopSession
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.SessionPhase
import org.astrometrics.remote.mount.CommandsOff
import org.astrometrics.remote.mount.CommandsOffKind
import org.astrometrics.remote.service.StatusWording
import org.astrometrics.remote.service.Words
import org.astrometrics.remote.service.desktopPositionReadings
import org.astrometrics.remote.service.isSlewing
import org.astrometrics.remote.service.known
import org.astrometrics.remote.service.mountReadings
import org.astrometrics.remote.service.mountStateReading
import org.astrometrics.remote.service.partTone
import org.astrometrics.remote.service.statusWording

// With less room than this above the pad, the speeds scroll with the rest.
private val roomToKeepSpeedsInView = 160.dp

// What a panel takes on each side of its content: its padding and its edge.
private val panelInset = Space.two + Size.border

/** The screen with the arrows. */
@Composable
fun ControlScreen(state: ControlState, actions: ControlActions) {
    // Whatever takes this screen away, such as another tab, also ends a held arrow.
    val latestActions by rememberUpdatedState(actions)
    DisposableEffect(Unit) {
        onDispose { latestActions.releaseAll() }
    }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        // The room left for the pad inside its panel.
        val availableWidth = maxWidth - panelInset * 2
        val availableHeight = maxHeight - panelInset * 2
        if (isRoomy) {
            Column(verticalArrangement = Arrangement.spacedBy(Space.two)) {
                ControlTopLine(state, actions)
                Row(horizontalArrangement = Arrangement.spacedBy(Space.two)) {
                    Panel(title = null) {
                        ArrowPad(padButtonSize(availableHeight - Size.topLine - Space.two), state, actions)
                    }
                    MainAndSide(
                        Modifier.weight(1f),
                        main = {
                            Column(
                                Modifier.verticalScroll(rememberScrollState()),
                                verticalArrangement = Arrangement.spacedBy(Space.two),
                            ) {
                                MountPanels(state, actions)
                                StatusWords(state)
                                SpeedPicker(
                                    state.status.speeds,
                                    state.status.selectedSpeedId,
                                    state.status.isFree,
                                    actions.setSpeed,
                                )
                                MountButtons(state, actions)
                            }
                        },
                        side = { PositionPanel(state, isInSide = true) },
                    )
                }
            }
        } else if (maxWidth > maxHeight) {
            Row(horizontalArrangement = Arrangement.spacedBy(Space.two)) {
                // Scrolls only if the screen is too short for three 72 dp buttons.
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Panel(title = null) { ArrowPad(padButtonSize(availableHeight), state, actions) }
                }
                Column(
                    modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(Space.two),
                ) {
                    ControlTopLine(state, actions)
                    MountPanels(state, actions)
                    StatusWords(state)
                    SpeedPicker(state.status.speeds, state.status.selectedSpeedId, state.status.isFree, actions.setSpeed)
                    MountButtons(state, actions)
                    // Last when sideways, where there is little height, so that the speeds stay in view.
                    PositionPanel(state)
                }
            }
        } else {
            // The pad's size depends only on the screen, never on what is shown. The
            // top line and at least one row of buttons keep their room above it.
            val buttonSize = padButtonSize(minOf(availableWidth, availableHeight - Size.touchTarget * 2))
            Column(verticalArrangement = Arrangement.spacedBy(Space.two)) {
                ControlTopLine(state, actions)
                // Takes the room that the pad leaves, and scrolls when that is too little.
                AbovePad(state, actions, Modifier.weight(1f).fillMaxWidth())
                Panel(title = null, modifier = Modifier.fillMaxWidth()) {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        ArrowPad(buttonSize, state, actions)
                    }
                }
            }
        }
        // Drawn over the top line, so that nothing below it moves.
        FailureNote(state.status.failure)
    }
}

/**
 * Motor power and the position at the top, a few words about the link in the middle,
 * and the speeds just above the pad. The upper parts scroll when they do not fit.
 */
@Composable
private fun AbovePad(state: ControlState, actions: ControlActions, modifier: Modifier) {
    BoxWithConstraints(modifier) {
        val isSpeedKeptInView = maxHeight >= roomToKeepSpeedsInView
        val speeds = @Composable {
            SpeedPicker(state.status.speeds, state.status.selectedSpeedId, state.status.isFree, actions.setSpeed)
        }
        Column {
            BoxWithConstraints(Modifier.weight(1f)) {
                Column(
                    modifier = Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).heightIn(min = maxHeight),
                    verticalArrangement = Arrangement.SpaceBetween,
                ) {
                    // Always three parts, even when empty, so that each keeps its place.
                    // The space below each keeps them apart when there is so much that it scrolls.
                    Column(Modifier.padding(bottom = Space.two), Arrangement.spacedBy(Space.two)) {
                        MountPanels(state, actions)
                        MountButtons(state, actions)
                        PositionPanel(state)
                    }
                    Column(Modifier.padding(bottom = Space.two)) { StatusWords(state) }
                    Column { if (!isSpeedKeptInView) speeds() }
                }
            }
            if (isSpeedKeptInView) speeds()
        }
    }
}

/**
 * Where the telescope points: from the desktop while one is connected, and from
 * the telescope otherwise. It stays for as long as the connection does, so that
 * nothing shifts.
 *
 * @param isInSide True in the narrow column of a large window, which has no room for three readings beside each other.
 */
@Composable
private fun PositionPanel(state: ControlState, isInSide: Boolean = false) {
    val resources = LocalResources.current
    val words = Words { id, values -> resources.getString(id, *values) }
    val readings = if (state.isDesktopOn) {
        desktopPositionReadings(
            state.desktopTelescope,
            words,
            // While a session has the telescope, its target counts, as on the other screens.
            state.session?.takeIf { it.areControlsLocked }?.target ?: known(state.desktopTelescope?.targetName),
        )
    } else {
        mountReadings(state.status, words)
    }
    val isOld = state.isDesktopOn && (state.desktopLink != MonitorLink.CONNECTED || !state.isDesktopReadable)
    val isSlewing = state.isDesktopOn && state.desktopTelescope?.isSlewing == true
    ReadingsPanel(readings, isOld, isFirstBeside = !isInSide, belowFirst = mountStateReading(state.status, words, isSlewing))
}

/** The telescope's name and the three dots. */
@Composable
private fun ControlTopLine(state: ControlState, actions: ControlActions) {
    val wording = statusWording(state.status)
    TopLine(
        name = state.telescopeName,
        dotColor = toneColor(partTone(wording)),
        spoken = stringResource(
            R.string.top_line_description,
            state.telescopeName,
            stringResource(wording.textResource),
        ),
        menu = listOfNotNull(
            MenuEntry(stringResource(R.string.action_disconnect), actions.disconnect),
            MenuEntry(stringResource(R.string.scan_code), actions.scanCode).takeIf { state.isDesktopOn },
        ),
    )
}

/** Motor power and any message about the mount. */
@Composable
private fun MountPanels(state: ControlState, actions: ControlActions) {
    state.status.isMotorPowerOn?.let { isOn -> MotorPower(isOn, actions.setMotorPower) }
    state.status.problem?.let { MessageCard(it) }
    if (state.status.isSessionRunning) {
        MessageCard(sessionText(state.session, known(state.desktopTelescope?.targetName)))
    } else {
        (state.status.commandsOff ?: state.status.alignmentOff)?.let { MessageCard(commandsOffText(it)) }
    }
    if (state.isDesktopOn) RefusedCard(state.desktopLink)
    if (state.isLocalNetworkRefused) LocalNetworkRefusedCard()
}

/** What the telescope is busy with, and that the controls wait for it. */
@Composable
private fun sessionText(session: DesktopSession?, telescopeTarget: String?): String {
    val target = session?.target ?: telescopeTarget
    return when {
        session?.phase == SessionPhase.PAUSED -> stringResource(R.string.session_paused)
        target != null && session?.isImaging == true -> stringResource(R.string.session_imaging, target)
        else -> stringResource(R.string.session_running)
    }
}

/** Why the desktop may not command the telescope now. It never names other software: that says nothing here. */
@Composable
private fun commandsOffText(off: CommandsOff): String = stringResource(
    when (off.kind) {
        CommandsOffKind.CHECKING -> R.string.commands_checking
        CommandsOffKind.OTHER_SOFTWARE -> R.string.commands_off
        CommandsOffKind.SIMULATOR -> R.string.commands_off_simulator
    },
)

/** A few words in the free space above the speeds while the mount is not ready. */
@Composable
private fun StatusWords(state: ControlState) {
    val wording = statusWording(state.status)
    if (wording == StatusWording.CONNECTED || wording == StatusWording.MOVING || wording == StatusWording.DISCONNECTED) {
        return
    }
    Text(
        text = stringResource(wording.textResource),
        color = look.textDim,
        textAlign = TextAlign.Center,
        modifier = Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite },
    )
}
