// Purpose: Ask for permissions when Connect is pressed, with one sentence saying why.
package org.astrometrics.remote.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch
import org.astrometrics.remote.R
import org.astrometrics.remote.telescopes.AppSettings

/**
 * What the screen needs to know about permissions.
 *
 * @property isLocalNetworkRefused True after the user said no to the local network.
 * @property mustAsk Whether [connect] would first ask the user something.
 * @property connect Asks for what is missing, then connects.
 */
class ConnectPermissions(val isLocalNetworkRefused: Boolean, val mustAsk: () -> Boolean, val connect: () -> Unit)

/** True when the app may reach devices on the local network. */
private fun hasLocalNetwork(context: Context): Boolean =
    context.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED

/** True when the app may show notifications. */
private fun hasNotifications(context: Context): Boolean =
    context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

/**
 * Sets up the permission questions. A refused notification permission does not
 * stop the connection; a refused local network does.
 */
@Composable
fun rememberConnectPermissions(settings: AppSettings, onAllowed: () -> Unit): ConnectPermissions {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val hasAskedNotifications by settings.hasAskedNotifications.collectAsStateWithLifecycle(initialValue = false)
    var isExplaining by rememberSaveable { mutableStateOf(false) }
    var isRefused by rememberSaveable { mutableStateOf(false) }

    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        scope.launch { settings.setAskedNotifications() }
        isRefused = !hasLocalNetwork(context)
        if (!isRefused) onAllowed()
    }

    // The user may come back from the settings page having allowed it.
    LifecycleResumeEffect(Unit) {
        if (hasLocalNetwork(context)) isRefused = false
        onPauseOrDispose { }
    }

    if (isExplaining) {
        ConfirmDialog(
            title = stringResource(R.string.permission_title),
            message = stringResource(R.string.permission_explanation),
            confirmLabel = stringResource(R.string.continue_button),
            onConfirm = {
                isExplaining = false
                val missing = buildList {
                    if (!hasLocalNetwork(context)) add(Manifest.permission.ACCESS_LOCAL_NETWORK)
                    if (!hasNotifications(context)) add(Manifest.permission.POST_NOTIFICATIONS)
                }
                launcher.launch(missing.toTypedArray())
            },
            onDismiss = { isExplaining = false },
        )
    }

    val mustAsk = { !hasLocalNetwork(context) || (!hasNotifications(context) && !hasAskedNotifications) }
    return ConnectPermissions(isRefused, mustAsk) {
        if (mustAsk()) isExplaining = true else onAllowed()
    }
}

/** Says that the local network is not allowed, with a button to the settings page. */
@Composable
fun LocalNetworkRefusedCard() {
    val context = LocalContext.current
    MessageCard(
        message = stringResource(R.string.local_network_refused),
        buttonLabel = stringResource(R.string.open_settings),
        onClick = {
            val address = Uri.fromParts("package", context.packageName, null)
            context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, address))
        },
    )
}
