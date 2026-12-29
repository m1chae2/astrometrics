/*
 * Purpose: The full-screen camera view that scans the desktop's QR code.
 *
 * The camera runs only while this view is open and the app is on screen. It is
 * let go when the view closes, the app goes to the background or the phone locks.
 */
package org.astrometrics.remote.ui

import android.util.Size
import android.view.HapticFeedbackConstants
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.camera.compose.CameraXViewfinder
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.core.SurfaceRequest
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.lifecycle.awaitInstance
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import java.util.concurrent.Executors
import kotlinx.coroutines.awaitCancellation
import org.astrometrics.remote.R
import org.astrometrics.remote.scan.CodeAnalyzer
import org.astrometrics.remote.telescopes.PairingCode
import org.astrometrics.remote.telescopes.parsePairingCode

// Enough detail to read a code held at arm's length, without slowing the search.
private val searchResolution = ResolutionSelector.Builder()
    .setResolutionStrategy(
        ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER),
    )
    .build()

/**
 * Scans until a usable code is seen.
 *
 * @param onFound Called once, with the first code that can be used.
 * @param onCancel Called by the Cancel button and the back gesture.
 */
@Composable
fun ScanScreen(onFound: (PairingCode.Desktop) -> Unit, onCancel: () -> Unit) {
    BackHandler(onBack = onCancel)
    Surface(Modifier.fillMaxSize()) {
        Column(
            modifier = Modifier.safeDrawingPadding().padding(Space.framePadding),
            verticalArrangement = Arrangement.spacedBy(Space.two),
        ) {
            Panel(stringResource(R.string.scan_code), Modifier.fillMaxWidth()) {
                Text(stringResource(R.string.scan_instruction), Modifier.fillMaxWidth(), textAlign = TextAlign.Center)
            }
            // The preview takes the room that is left, so Cancel always stays on screen.
            CameraPreview(onFound, onUnusable = onCancel, Modifier.weight(1f).fillMaxWidth())
            SecondaryButton(stringResource(R.string.cancel), onCancel, Modifier.fillMaxWidth())
        }
    }
}

/** What the camera sees, with each picture searched for a code. */
@Composable
private fun CameraPreview(onFound: (PairingCode.Desktop) -> Unit, onUnusable: () -> Unit, modifier: Modifier) {
    val context = LocalContext.current
    val view = LocalView.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val latestOnFound by rememberUpdatedState(onFound)
    val latestOnUnusable by rememberUpdatedState(onUnusable)
    // The camera asks for somewhere to draw its preview. The viewfinder below answers.
    var surfaceRequest by remember { mutableStateOf<SurfaceRequest?>(null) }

    // Runs while this view is on screen. Leaving it cancels the work, which lets the camera go.
    LaunchedEffect(lifecycleOwner) {
        val provider = ProcessCameraProvider.awaitInstance(context)
        val preview = Preview.Builder().build()
        preview.setSurfaceProvider { surfaceRequest = it }
        // Only the preview and the search: the camera is never set up to take photos.
        val analysis = ImageAnalysis.Builder()
            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
            .setResolutionSelector(searchResolution)
            .build()
        val analysisThread = Executors.newSingleThreadExecutor()
        val mainThread = ContextCompat.getMainExecutor(context)
        var isDone = false
        var lastRefused: String? = null
        analysis.setAnalyzer(
            analysisThread,
            CodeAnalyzer { text ->
                mainThread.execute {
                    // The same code is seen many times a second, so it is only reported once.
                    if (isDone || text == lastRefused) return@execute
                    val code = parsePairingCode(text)
                    if (code is PairingCode.Desktop) {
                        isDone = true
                        view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
                        latestOnFound(code)
                    } else {
                        lastRefused = text
                        val message = when (code) {
                            null -> R.string.scan_not_ours
                            PairingCode.OutOfDate -> R.string.scan_out_of_date
                            else -> R.string.scan_newer
                        }
                        Toast.makeText(context, message, Toast.LENGTH_LONG).show()
                    }
                }
            },
        )
        try {
            // Binding to the lifecycle also closes the camera in the background and on a locked phone.
            provider.bindToLifecycle(lifecycleOwner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
            awaitCancellation()
        } catch (exception: IllegalArgumentException) {
            // This phone has no camera on its back.
            Toast.makeText(context, R.string.scan_failed, Toast.LENGTH_LONG).show()
            latestOnUnusable()
        } finally {
            // A picture already being read must not report after the view has closed.
            isDone = true
            analysis.clearAnalyzer()
            provider.unbind(preview, analysis)
            analysisThread.shutdown()
        }
    }

    surfaceRequest?.let { CameraXViewfinder(it, modifier) } ?: Box(modifier)
}
