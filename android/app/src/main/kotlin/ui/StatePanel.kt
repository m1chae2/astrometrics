// Purpose: The large panel: the state, the target with its filter and progress and, if needed, what went wrong.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import org.astrometrics.remote.R
import org.astrometrics.remote.service.DesktopState
import org.astrometrics.remote.service.PartTone
import org.astrometrics.remote.service.Reading

/**
 * The panel. A screen reader says politely when the state or the target changes.
 *
 * @param sinceFocus How far the temperature has moved since the last focus.
 * @param filterName The filter in use, or null.
 * @param progressPercent How much of the target's pictures are taken, or null when none are being taken.
 * @param actions The buttons of the session, below everything else.
 */
@Composable
fun StatePanel(
    state: DesktopState,
    sinceFocus: Reading,
    filterName: String?,
    progressPercent: Int?,
    actions: @Composable () -> Unit = {},
) {
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Column(
            Modifier.padding(horizontal = Space.one, vertical = Space.two),
            verticalArrangement = Arrangement.spacedBy(Space.one),
        ) {
            val isOld = state.isOld || state.isDoubtful
            val target = state.target ?: stringResource(R.string.unknown_value)
            val filter = filterName?.let { stringResource(R.string.spoken_filter, it) }
            val spoken = listOfNotNull(listOfNotNull(state.word, state.target).joinToString(" "), filter).joinToString(". ")
            Box {
                Column(
                    Modifier.semantics(mergeDescendants = true) {
                        contentDescription = spoken
                        liveRegion = LiveRegionMode.Polite
                    },
                ) {
                    val color = if (state.isDoubtful) look.caution else toneColor(state.tone)
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(Space.two),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        StatusDot(color)
                        val word = MaterialTheme.typography.titleMedium.copy(
                            fontFamily = look.readingFont,
                            fontWeight = FontWeight.Normal,
                        )
                        Text(state.word, color = color, style = word)
                    }
                    Row {
                        Text(
                            target,
                            Modifier.weight(1f).alignByBaseline(),
                            // Cyan, as in the desktop's status bar.
                            color = if (state.target == null || isOld) look.textDim else toneColor(PartTone.TARGET),
                            style = targetStyle,
                        )
                        if (filterName != null) {
                            SmallReading(
                                stringResource(R.string.label_filter),
                                filterName,
                                color = if (isOld) look.textDim else look.textStrong,
                                Modifier.alignByBaseline(),
                            )
                        }
                    }
                }
                // Beside the words that a screen reader announces, as this changes all the time.
                SmallReading(
                    sinceFocus.label,
                    sinceFocus.value,
                    color = if (isOld) look.textDim else sinceFocus.tone?.let { toneColor(it) } ?: look.textStrong,
                    Modifier.align(Alignment.TopEnd).clearAndSetSemantics { contentDescription = sinceFocus.spoken },
                )
            }
            TargetProgress(progressPercent)
            state.sentence?.let { Text(it, color = look.textDim) }
        }
        actions()
    }
}

/** A value with its small label before it. */
@Composable
private fun SmallReading(label: String, value: String, color: Color, modifier: Modifier) {
    Row(modifier, horizontalArrangement = Arrangement.spacedBy(Space.two)) {
        Text(
            label,
            Modifier.alignByBaseline(),
            color = look.textDim,
            style = MaterialTheme.typography.labelMedium,
        )
        Text(value, Modifier.alignByBaseline(), color = color, style = readingStyle)
    }
}

/**
 * The progress of the target's pictures: a bar and the percentage. It is always there, so that nothing
 * below it moves. While no pictures are taken the bar is empty, and a screen reader passes over it.
 */
@Composable
private fun TargetProgress(percent: Int?) {
    Row(
        if (percent == null) Modifier.clearAndSetSemantics {} else Modifier,
        horizontalArrangement = Arrangement.spacedBy(Space.three),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.weight(1f)) { ProgressBar(percent ?: 0, look.accent) }
        Text(
            percent?.let { stringResource(R.string.percent, it) } ?: stringResource(R.string.unknown_value),
            color = if (percent == null) look.textDim else look.textStrong,
            style = readingStyle,
        )
    }
}
