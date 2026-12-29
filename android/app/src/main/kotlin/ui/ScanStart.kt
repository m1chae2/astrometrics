// Purpose: What "Scan code" does: check for a camera and permission, and save what was scanned.
package org.astrometrics.remote.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.astrometrics.remote.R
import org.astrometrics.remote.telescopes.AppSettings
import org.astrometrics.remote.telescopes.PairingCode
import org.astrometrics.remote.telescopes.SavedTelescope

// Outlives the screen, so that turning the phone right after a scan does not lose the result.
private val savingScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

/** Saves a scanned desktop, then hands it to [onSaved]. */
fun saveScannedDesktop(settings: AppSettings, code: PairingCode.Desktop, onSaved: (SavedTelescope) -> Unit) {
    savingScope.launch { onSaved(settings.savePairing(code)) }
}

/**
 * Gives the action behind "Scan code". The camera permission is asked for here
 * and nowhere else.
 *
 * @param onReady Called when the camera may be used.
 */
@Composable
fun rememberScanStart(onReady: () -> Unit): () -> Unit {
    val context = LocalContext.current
    var isRefused by rememberSaveable { mutableStateOf(false) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { isGranted ->
        if (isGranted) onReady() else isRefused = true
    }

    if (isRefused) {
        ConfirmDialog(
            title = stringResource(R.string.permission_title),
            message = stringResource(R.string.camera_refused),
            confirmLabel = stringResource(R.string.open_settings),
            onConfirm = {
                isRefused = false
                val address = Uri.fromParts("package", context.packageName, null)
                context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, address))
            },
            onDismiss = { isRefused = false },
        )
    }

    return {
        val packages = context.packageManager
        when {
            !packages.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY) ->
                Toast.makeText(context, R.string.scan_failed, Toast.LENGTH_LONG).show()
            context.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED -> onReady()
            else -> launcher.launch(Manifest.permission.CAMERA)
        }
    }
}
