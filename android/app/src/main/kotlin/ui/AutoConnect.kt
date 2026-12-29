// Purpose: Connect to the desktop used last by itself, as soon as it answers.
package org.astrometrics.remote.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import org.astrometrics.remote.desktop.isDesktopReachable
import org.astrometrics.remote.telescopes.AppSettings
import org.astrometrics.remote.telescopes.SavedTelescope

/** The pause between two tries. */
private const val RETRY_MILLIS = 3_000L

/** How long the list is held back, so that it does not flash up before a desktop that answers at once. */
private const val HOLD_MILLIS = 700L

/**
 * Looks for the desktop while the list is open and the app is in front, and connects once it answers.
 *
 * Until then there is no connection, so that no notification tells of a laptop that is only switched off.
 *
 * @param desktop The one to look for, or null for none.
 * @return True while the list should not be drawn yet.
 */
@Composable
fun autoConnect(settings: AppSettings, desktop: SavedTelescope?, connect: (SavedTelescope) -> Unit): Boolean {
    val latestConnect by rememberUpdatedState(connect)
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var isHeldBack by remember { mutableStateOf(desktop != null) }
    LaunchedEffect(Unit) {
        delay(HOLD_MILLIS)
        isHeldBack = false
    }
    LaunchedEffect(desktop, lifecycle) {
        if (desktop == null) return@LaunchedEffect
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            launch {
                while (!isDesktopReachable(desktop.host, desktop.port, desktop.address)) {
                    isHeldBack = false
                    delay(RETRY_MILLIS)
                }
                // Asked once more, as a Disconnect may have come meanwhile.
                val list = settings.telescopeList.first()
                if (list.desktopToOpen(settings.autoConnectId.first()) == desktop) latestConnect(desktop)
            }
        }
    }
    return isHeldBack && desktop != null
}
