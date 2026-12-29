// Purpose: The Processing screen: choose a target, analyze or stack it, and look at the picture that came of it.
package org.astrometrics.remote.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.util.Date
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.ANALYSIS_JOB_TYPE
import org.astrometrics.remote.desktop.DesktopJob
import org.astrometrics.remote.desktop.DesktopProcessing
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.ProcessingState
import org.astrometrics.remote.desktop.ProcessingWork
import org.astrometrics.remote.desktop.STACKING_JOB_TYPE

/** The screen. It starts with the target the telescope points at. */
@Composable
fun ProcessingScreen(topLine: @Composable () -> Unit, status: MonitorStatus, processing: DesktopProcessing) {
    val targets by processing.targets.collectAsStateWithLifecycle()
    val state by processing.state.collectAsStateWithLifecycle()
    val isOld = status.link != MonitorLink.CONNECTED
    var isChoosing by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(processing, isOld) { if (!isOld) processing.refreshTargets() }
    LaunchedEffect(targets) {
        val pointedAt = status.message?.telescope?.targetName
        if (state == null && targets.orEmpty().any { it.id == pointedAt }) processing.choose(pointedAt!!)
    }
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(Space.two)) {
        topLine()
        BoxWithConstraints(Modifier.weight(1f)) {
            val target = @Composable {
                TargetPanel(state, status.message?.jobs.orEmpty(), processing, isOld) { isChoosing = true }
            }
            if (isRoomy) {
                MainAndSide(
                    Modifier.fillMaxSize(),
                    main = { state?.let { StackPanel(it, isFilling = true) } ?: Panel(null, Modifier.fillMaxSize()) {} },
                    side = target,
                )
            } else {
                Column(
                    Modifier.fillMaxSize().verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(Space.two),
                ) {
                    target()
                    state?.let { StackPanel(it, isFilling = false) }
                }
            }
        }
    }
    if (isChoosing) {
        TargetMenu(
            targets.orEmpty(),
            chosenId = state?.targetId,
            onChoose = {
                isChoosing = false
                processing.choose(it)
            },
            onClose = { isChoosing = false },
        )
    }
}

/** The target, and the work on it: two buttons, or the progress of what is running. */
@Composable
private fun TargetPanel(
    state: ProcessingState?,
    jobs: List<DesktopJob>,
    processing: DesktopProcessing,
    isOld: Boolean,
    onChange: () -> Unit,
) {
    val own = jobs.filter { state != null && it.targetName == state.targetId }
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Row(
            Modifier.padding(horizontal = Space.one),
            horizontalArrangement = Arrangement.spacedBy(Space.two),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                state?.targetId ?: stringResource(R.string.no_target),
                Modifier.weight(1f),
                color = if (state == null || isOld) look.textDim else look.target,
                style = targetStyle,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            SecondaryButton(stringResource(R.string.change_target), onChange, isEnabled = !isOld)
        }
        for ((work, type) in listOf(
            ProcessingWork.ANALYSIS to ANALYSIS_JOB_TYPE,
            ProcessingWork.STACKING to STACKING_JOB_TYPE,
        )) {
            own.firstOrNull { it.type == type }?.let { job ->
                RunningWork(job, isOld) { processing.cancel(work) }
            }
        }
        if (state != null) {
            Row(horizontalArrangement = Arrangement.spacedBy(Space.two)) {
                // One at a time: both read and write the target's stack.
                val isFree = !isOld && own.none { it.type == ANALYSIS_JOB_TYPE || it.type == STACKING_JOB_TYPE }
                val half = Modifier.weight(1f)
                PrimaryButton(stringResource(R.string.analyze), { processing.start(ProcessingWork.ANALYSIS) }, half, isFree)
                PrimaryButton(stringResource(R.string.stack), { processing.start(ProcessingWork.STACKING) }, half, isFree)
            }
        }
        state?.problem?.let { Text(it, Modifier.padding(horizontal = Space.one), color = look.caution) }
    }
}

/** One running job, with what it is doing and a way to end it. */
@Composable
private fun RunningWork(job: DesktopJob, isOld: Boolean, onCancel: () -> Unit) {
    Column(Modifier.padding(horizontal = Space.one), verticalArrangement = Arrangement.spacedBy(Space.one)) {
        JobRow(job, isOld)
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                job.message.orEmpty(),
                Modifier.weight(1f),
                color = look.textDim,
                style = MaterialTheme.typography.bodySmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            SecondaryButton(stringResource(R.string.cancel), onCancel, isEnabled = !isOld)
        }
    }
}

/** The newest stack. A tap opens it as large as the phone, where astrometry can be shown on it. */
@Composable
private fun StackPanel(state: ProcessingState, isFilling: Boolean) {
    var isOpen by rememberSaveable(state.targetId) { mutableStateOf(false) }
    var isMarked by rememberSaveable { mutableStateOf(false) }
    val stack = state.stack
    Panel(title = null, modifier = if (isFilling) Modifier.fillMaxSize() else Modifier.fillMaxWidth()) {
        Row(Modifier.padding(horizontal = Space.one)) {
            Text(
                stringResource(R.string.label_final_stack),
                Modifier.weight(1f).alignByBaseline(),
                color = look.textDim,
                style = MaterialTheme.typography.labelMedium,
            )
            stack?.madeAtMillis?.let {
                val format = android.text.format.DateFormat.getMediumDateFormat(LocalContext.current)
                Text(
                    format.format(Date(it)),
                    Modifier.alignByBaseline(),
                    color = look.textDim,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        if (stack == null) {
            Text(
                stringResource(if (state.isLoading) R.string.loading_stack else R.string.no_stack),
                Modifier.padding(Space.one),
                color = look.textDim,
            )
            return@Panel
        }
        val picture by rememberPicture(stack.picture)
        val shown = picture ?: return@Panel
        val description = stringResource(R.string.stack_description, state.targetId)
        Image(
            shown,
            contentDescription = description,
            modifier = Modifier
                .fillMaxWidth()
                .then(if (isFilling) Modifier.weight(1f) else Modifier.aspectRatio(shown.width.toFloat() / shown.height))
                .clip(look.controlShape)
                .clickable(onClickLabel = stringResource(R.string.open_image)) { isOpen = true },
            contentScale = ContentScale.Fit,
        )
        if (isOpen) {
            val marks = state.marks
            val hasMarks = marks != null && (marks.objects.isNotEmpty() || marks.stars.isNotEmpty())
            val measurer = rememberTextMeasurer()
            val colors = MarkColors(look.target, look.caution)
            FullPicture(
                shown,
                description,
                onClose = { isOpen = false },
                buttons = {
                    ToggleButton(
                        label = stringResource(if (marks == null || hasMarks) R.string.astrometry else R.string.no_astrometry),
                        isSelected = isMarked && hasMarks,
                        onClick = { isMarked = !isMarked },
                    )
                },
                marks = { place -> if (isMarked && marks != null) drawMarks(marks, place, measurer, colors) },
            )
        }
    }
}
