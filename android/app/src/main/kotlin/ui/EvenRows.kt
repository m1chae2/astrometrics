// Purpose: A row of buttons that fills the width, and goes onto more lines when the words need it.
package org.astrometrics.remote.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp

/**
 * Places its items left to right. The items on a line are equally wide. Where one needs more than that,
 * each is as wide as it asks to be, and the room left over is shared equally.
 */
@Composable
fun EvenRows(modifier: Modifier, gap: Dp, content: @Composable () -> Unit) {
    Layout(content, modifier) { items, constraints ->
        val gapWidth = gap.roundToPx()
        val width = constraints.maxWidth
        val wanted = items.map { it.maxIntrinsicWidth(constraints.maxHeight).coerceAtMost(width) }

        // Fill each line with as many items as fit.
        val lines = mutableListOf<MutableList<Int>>()
        var used = 0
        wanted.forEachIndexed { index, itemWidth ->
            if (lines.isEmpty() || used + gapWidth + itemWidth > width) {
                lines.add(mutableListOf(index))
                used = itemWidth
            } else {
                lines.last().add(index)
                used += gapWidth + itemWidth
            }
        }

        val placedLines = lines.map { line ->
            val room = width - gapWidth * (line.size - 1)
            val even = room / line.size
            val spare = room - line.sumOf { wanted[it] }
            val isEven = line.all { wanted[it] <= even }
            line.map { items[it].measure(Constraints.fixedWidth(if (isEven) even else wanted[it] + spare / line.size)) }
        }
        val heights = placedLines.map { line -> line.maxOf { it.height } }
        layout(width, heights.sum() + gapWidth * (lines.size - 1).coerceAtLeast(0)) {
            var y = 0
            placedLines.forEachIndexed { index, line ->
                var x = 0
                for (item in line) {
                    item.placeRelative(x, y)
                    x += item.width + gapWidth
                }
                y += heights[index] + gapWidth
            }
        }
    }
}
