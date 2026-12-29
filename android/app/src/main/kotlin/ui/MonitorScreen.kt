// Purpose: The Tonight screen: how the night goes, its plan and the last picture.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.time.ZoneId
import kotlinx.coroutines.delay
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopNight
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.NIGHT_JOB_TYPE
import org.astrometrics.remote.mount.CommandFailure
import org.astrometrics.remote.service.DesktopState
import org.astrometrics.remote.service.ExposureClock
import org.astrometrics.remote.service.Words
import org.astrometrics.remote.service.clockTime
import org.astrometrics.remote.service.desktopReadings
import org.astrometrics.remote.service.desktopState
import org.astrometrics.remote.service.isFromTonight
import org.astrometrics.remote.service.isTargetRun
import org.astrometrics.remote.service.known
import org.astrometrics.remote.service.linkTone
import org.astrometrics.remote.service.linkWord
import org.astrometrics.remote.service.secondsLeft
import org.astrometrics.remote.service.sinceFocus

/** Two panes need this much width: the narrowest window that Android calls medium. */
private val roomForTwoPanes = 600.dp

/** Often enough that no second is skipped. */
private const val COUNTDOWN_STEP_MILLIS = 200L

/** Everything the user can do on the Tonight screen. Comparable, so that a new report does not redraw the buttons. */
data class MonitorActions(
    val disconnect: () -> Unit,
    val scanCode: () -> Unit,
)

/** Says what to do when the desktop or the phone refused the other. */
@Composable
fun RefusedCard(link: MonitorLink) {
    if (link == MonitorLink.KEY_REFUSED) MessageCard(stringResource(R.string.key_refused))
}

/**
 * The top line, any message, and the panels.
 *
 * @param night Tonight's plan and the last picture, or null while no desktop is connected.
 * @param failure The last command that failed, or null.
 */
@Composable
fun MonitorScreen(
    name: String,
    status: MonitorStatus,
    isLocalNetworkRefused: Boolean,
    actions: MonitorActions,
    night: DesktopNight?,
    failure: CommandFailure?,
) {
    val resources = LocalResources.current
    val words = Words { id, values -> resources.getString(id, *values) }
    val state = desktopState(status, words, clockTime(LocalContext.current))
    Box(Modifier.fillMaxSize()) {
        MonitorPanels(name, status, state, words, isLocalNetworkRefused, actions, night)
        // Drawn over the top line, so that nothing below it moves.
        FailureNote(failure)
    }
}

/** The desktop's name and the three dots, on each of its screens. */
@Composable
fun DesktopTopLine(name: String, link: MonitorLink, actions: MonitorActions) {
    val resources = LocalResources.current
    val words = Words { id, values -> resources.getString(id, *values) }
    TopLine(
        name = name,
        dotColor = toneColor(linkTone(link)),
        spoken = stringResource(R.string.top_line_description, name, linkWord(link, words)),
        menu = listOf(
            MenuEntry(stringResource(R.string.action_disconnect), actions.disconnect),
            MenuEntry(stringResource(R.string.scan_code), actions.scanCode),
        ),
    )
}

/** The top line and the panels. */
@Composable
private fun MonitorPanels(
    name: String,
    status: MonitorStatus,
    state: DesktopState,
    words: Words,
    isLocalNetworkRefused: Boolean,
    actions: MonitorActions,
    night: DesktopNight?,
) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(Space.two)) {
        DesktopTopLine(name, status.link, actions)
        val formatTime = clockTime(LocalContext.current)
        val telescope = status.message?.telescope
        val running = status.message?.jobs.orEmpty().filter { it.isRunning }
        val targetRun = running.firstOrNull { isTargetRun(it, state, telescope?.filterName) }
        // The run of the night has a panel of its own.
        val otherJobs = running.filter { it != targetRun && it.type != NIGHT_JOB_TYPE }
        val plan = night?.plan?.collectAsStateWithLifecycle()?.value
        // While a session runs its pictures count, and not a job of one of its steps.
        // A pause keeps what is taken.
        val isInSession = status.message?.session?.areControlsLocked == true
        val progress = if (isInSession) plan?.current?.progressPercent else targetRun?.progressPercent
        val lastImage = night?.lastImage?.collectAsStateWithLifecycle()?.value
            ?.takeIf { isFromTonight(it, plan?.startsMillis, System.currentTimeMillis(), ZoneId.systemDefault()) }
        val areValuesOld = state.isOld || state.isDoubtful
        PanelsInPlace(
            Modifier.weight(1f),
            messages = {
                if (isLocalNetworkRefused) LocalNetworkRefusedCard()
                RefusedCard(status.link)
            },
            state = { hasButtons ->
                StatePanel(state, sinceFocus(telescope, words), known(telescope?.filterName), progress) {
                    if (hasButtons && plan != null) NightActions(plan, night, words, state.isOld)
                }
            },
            readings = { MainReadings(status, words, areValuesOld) },
            tonight = { isRow ->
                if (plan != null) NightPanel(plan, night, words, areValuesOld || plan.isOld, state.isOld, formatTime, isRow) else EmptyNightPanel()
            },
            image = { isFilling ->
                if (lastImage != null) {
                    LastImagePanel(lastImage, plan, words, isFilling)
                } else if (isFilling) {
                    NoImagePanel()
                }
            },
            jobs = { if (otherJobs.isNotEmpty()) JobsPanel(otherJobs, state.isOld) },
        )
    }
}

/**
 * The groups of panels: stacked, in two columns where there is room, as on a sideways phone, or in a large
 * window as on the desktop, with the night in a row across the top.
 *
 * @param state It is told whether the buttons of the session belong in it.
 * @param tonight It is told whether its cards stand in a row. Then the buttons are in it.
 * @param image It is told whether to take all the room there is.
 */
@Composable
private fun PanelsInPlace(
    modifier: Modifier,
    messages: @Composable () -> Unit,
    state: @Composable (hasButtons: Boolean) -> Unit,
    readings: @Composable () -> Unit,
    tonight: @Composable (isRow: Boolean) -> Unit,
    image: @Composable (isFilling: Boolean) -> Unit,
    jobs: @Composable () -> Unit,
) {
    BoxWithConstraints(modifier) {
        if (isRoomy) {
            Column(verticalArrangement = Arrangement.spacedBy(Space.two)) {
                messages()
                tonight(true)
                MainAndSide(
                    Modifier.weight(1f),
                    main = { image(true) },
                    side = {
                        state(false)
                        readings()
                        jobs()
                    },
                )
            }
        } else if (maxWidth >= roomForTwoPanes) {
            Row(horizontalArrangement = Arrangement.spacedBy(Space.two)) {
                Pane(Modifier.weight(1f)) {
                    messages()
                    state(true)
                    tonight(false)
                }
                Pane(Modifier.weight(1f)) {
                    readings()
                    image(false)
                    jobs()
                }
            }
        } else {
            Pane(Modifier.fillMaxSize()) {
                messages()
                state(true)
                readings()
                tonight(false)
                image(false)
                jobs()
            }
        }
    }
}

/** Panels below each other, which scroll when they do not fit. */
@Composable
private fun Pane(modifier: Modifier, content: @Composable () -> Unit) {
    Column(modifier.verticalScroll(rememberScrollState()), Arrangement.spacedBy(Space.two)) { content() }
}

/** The large readings. On their own, so that each second of the countdown redraws only this panel. */
@Composable
private fun MainReadings(status: MonitorStatus, words: Words, isOld: Boolean) {
    // Values that are no longer current do not count down.
    val secondsLeft = exposureSecondsLeft(status).takeUnless { isOld }
    ReadingsPanel(
        desktopReadings(status.message?.telescope, words, secondsLeft),
        isOld,
        valueStyle = largeReadingStyle,
    )
}

/** The seconds left of the running exposure, counted here between the desktop's reports. */
@Composable
private fun exposureSecondsLeft(status: MonitorStatus): Int {
    val clock = remember { ExposureClock() }
    val endsAt = remember(status) {
        clock.endsAt(status.message?.telescope?.cameraStatus, status.heardAtMillis)
    }
    val left by produceState(secondsLeft(endsAt, System.currentTimeMillis()), endsAt) {
        while (true) {
            value = secondsLeft(endsAt, System.currentTimeMillis())
            if (value == 0) break
            delay(COUNTDOWN_STEP_MILLIS)
        }
    }
    return left
}
