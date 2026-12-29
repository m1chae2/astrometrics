// Purpose: The frame around both screens: the open screen, the tab bar, and the watch for a second finger.
package org.astrometrics.remote.ui

import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalWindowInfo

/**
 * The screen, and the tabs when there is more than one: below it, or beside it when sideways.
 *
 * @param releaseAll Ends any held arrow.
 * @param blockPresses Ends any hold and refuses new ones.
 * @param unblockPresses Allows presses again.
 */
@Composable
fun AppFrame(
    tabs: List<AppTab>,
    selected: AppTab,
    onChooseTab: (AppTab) -> Unit,
    releaseAll: () -> Unit,
    blockPresses: () -> Unit,
    unblockPresses: () -> Unit,
    screen: @Composable () -> Unit,
) {
    // The tab bar takes room from the screen above it, which moves the pad. So when
    // the bar comes or goes, any hold ends.
    val latestReleaseAll by rememberUpdatedState(releaseAll)
    DisposableEffect(tabs.size) {
        onDispose { latestReleaseAll() }
    }
    Surface(modifier = Modifier.fillMaxSize().blockSecondFinger(blockPresses, unblockPresses)) {
        val window = LocalWindowInfo.current.containerSize
        if (window.width > window.height) {
            // Sideways there is little height, and the arrows need it. So the tabs stand at the side.
            Row(Modifier.safeDrawingPadding()) {
                if (tabs.size > 1) TabRail(tabs, selected, onChooseTab)
                Box(Modifier.weight(1f).fillMaxHeight().padding(Space.framePadding)) { screen() }
            }
        } else {
            Column(Modifier.safeDrawingPadding()) {
                Box(Modifier.weight(1f).fillMaxWidth().padding(Space.framePadding)) { screen() }
                if (tabs.size > 1) TabBar(tabs, selected, onChooseTab)
            }
        }
    }
}

/**
 * Watches every finger before the buttons do. A second finger anywhere, also on a
 * tab, ends the hold, and no new hold starts until all fingers are up.
 */
@Composable
private fun Modifier.blockSecondFinger(blockPresses: () -> Unit, unblockPresses: () -> Unit): Modifier {
    val latestBlock by rememberUpdatedState(blockPresses)
    val latestUnblock by rememberUpdatedState(unblockPresses)
    return pointerInput(Unit) {
        awaitEachGesture {
            try {
                do {
                    val event = awaitPointerEvent(PointerEventPass.Initial)
                    if (event.changes.count { it.pressed } > 1) latestBlock()
                } while (event.changes.any { it.pressed })
            } finally {
                latestUnblock()
            }
        }
    }
}
