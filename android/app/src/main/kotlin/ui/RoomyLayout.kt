/*
 * Purpose: The arrangement of every screen in a large window, as on the desktop: a main area that takes
 * the room, and a narrow column at the right. The panels themselves do not know where they stand.
 */
package org.astrometrics.remote.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.BoxWithConstraintsScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp

/** The narrowest window that Android calls expanded. */
private val roomyWidth = 840.dp

/** Lower than this, as on a sideways phone, a row of cards would leave nothing for the rest. */
private val roomyHeight = 600.dp

/** The desktop's rule for its right column: a part of the width, within limits. The large readings need the least. */
private const val SIDE_PART = 0.22f
private val sideWidths = 320.dp..420.dp

/** How far one notch of the wheel goes. */
private val wheelStep = 64.dp

/** True when there is room for the desktop's arrangement. */
val BoxWithConstraintsScope.isRoomy: Boolean get() = maxWidth >= roomyWidth && maxHeight >= roomyHeight

/**
 * The two areas, both as high as there is room.
 *
 * @param side Panels below each other, which scroll when they do not fit.
 */
@Composable
fun MainAndSide(modifier: Modifier, main: @Composable () -> Unit, side: @Composable () -> Unit) {
    BoxWithConstraints(modifier) {
        val sideWidth = (maxWidth * SIDE_PART).coerceIn(sideWidths)
        Row(horizontalArrangement = Arrangement.spacedBy(Space.two)) {
            Box(Modifier.weight(1f).fillMaxHeight()) { main() }
            Column(
                Modifier.width(sideWidth).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(Space.two),
            ) { side() }
        }
    }
}

/** Scrolls sideways, also with the wheel of a mouse, which only knows up and down. */
@Composable
fun Modifier.scrollsSideways(): Modifier {
    val state = rememberScrollState()
    val step = with(LocalDensity.current) { wheelStep.toPx() }
    return pointerInput(state) {
        awaitPointerEventScope {
            while (true) {
                val event = awaitPointerEvent()
                if (event.type != PointerEventType.Scroll) continue
                val change = event.changes.first()
                // One that is sideways already, such as from a touchpad, is left to the usual scrolling.
                if (change.scrollDelta.y == 0f) continue
                state.dispatchRawDelta(change.scrollDelta.y * step)
                change.consume()
            }
        }
    }.horizontalScroll(state)
}
