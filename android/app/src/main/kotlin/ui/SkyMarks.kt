// Purpose: Draw what astrometry found over a picture: ellipses around objects, circles around stars, and names.
package org.astrometrics.remote.ui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size as DrawSize
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.astrometrics.remote.desktop.SkyMarks

/** The two colors, so that a galaxy is told from a star at a glance. */
class MarkColors(val objects: Color, val stars: Color)

private val lineWidth = 1.5.dp
private val starRadius = 7.dp
private val smallestObjectRadius = 9.dp
private val labelGap = 4.dp

/** More names than this on the screen at once cannot be read. Zooming in brings out the rest. */
private const val MOST_LABELS = 24

/**
 * Draws the marks. The largest objects are named first, then the stars. A name that would cover
 * another one, or leave the screen, is left out, and so is the circle of a star without its name.
 *
 * @param place Where the whole picture lies on the screen.
 */
fun DrawScope.drawMarks(marks: SkyMarks, place: Rect, measurer: TextMeasurer, colors: MarkColors) {
    val screen = Rect(Offset.Zero, size)
    val taken = mutableListOf<Rect>()

    /** Writes a name to the right of a mark, if there is room, and tells whether it did. */
    fun label(name: String, at: Offset, reach: Float, color: Color): Boolean {
        if (taken.size >= MOST_LABELS) return false
        val text = measurer.measure(
            name,
            TextStyle(color = color, fontSize = 13.sp, shadow = Shadow(Color.Black, blurRadius = 6f)),
            maxLines = 1,
        )
        val corner = Offset(at.x + reach + labelGap.toPx(), at.y - text.size.height / 2f)
        val box = Rect(corner, DrawSize(text.size.width.toFloat(), text.size.height.toFloat()))
        if (taken.any { it.overlaps(box) } || box.right > screen.right || !screen.overlaps(box)) return false
        taken += box
        drawText(text, topLeft = corner)
        return true
    }

    val stroke = Stroke(lineWidth.toPx())
    for (found in marks.objects) {
        val at = Offset(place.left + found.x * place.width, place.top + found.y * place.height)
        val half = DrawSize(
            (found.longAxis * place.width / 2).coerceAtLeast(smallestObjectRadius.toPx()),
            (found.shortAxis * place.width / 2).coerceAtLeast(smallestObjectRadius.toPx()),
        )
        if (!screen.overlaps(Rect(at, maxOf(half.width, half.height)))) continue
        rotate(found.angleDegrees, at) {
            drawOval(
                colors.objects,
                Offset(at.x - half.width, at.y - half.height),
                DrawSize(half.width * 2, half.height * 2),
                style = stroke,
            )
        }
        label(found.name, at, minOf(half.width, half.height), colors.objects)
    }
    for (star in marks.stars) {
        val at = Offset(place.left + star.x * place.width, place.top + star.y * place.height)
        if (at !in screen) continue
        if (label(star.name, at, starRadius.toPx(), colors.stars)) {
            drawCircle(colors.stars, starRadius.toPx(), at, style = stroke)
        }
    }
}
