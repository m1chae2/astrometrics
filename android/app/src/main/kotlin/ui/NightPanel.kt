// Purpose: Tonight's plan as cards, and the buttons that start, pause, skip and stop it.
package org.astrometrics.remote.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.inset
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopNight
import org.astrometrics.remote.desktop.EventState
import org.astrometrics.remote.desktop.ExposureRow
import org.astrometrics.remote.desktop.NightPlan
import org.astrometrics.remote.desktop.NightRequest
import org.astrometrics.remote.desktop.PlannedObservation
import org.astrometrics.remote.desktop.RunState
import org.astrometrics.remote.desktop.StartChecks
import org.astrometrics.remote.service.CardChip
import org.astrometrics.remote.service.NightGap
import org.astrometrics.remote.service.SetupCard
import org.astrometrics.remote.service.Words
import org.astrometrics.remote.service.cardChip
import org.astrometrics.remote.service.darkRows
import org.astrometrics.remote.service.darknessLeft
import org.astrometrics.remote.service.exposureName
import org.astrometrics.remote.service.gapsBefore
import org.astrometrics.remote.service.moveMessage
import org.astrometrics.remote.service.nextQuestion
import org.astrometrics.remote.service.nightMessage
import org.astrometrics.remote.service.nightState
import org.astrometrics.remote.service.rowsToShow
import org.astrometrics.remote.service.runTime
import org.astrometrics.remote.service.secondsLeft
import org.astrometrics.remote.service.setupCard
import org.astrometrics.remote.service.spanOfTime
import org.astrometrics.remote.service.startMessage
import org.astrometrics.remote.service.targetTime
import org.astrometrics.remote.service.timeLeft

/** How strongly a chip is filled and edged with its color. */
private const val CHIP_FILL = 0.15f
private const val CHIP_EDGE = 0.5f

/** How strongly the card of what runs now is filled with its color. */
private const val LIVE_FILL = 0.14f

/** How strong the edge of a gap is drawn. */
private const val GAP_EDGE = 0.6f

/** Which question is open. */
private enum class NightQuestion { START, NEXT, STOP }

/**
 * The buttons of the session, for the top panel, so that nobody has to scroll past the cards to skip.
 * The desktop says which there are. Whatever moves the telescope, or cannot be undone, asks first.
 *
 * @param isOld True while the desktop cannot be heard. The buttons are then off: no command is kept for later.
 * @param isBesideTitle True for buttons only as wide as their words, false for buttons that fill the width.
 */
@Composable
fun NightActions(plan: NightPlan, night: DesktopNight, words: Words, isOld: Boolean, isBesideTitle: Boolean = false) {
    // Kept with the observation it was asked about, so that it never applies to the next one.
    var question by rememberSaveable { mutableStateOf<NightQuestion?>(null) }
    var askedAbout by rememberSaveable { mutableStateOf<String?>(null) }
    val target = plan.currentId ?: plan.session?.target
    NightButtons(plan, night, isOld, isBesideTitle) { asked ->
        askedAbout = target
        question = asked
    }
    val open = question?.takeIf { askedAbout == target && !isOld && plan.allows(it) } ?: return
    NightDialog(open, plan, night, words, onClose = { question = null })
}

/** True in a row of cards, which are narrow and high, so that their words stand below each other. */
private val LocalIsInRow = staticCompositionLocalOf { false }

/**
 * The plan of the night as it is carried out: what is being done, what comes next, and when.
 *
 * @param isOld True when the plan is no longer current.
 * @param isOutOfReach True while the desktop cannot be heard. Only then the buttons are off.
 * @param isRow True for cards beside each other, with the buttons of the session above them, as on the desktop.
 */
@Composable
fun NightPanel(
    plan: NightPlan,
    night: DesktopNight,
    words: Words,
    isOld: Boolean,
    isOutOfReach: Boolean,
    formatTime: (Long) -> String,
    isRow: Boolean,
) {
    val hours = plan.hours?.takeIf { plan.observations.isNotEmpty() }
    val evening = @Composable {
        if (hours != null) {
            SunTimes(
                SunTime(R.drawable.ic_sunset, R.string.spoken_sunset, hours.sunsetMillis),
                SunTime(R.drawable.ic_dark, R.string.spoken_dark_starts, hours.darkStartsMillis),
                formatTime,
            )
        }
    }
    val morning = @Composable {
        if (hours != null) {
            SunTimes(
                SunTime(R.drawable.ic_dark, R.string.spoken_dark_ends, hours.darkEndsMillis),
                SunTime(R.drawable.ic_sunrise, R.string.spoken_sunrise, hours.sunriseMillis),
                formatTime,
            )
        }
    }
    val darkness = darknessLeft(plan, words, formatTime)
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.one), verticalArrangement = Arrangement.spacedBy(Space.two)) {
            Row(horizontalArrangement = Arrangement.spacedBy(Space.four), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) {
                    Heading(
                        nightState(plan, words),
                        if (plan.run == RunState.PAUSING && plan.asked == null) look.caution else look.textDim,
                        timeLeft = secondsLeft(plan).takeIf { it > 0 }?.let { spanOfTime(it, words) },
                    )
                }
                if (isRow) NightActions(plan, night, words, isOutOfReach, isBesideTitle = true)
            }
            if (plan.isOld && !isOutOfReach) {
                Text(stringResource(R.string.plan_is_old), color = look.caution, style = MaterialTheme.typography.bodyMedium)
            }
            nightMessage(plan)?.let { NightMessage(it, plan.session?.isFailed == true, isOld) }
            if (isRow) {
                CompositionLocalProvider(LocalIsInRow provides true) {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(Space.two),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        evening()
                        // As high as the highest card. It scrolls sideways when the night is long.
                        Row(
                            Modifier.weight(1f).scrollsSideways().height(IntrinsicSize.Max),
                            horizontalArrangement = Arrangement.spacedBy(Space.two),
                        ) {
                            NightCards(plan, night, words, isOld, formatTime)
                            darkness?.let { GapCard(it, isOld, R.drawable.ic_dark, R.string.spoken_darkness_left) }
                            plan.darks?.let { DarksCard(it, plan, words, isOld) }
                        }
                        morning()
                    }
                }
            } else {
                evening()
                NightCards(plan, night, words, isOld, formatTime)
                darkness?.let { GapCard(it, isOld, R.drawable.ic_dark, R.string.spoken_darkness_left) }
                morning()
                plan.darks?.let { DarksCard(it, plan, words, isOld) }
            }
        }
    }
}

/** The targets, each with what stands before it: first the time with nothing to do, then its setup. */
@Composable
private fun NightCards(plan: NightPlan, night: DesktopNight, words: Words, isOld: Boolean, formatTime: (Long) -> String) {
    val isRow = LocalIsInRow.current
    val byId = plan.observations.associateBy { it.id }
    val canReorder = plan.canReorder && plan.asked == null && !isOld
    val gaps = gapsBefore(plan, words, formatTime)
    val setups = plan.observations.map { setupCard(it, plan, words, formatTime) }
    val before = plan.observations.indices.filter { it in gaps || setups[it] != null }.associateWith { place ->
        @Composable {
            val cards = @Composable {
                gaps[place]?.let { GapCard(it, isOld) }
                setups[place]?.let { SetupCardRow(it, plan, isOld) }
            }
            if (isRow) {
                Row(Modifier.fillMaxHeight(), Arrangement.spacedBy(Space.two)) { cards() }
            } else {
                Column(verticalArrangement = Arrangement.spacedBy(Space.two)) { cards() }
            }
        }
    }
    ReorderCards(
        isRow,
        plan.observations.map { it.id },
        canReorder,
        night::reorder,
        question = { move, answer -> MoveDialog(move, plan, words, answer) },
        gap = Space.two,
        notes = before,
    ) { id, isDragged, card, handle ->
        byId[id]?.let { ObservationCard(it, plan, words, formatTime, isOld, isDragged, card, handle.takeIf { canReorder }) }
    }
}

/** Whether the desktop still allows what the question is about. */
private fun NightPlan.allows(question: NightQuestion): Boolean = when (question) {
    NightQuestion.START -> can.start && asked == null
    NightQuestion.NEXT -> can.skip && asked == null
    // A stop never waits for another button.
    NightQuestion.STOP -> can.stop && asked != NightRequest.STOP
}

/** What the desktop has to say about the session. */
@Composable
private fun NightMessage(message: String, isFailed: Boolean, isOld: Boolean) {
    Text(
        if (isFailed) stringResource(R.string.night_failed, message) else message,
        color = if (isFailed && !isOld) look.bad else look.textDim,
        style = MaterialTheme.typography.bodyMedium,
    )
}

/** The panel while nothing is planned, so that it is clear where a plan will show. */
@Composable
fun EmptyNightPanel() {
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.one)) { Heading(stringResource(R.string.night_empty), look.textDim) }
    }
}

/**
 * The small label, how long the night still takes, and a few words at the right.
 *
 * @param timeLeft Such as "2 h 26 min", or null for none.
 */
@Composable
private fun Heading(state: String, color: Color, timeLeft: String? = null) {
    Row(horizontalArrangement = Arrangement.spacedBy(Space.three), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.label_tonight), color = look.textDim, style = MaterialTheme.typography.labelMedium)
        val style = MaterialTheme.typography.bodyMedium
        if (timeLeft != null) {
            val spoken = stringResource(R.string.time_left, timeLeft)
            Row(
                Modifier.clearAndSetSemantics { contentDescription = spoken },
                horizontalArrangement = Arrangement.spacedBy(Space.one),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(painterResource(R.drawable.ic_clock), contentDescription = null, Modifier.size(Space.four), tint = look.textDim)
                Text(timeLeft, color = look.text, style = style)
            }
        }
        Text(state, Modifier.weight(1f), color = color, textAlign = TextAlign.End, style = style)
    }
}

/**
 * One observation on a card of its own, with the rows of the plan while it is being taken.
 *
 * @param handle What makes the handle at the right work, or null for a card that stays where it is.
 */
@Composable
private fun ObservationCard(
    observation: PlannedObservation,
    plan: NightPlan,
    words: Words,
    formatTime: (Long) -> String,
    isOld: Boolean,
    isDragged: Boolean,
    modifier: Modifier,
    handle: Modifier?,
) {
    val isTaken = plan.run.isActive && observation.id == plan.currentId
    // While the telescope waits or is set up for it, that is marked instead.
    val isBefore = observation.isInGap || observation.setup?.state == EventState.RUNNING
    val live = liveColor(plan, observation.id).takeUnless { isOld || isBefore }
    NightCard(live, modifier, handle, isDragged) {
        ObservationRow(observation, plan, words, formatTime, isOld)
        if (isTaken) for (row in rowsToShow(observation)) ExposureLine(row, words)
    }
}

/** The color of what the session is at: cyan while it runs, yellow while it is paused, or null for anything else. */
@Composable
private fun liveColor(plan: NightPlan, id: String): Color? = when {
    id != plan.currentId -> null
    plan.run.isActive -> look.target
    plan.run == RunState.PAUSED -> look.caution
    else -> null
}

/**
 * The shared look of the cards.
 *
 * @param live The color of its edge and a tint of the whole card while the session is at it, or null.
 */
@Composable
private fun NightCard(
    live: Color?,
    modifier: Modifier = Modifier,
    handle: Modifier? = null,
    isDragged: Boolean = false,
    content: @Composable () -> Unit,
) {
    val fill = live?.copy(alpha = LIVE_FILL)?.compositeOver(look.field) ?: look.field
    val edge = if (isDragged) look.accent else live ?: look.panelEdge
    // In a row all cards have one size.
    val size = if (LocalIsInRow.current) Modifier.width(Size.nightCard).fillMaxHeight() else Modifier.fillMaxWidth()
    Surface(modifier.then(size), look.controlShape, fill, border = BorderStroke(Size.border, edge)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            val place = if (LocalIsInRow.current) Modifier.align(Alignment.Top) else Modifier
            Column(place.weight(1f).padding(horizontal = Space.three, vertical = Space.two)) { content() }
            if (handle != null) {
                Box(handle.size(Size.touchTarget), Alignment.Center) {
                    Icon(painterResource(R.drawable.ic_drag), contentDescription = null, tint = look.textDim)
                }
            }
        }
    }
}

/** The dark frames for all targets. They always come last, so this card has no handle. */
@Composable
private fun DarksCard(darks: PlannedObservation, plan: NightPlan, words: Words, isOld: Boolean) {
    val live = liveColor(plan, darks.id).takeUnless { isOld }
    NightCard(live) {
        TwoLines(
            name = darks.targetName,
            color = when {
                isOld || darks.isDone -> look.textDim
                else -> live ?: look.text
            },
            isBold = plan.isAtDarks,
            isDone = darks.isDone,
            right = when {
                darks.isDone -> stringResource(R.string.target_done)
                plan.isAtDarks && plan.run == RunState.PAUSED -> stringResource(R.string.night_paused)
                else -> darks.secondsLeft?.let { targetTime(it, darks.taken, plan.isAtDarks, words) }
            },
            below = darkRows(darks, words),
            belowRight = if (plan.isAtDarks || darks.taken > 0) {
                stringResource(R.string.pictures_taken, darks.taken, darks.planned)
            } else {
                stringResource(R.string.after_targets)
            },
        )
    }
}

/**
 * One observation: its target with its time or a chip, and below them its pictures and when it runs.
 * Until the desktop tells when, the whole exposure stands there.
 */
@Composable
private fun ObservationRow(
    observation: PlannedObservation,
    plan: NightPlan,
    words: Words,
    formatTime: (Long) -> String,
    isOld: Boolean,
) {
    val isCurrent = observation.id == plan.currentId
    val color = when {
        isOld || !observation.isAwaited -> look.textDim
        else -> liveColor(plan, observation.id) ?: look.text
    }
    // The target of a session that was not planned here may have no numbers yet.
    val hasNumbers = observation.planned > 0
    val left = observation.secondsLeft?.takeIf { observation.isAwaited }
    val isPaused = isCurrent && plan.run == RunState.PAUSED
    val chip = cardChip(observation, isTaken = isPaused || isCurrent && plan.run.isActive, formatTime)
    val isDone = hasNumbers && observation.isDone
    TwoLines(
        name = observation.targetName,
        color = color,
        isBold = isCurrent,
        right = when {
            chip != null -> null
            isPaused && observation.isAwaited -> stringResource(R.string.night_paused)
            left != null -> targetTime(left, observation.taken, isCurrent, words)
            isDone -> stringResource(R.string.target_done)
            else -> null
        },
        below = when {
            // Its chip may say so already.
            !hasNumbers -> if (isCurrent || chip != null) null else stringResource(R.string.no_exposures)
            observation.isDone -> pluralStringResource(R.plurals.pictures_done, observation.taken, observation.taken)
            // The time of the flip needs the room of the word "pictures".
            observation.isAwaited && observation.flipMillis != null && !LocalIsInRow.current ->
                stringResource(R.string.pictures_taken, observation.taken, observation.planned)
            else -> stringResource(R.string.pictures_planned, observation.taken, observation.planned)
        },
        belowRight = runTime(observation, words, formatTime) ?: observation.exposureSeconds?.takeIf { it > 0 }
            ?.let { stringResource(R.string.exposure_total, spanOfTime(it, words)) },
        chip = chip,
        isDone = isDone && chip == null,
    )
}

/** A name with a value or a chip at the right, with a check mark for one that is done, and a smaller line below. */
@Composable
private fun TwoLines(
    name: String,
    color: Color,
    isBold: Boolean,
    right: String?,
    below: String?,
    belowRight: String?,
    chip: CardChip? = null,
    isDone: Boolean = false,
) {
    Column(Modifier.fillMaxWidth().semantics(mergeDescendants = true) {}) {
        Row(horizontalArrangement = Arrangement.spacedBy(Space.three)) {
            Text(
                name,
                Modifier.weight(1f).alignByBaseline(),
                color = color,
                fontWeight = if (isBold) FontWeight.Bold else FontWeight.Normal,
            )
            if (isDone) {
                Icon(
                    painterResource(R.drawable.ic_check),
                    contentDescription = null,
                    Modifier.size(Space.four).align(Alignment.CenterVertically),
                    tint = color,
                )
            }
            if (right != null) Text(right, Modifier.alignByBaseline(), color = color)
            if (chip != null) Chip(chip)
        }
        val style = MaterialTheme.typography.bodyMedium
        if (below == null && belowRight == null) return@Column
        if (LocalIsInRow.current) {
            for (line in listOfNotNull(below, belowRight)) Text(line, color = look.textDim, style = style)
            return@Column
        }
        Row(horizontalArrangement = Arrangement.spacedBy(Space.three)) {
            Text(below.orEmpty(), Modifier.weight(1f), color = look.textDim, style = style)
            if (belowRight != null) Text(belowRight, color = look.textDim, style = style)
        }
    }
}

/** One kind of exposure of the running target, set in below it. */
@Composable
private fun ExposureLine(row: ExposureRow, words: Words) {
    Row(
        Modifier.fillMaxWidth().padding(start = Space.four).semantics(mergeDescendants = true) {},
        horizontalArrangement = Arrangement.spacedBy(Space.three),
    ) {
        val style = MaterialTheme.typography.bodyMedium
        Text(exposureName(row, words), Modifier.weight(1f).alignByBaseline(), color = look.textDim, style = style)
        Text(
            stringResource(R.string.pictures_taken, row.taken, row.planned),
            Modifier.alignByBaseline(),
            color = look.textDim,
            style = style,
        )
        Text(timeLeft(row.secondsLeft, words), Modifier.alignByBaseline(), color = look.textDim, style = style)
    }
}

/**
 * The buttons. Those the desktop does not allow now are gray, or left out when they belong to a night
 * that is not running.
 */
@Composable
private fun NightButtons(
    plan: NightPlan,
    night: DesktopNight,
    isOld: Boolean,
    isBesideTitle: Boolean,
    ask: (NightQuestion) -> Unit,
) {
    val can = plan.can
    val isFree = !isOld && plan.asked == null
    val canStop = !isOld && plan.allows(NightQuestion.STOP)
    val isRunning = plan.run.isActive
    // A pause that has not begun can be taken back. Nothing moves then, so only the desktop may want to ask.
    val checks = plan.session?.startChecks ?: StartChecks()
    val canTakeBack = can.start && plan.run == RunState.PAUSING
    val hasStart = !canTakeBack && (can.start || !isRunning && plan.run != RunState.FINISHED)
    if (!hasStart && !isRunning && !can.stop) return
    val buttons = @Composable {
        if (hasStart) {
            PrimaryButton(
                stringResource(startLabel(plan)),
                { ask(NightQuestion.START) },
                // As high as the buttons beside it.
                Modifier.heightIn(min = Size.touchTarget),
                isEnabled = can.start && isFree,
            )
        }
        if (isRunning) {
            if (canTakeBack) {
                StateButton(stringResource(R.string.resume_night), { if (checks.isAny) ask(NightQuestion.START) else night.start() }, isEnabled = isFree)
            } else {
                StateButton(stringResource(R.string.pause_night), night::pause, isEnabled = can.pause && isFree)
            }
            StateButton(stringResource(R.string.next_target), { ask(NightQuestion.NEXT) }, isEnabled = can.skip && isFree)
        }
        if (isRunning || can.stop) {
            StateButton(stringResource(R.string.action_stop), { ask(NightQuestion.STOP) }, isEnabled = canStop, isDanger = true)
        }
    }
    if (isBesideTitle) {
        Row(horizontalArrangement = Arrangement.spacedBy(Space.two), verticalAlignment = Alignment.CenterVertically) { buttons() }
    } else {
        EvenRows(Modifier.fillMaxWidth(), gap = Space.two) { buttons() }
    }
}

/** "Resume" after a pause, and "Start" otherwise. */
private fun startLabel(plan: NightPlan): Int = if (plan.run == RunState.PAUSED) R.string.resume_night else R.string.start_night

/** The open question. */
@Composable
private fun NightDialog(question: NightQuestion, plan: NightPlan, night: DesktopNight, words: Words, onClose: () -> Unit) {
    val target = plan.current?.targetName ?: plan.session?.target.orEmpty()
    // What this box asks is also what it confirms.
    val checks = plan.session?.startChecks ?: StartChecks()
    when (question) {
        NightQuestion.START -> ConfirmDialog(
            title = when {
                checks.needsSolarFilter -> stringResource(R.string.solar_filter_question)
                checks.isInDaylight -> stringResource(R.string.daylight_question)
                plan.isAtDarks -> stringResource(R.string.darks_question)
                target.isEmpty() -> stringResource(R.string.start_night_question)
                else -> stringResource(R.string.start_question, target)
            },
            message = startMessage(plan, words),
            confirmLabel = stringResource(
                when {
                    checks.needsSolarFilter -> R.string.filters_are_on
                    checks.isInDaylight -> R.string.begin_now
                    else -> startLabel(plan)
                },
            ),
            onConfirm = {
                onClose()
                night.start(confirmed = checks)
            },
            onDismiss = onClose,
        )
        NightQuestion.NEXT -> ConfirmDialog(
            title = stringResource(R.string.next_question, target),
            message = nextQuestion(plan, words),
            confirmLabel = stringResource(R.string.next_target),
            onConfirm = {
                onClose()
                // The target that the question named.
                night.nextTarget(plan.session?.targetId)
            },
            onDismiss = onClose,
        )
        NightQuestion.STOP -> StopDialog(night, canPark = plan.can.park, canTakeDarks = plan.can.takeDarks, onClose)
    }
}

/** Asks whether a card should stay where it was dropped. */
@Composable
private fun MoveDialog(move: CardMove, plan: NightPlan, words: Words, answer: (Boolean) -> Unit) {
    ConfirmDialog(
        title = stringResource(R.string.move_question, plan.observations.firstOrNull { it.id == move.id }?.targetName.orEmpty()),
        message = moveMessage(move.id, move.order, plan, words),
        confirmLabel = stringResource(R.string.move_target),
        onConfirm = { answer(true) },
        onDismiss = { answer(false) },
    )
}

/** The ways to stop, one below the other, as none is the obvious one. */
@Composable
private fun StopDialog(night: DesktopNight, canPark: Boolean, canTakeDarks: Boolean, onClose: () -> Unit) {
    AppDialog(
        title = stringResource(R.string.stop_question),
        onDismiss = onClose,
        confirmButton = { SecondaryButton(stringResource(R.string.cancel), onClose) },
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.three)) {
            StopChoice(R.string.action_stop) {
                onClose()
                night.stop(park = false)
            }
            if (canPark) {
                StopChoice(R.string.stop_and_park) {
                    onClose()
                    night.stop(park = true)
                }
            }
            if (canTakeDarks) {
                StopChoice(R.string.stop_and_take_darks) {
                    onClose()
                    night.takeDarks()
                }
            }
        }
    }
}

/** One way to stop, as wide as the dialog. */
@Composable
private fun StopChoice(label: Int, onClick: () -> Unit) {
    StateButton(stringResource(label), onClick, Modifier.fillMaxWidth(), isDanger = true)
}

/** A few words on a colored ground. A warning has a sign, so that it is not told by its color alone. */
@Composable
private fun Chip(chip: CardChip) {
    val color = chip.tone?.let { toneColor(it) } ?: look.textDim
    Row(
        Modifier
            .border(Size.border, color.copy(alpha = CHIP_EDGE), look.controlShape)
            .background(color.copy(alpha = CHIP_FILL), look.controlShape)
            .padding(horizontal = Space.two, vertical = Space.one / 2),
        horizontalArrangement = Arrangement.spacedBy(Space.one),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (chip.tone != null) {
            Icon(painterResource(R.drawable.ic_alert), contentDescription = null, Modifier.size(Space.four), tint = color)
        }
        Text(chip.label, color = color, style = MaterialTheme.typography.bodyMedium)
    }
}

/**
 * A time in which no target is taken: low, dashed and empty, as it is no target.
 *
 * @param icon A clock for a gap between two targets, or a moon for the darkness left after the last one.
 * @param spokenLabel What a screen reader says, with the length in it.
 */
@Composable
private fun GapCard(
    gap: NightGap,
    isOld: Boolean,
    icon: Int = R.drawable.ic_clock,
    spokenLabel: Int = R.string.spoken_gap,
) {
    val spoken = listOfNotNull(stringResource(spokenLabel, gap.length), gap.span).joinToString(", ")
    val live = look.target.takeIf { gap.isRunning && !isOld }
    val color = live ?: look.textDim
    BetweenCards(
        Modifier
            .clearAndSetSemantics { contentDescription = spoken }
            .background(live?.copy(alpha = LIVE_FILL) ?: Color.Transparent, look.controlShape)
            .dashedBorder(live ?: color.copy(alpha = GAP_EDGE), look.controlShape),
        icon,
        iconColor = color,
        gap.length,
        color,
        detail = gap.span,
    )
}

/** What stands between two targets: an icon with a word and a time, beside each other, or below each other in a row of cards. */
@Composable
private fun BetweenCards(modifier: Modifier, icon: Int, iconColor: Color, label: String, color: Color, detail: String?) {
    val sign = @Composable {
        Icon(painterResource(icon), contentDescription = null, Modifier.size(Space.four), tint = iconColor)
    }
    val small = MaterialTheme.typography.bodySmall
    if (LocalIsInRow.current) {
        Column(
            modifier.fillMaxHeight().padding(horizontal = Space.three, vertical = Space.two),
            verticalArrangement = Arrangement.spacedBy(Space.one),
        ) {
            sign()
            Text(label, color = color, style = MaterialTheme.typography.bodyMedium)
            if (detail != null) Text(detail, color = look.textDim, style = small)
        }
        return
    }
    Row(
        modifier.fillMaxWidth().padding(horizontal = Space.three, vertical = Space.one),
        horizontalArrangement = Arrangement.spacedBy(Space.two),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        sign()
        Text(label, Modifier.weight(1f), color = color, style = MaterialTheme.typography.bodyMedium)
        if (detail != null) Text(detail, color = look.textDim, style = small)
    }
}

/** The setup before a target: as low as a gap, but with a full line, as the telescope is at work. */
@Composable
private fun SetupCardRow(setup: SetupCard, plan: NightPlan, isOld: Boolean) {
    val live = when {
        !setup.isRunning || isOld -> null
        plan.run == RunState.PAUSED -> look.caution
        else -> look.target
    }
    BetweenCards(
        Modifier
            .semantics(mergeDescendants = true) {}
            .background(live?.copy(alpha = LIVE_FILL) ?: Color.Transparent, look.controlShape)
            .border(Size.border, live ?: look.panelEdge, look.controlShape),
        R.drawable.ic_setup,
        iconColor = if (live == null) look.textDim else look.textStrong,
        if (live == look.caution) stringResource(R.string.night_paused) else setup.label,
        live ?: look.textDim,
        setup.detail,
    )
}

/** A dashed line along the edge of a shape. */
private fun Modifier.dashedBorder(color: Color, shape: Shape): Modifier = drawBehind {
    val width = Size.border.toPx()
    val dash = Space.one.toPx()
    // Set in by half of the line, so that all of it is inside.
    inset(width / 2) {
        drawOutline(
            shape.createOutline(size, layoutDirection, this),
            color,
            style = Stroke(width, pathEffect = PathEffect.dashPathEffect(floatArrayOf(dash, dash))),
        )
    }
}

/** One of the Sun's times: its icon, what a screen reader says, and when. */
private class SunTime(val icon: Int, val spoken: Int, val atMillis: Long?)

/** Two of the Sun's times, before the first card or after the last. One that is not known is left out. */
@Composable
private fun SunTimes(first: SunTime, second: SunTime, formatTime: (Long) -> String) {
    val known = listOf(first, second).filter { it.atMillis != null }
    if (known.isEmpty()) return
    val times = @Composable {
        for (time in known) {
            val clock = formatTime(time.atMillis ?: continue)
            val spoken = stringResource(time.spoken, clock)
            Row(
                Modifier.clearAndSetSemantics { contentDescription = spoken },
                horizontalArrangement = Arrangement.spacedBy(Space.one),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(painterResource(time.icon), contentDescription = null, Modifier.size(Space.four), tint = look.textDim)
                Text(clock, color = look.textDim, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
    val modifier = Modifier.padding(horizontal = Space.one)
    if (LocalIsInRow.current) {
        Column(modifier, Arrangement.spacedBy(Space.two)) { times() }
    } else {
        Row(modifier, Arrangement.spacedBy(Space.four)) { times() }
    }
}
