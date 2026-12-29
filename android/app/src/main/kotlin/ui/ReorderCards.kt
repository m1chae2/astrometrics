/*
 * Purpose: Cards below or beside each other that can be dragged into another order by a handle.
 *
 * The new order is only handed over once the user has agreed to it. While they are asked, and until the
 * caller shows it, the cards stay where they were dropped.
 */
package org.astrometrics.remote.ui

import android.view.HapticFeedbackConstants
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerInputChange
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.zIndex
import kotlinx.coroutines.delay
import org.astrometrics.remote.R

/** How long a dropped card waits for the caller to show the new order. */
private const val DROPPED_MILLIS = 500L

/**
 * Where a drag has brought a card.
 *
 * @property order All ids in the order to show.
 * @property offset How far the dragged card is from its place in that order, in pixels, towards the end positive.
 */
data class DragPlace(val order: List<String>, val offset: Float)

/**
 * Lets a dragged card change places with each neighbor that it has covered by half.
 *
 * @param lengths The size of each card along the drag, in pixels.
 * @param gap The space between two cards in pixels.
 * @param notes The size of what stands before a place, by that place. It does not move with the cards.
 */
fun placeOf(
    id: String,
    place: DragPlace,
    lengths: Map<String, Int>,
    gap: Float,
    notes: Map<Int, Int> = emptyMap(),
): DragPlace {
    val order = place.order.toMutableList()
    var offset = place.offset
    var index = order.indexOf(id)
    if (index < 0) return place
    // The way to the neighbor's place, over a note between the two.
    fun step(neighbor: Int) = (lengths[order[neighbor]] ?: 0) + gap + (notes[maxOf(neighbor, index)]?.let { it + gap } ?: 0f)
    while (index < order.lastIndex && offset > step(index + 1) / 2) {
        offset -= step(index + 1)
        order.add(index + 1, order.removeAt(index))
        index += 1
    }
    while (index > 0 && offset < -step(index - 1) / 2) {
        offset += step(index - 1)
        order.add(index - 1, order.removeAt(index))
        index -= 1
    }
    return DragPlace(order, offset)
}

/** A card that was dropped in another place, and the order that this makes. */
data class CardMove(val id: String, val order: List<String>)

/** The order with one card moved by some places, or null when it cannot move that way. */
fun movedBy(places: Int, id: String, order: List<String>): List<String>? {
    val from = order.indexOf(id)
    val to = from + places
    if (from < 0 || to !in order.indices) return null
    return order.toMutableList().apply { add(to, removeAt(from)) }
}

/**
 * The cards.
 *
 * @param isRow True for cards beside each other, all as high as the highest, false for cards below each other.
 * @param ids One for each card, in order.
 * @param canReorder Whether the handles work now.
 * @param onReorder Called with all ids once the user has agreed to the new order.
 * @param question Asks whether a card should really move. It is told the answer. Without one the cards go back.
 * @param notes What to write before a place, by that place, such as a gap in the night. It is hidden while a
 *   card is moved, but keeps its room, so that nothing jumps.
 * @param card Draws one card. The first modifier belongs on the whole card, the second on its handle.
 */
@Composable
fun ReorderCards(
    isRow: Boolean,
    ids: List<String>,
    canReorder: Boolean,
    onReorder: (List<String>) -> Unit,
    question: @Composable (move: CardMove, answer: (Boolean) -> Unit) -> Unit,
    gap: Dp,
    notes: Map<Int, @Composable () -> Unit> = emptyMap(),
    card: @Composable (id: String, isDragged: Boolean, cardModifier: Modifier, handleModifier: Modifier) -> Unit,
) {
    val view = LocalView.current
    val gapPixels = with(LocalDensity.current) { gap.toPx() }
    val latestIds by rememberUpdatedState(ids)
    val latestOnReorder by rememberUpdatedState(onReorder)
    val lengths = remember { HashMap<String, Int>() }
    val noteLengths = remember { HashMap<Int, Int>() }
    val latestNotes by rememberUpdatedState(notes)
    var draggedId by remember { mutableStateOf<String?>(null) }
    var dragOrder by remember { mutableStateOf<List<String>?>(null) }
    var offset by remember { mutableFloatStateOf(0f) }
    var asked by remember { mutableStateOf<CardMove?>(null) }
    fun ask(move: CardMove) {
        dragOrder = move.order
        asked = move
    }
    val upLabel = stringResource(R.string.move_earlier)
    val downLabel = stringResource(R.string.move_later)

    // A session that starts, or a new order on its way, ends a drag.
    LaunchedEffect(canReorder) {
        if (!canReorder) {
            draggedId = null
            dragOrder = null
            asked = null
        }
    }
    // The question was about the order before, which the desktop has changed meanwhile.
    LaunchedEffect(ids) {
        if (asked != null) {
            asked = null
            dragOrder = null
        }
    }
    LaunchedEffect(draggedId, asked) {
        if (draggedId == null && asked == null) {
            delay(DROPPED_MILLIS)
            dragOrder = null
        }
    }

    asked?.let { move ->
        question(move) { isAgreed ->
            asked = null
            if (isAgreed) latestOnReorder(move.order) else dragOrder = null
        }
    }

    fun lengthOf(size: IntSize) = if (isRow) size.width else size.height
    // Cards may come and go on the desktop during a drag.
    val shown = dragOrder?.let { order -> order.filter { it in ids } + ids.filter { it !in order } } ?: ids
    // Across the drag, every card takes all the room there is.
    val across = if (isRow) Modifier.fillMaxHeight() else Modifier.fillMaxWidth()
    val cards = @Composable {
        for ((place, id) in shown.withIndex()) {
            notes[place]?.let { note ->
                key(place) {
                    Box(
                        across
                            .graphicsLayer { alpha = if (dragOrder == null) 1f else 0f }
                            .onSizeChanged { noteLengths[place] = lengthOf(it) },
                    ) { note() }
                }
            }
            key(id) {
                val isDragged = id == draggedId
                val handle = if (!canReorder) {
                    Modifier
                } else {
                    Modifier.pointerInput(id, isRow) {
                        detectDragAlong(
                            isRow,
                            onDragStart = {
                                draggedId = id
                                dragOrder = latestIds
                                offset = 0f
                                view.performHapticFeedback(HapticFeedbackConstants.DRAG_START)
                            },
                            onDragEnd = {
                                val dropped = dragOrder
                                draggedId = null
                                offset = 0f
                                if (dropped != null && dropped != latestIds) ask(CardMove(id, dropped))
                            },
                            onDragCancel = {
                                draggedId = null
                                dragOrder = null
                                offset = 0f
                            },
                        ) { change, distance ->
                            change.consume()
                            val before = dragOrder ?: return@detectDragAlong
                            val noted = noteLengths.filterKeys { it in latestNotes }
                            val moved = placeOf(id, DragPlace(before, offset + distance), lengths, gapPixels, noted)
                            offset = moved.offset
                            if (moved.order != before) {
                                dragOrder = moved.order
                                view.performHapticFeedback(HapticFeedbackConstants.SEGMENT_TICK)
                            }
                        }
                    }
                }
                // For a screen reader, which cannot drag.
                val moves = if (!canReorder) {
                    emptyList()
                } else {
                    listOf(upLabel to -1, downLabel to 1).mapNotNull { (label, places) ->
                        movedBy(places, id, ids)?.let { order ->
                            CustomAccessibilityAction(label) {
                                ask(CardMove(id, order))
                                true
                            }
                        }
                    }
                }
                Box(
                    across
                        .zIndex(if (isDragged) 1f else 0f)
                        .graphicsLayer {
                            if (isDragged && isRow) translationX = offset
                            if (isDragged && !isRow) translationY = offset
                        }
                        .onSizeChanged { lengths[id] = lengthOf(it) },
                ) {
                    card(id, isDragged, Modifier.semantics(mergeDescendants = true) { customActions = moves }, handle)
                }
            }
        }
    }
    if (isRow) {
        Row(Modifier.fillMaxHeight(), Arrangement.spacedBy(gap)) { cards() }
    } else {
        Column(Modifier.fillMaxWidth(), Arrangement.spacedBy(gap)) { cards() }
    }
}

/** Waits for drags sideways in a row, and up or down in a column. The other direction still scrolls the screen. */
private suspend fun PointerInputScope.detectDragAlong(
    isRow: Boolean,
    onDragStart: () -> Unit,
    onDragEnd: () -> Unit,
    onDragCancel: () -> Unit,
    onDrag: (change: PointerInputChange, distance: Float) -> Unit,
) = if (isRow) {
    detectHorizontalDragGestures({ onDragStart() }, onDragEnd, onDragCancel, onDrag)
} else {
    detectVerticalDragGestures({ onDragStart() }, onDragEnd, onDragCancel, onDrag)
}
