// Purpose: The panel of readings, in columns, or one below the other with large text.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.TextStyle
import org.astrometrics.remote.service.Reading

/** Above this font setting two readings no longer fit side by side. */
private const val LARGEST_FONT_SCALE_FOR_TWO_COLUMNS = 1.15f

/** The first column's width next to the others' 1: a target's name is shorter than a position. */
private const val FIRST_COLUMN_WEIGHT = 0.8f

/** The most characters that fit half the width of a phone in the large type. */
private const val LONGEST_LARGE_VALUE = 9

/**
 * The panel.
 *
 * @param isOld True when the values are no longer current. They are then gray.
 * @param isFirstBeside True to put the first reading in a column of its own, left of the others.
 * @param belowFirst A reading that belongs to the first: below it with [isFirstBeside], or else after it. Or null.
 * @param valueStyle The type of the values.
 */
@Composable
fun ReadingsPanel(
    readings: List<Reading>,
    isOld: Boolean,
    isFirstBeside: Boolean = false,
    belowFirst: Reading? = null,
    valueStyle: TextStyle = readingStyle,
) {
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        val columns = if (LocalDensity.current.fontScale > LARGEST_FONT_SCALE_FOR_TWO_COLUMNS) 1 else 2
        val hasFirstColumn = isFirstBeside && columns > 1
        // Tighter with a first column, which is used where there is little height.
        val room = if (hasFirstColumn) Modifier.padding(horizontal = Space.one) else Modifier.padding(Space.one)
        val rowGap = if (hasFirstColumn) Space.one else Space.three
        Column(room, verticalArrangement = Arrangement.spacedBy(rowGap)) {
            val inOrder = readings.take(1) + listOfNotNull(belowFirst) + readings.drop(1)
            val rows = (if (hasFirstColumn) readings.drop(1) else inOrder).chunked(columns)
            rows.forEachIndexed { index, row ->
                Row(horizontalArrangement = Arrangement.spacedBy(if (hasFirstColumn) Space.two else Space.three)) {
                    if (hasFirstColumn) {
                        val narrow = Modifier.weight(FIRST_COLUMN_WEIGHT)
                        val beside = listOf(readings.first(), belowFirst).getOrNull(index)
                        if (beside != null) ReadingCell(beside, isOld, narrow, valueStyle) else Spacer(narrow)
                    }
                    for (reading in row) ReadingCell(reading, isOld, Modifier.weight(1f), valueStyle)
                    // Keeps a lone last reading in the left column.
                    repeat(columns - row.size) { Spacer(Modifier.weight(1f)) }
                }
            }
        }
    }
}

/** One reading: a small gray label over its value. A screen reader hears it as a sentence. */
@Composable
private fun ReadingCell(reading: Reading, isOld: Boolean, modifier: Modifier, valueStyle: TextStyle) {
    Column(
        modifier
            .fillMaxWidth()
            .clearAndSetSemantics { contentDescription = reading.spoken },
    ) {
        Text(reading.label, color = look.textDim, style = MaterialTheme.typography.labelMedium)
        val color = when {
            isOld -> look.textDim
            reading.tone != null -> toneColor(reading.tone)
            else -> look.textStrong
        }
        // A long word is written smaller on a line as high, so that it fits and nothing below it moves.
        val style = if (reading.value.length > LONGEST_LARGE_VALUE && valueStyle.fontSize > readingStyle.fontSize) {
            readingStyle.copy(lineHeight = valueStyle.lineHeight)
        } else {
            valueStyle
        }
        Text(reading.value, color = color, style = style)
    }
}
