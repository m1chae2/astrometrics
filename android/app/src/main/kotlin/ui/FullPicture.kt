// Purpose: A picture as large as the phone, which two fingers zoom and move, with room for marks on it.
package org.astrometrics.remote.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.astrometrics.remote.R

private const val LARGEST_ZOOM = 8f
private const val DOUBLE_TAP_ZOOM = 3f

/** Turns the bytes into a picture, away from the main thread. The last one stays until the next is ready. */
@Composable
fun rememberPicture(bytes: ByteArray): State<ImageBitmap?> = produceState<ImageBitmap?>(null, bytes) {
    value = withContext(Dispatchers.Default) {
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
    }
}

/**
 * The whole picture. A double tap zooms in or out.
 *
 * @param buttons Placed before Close.
 * @param marks Drawn over the picture, given where the whole picture lies on the screen. They keep their
 *   own size when the picture is zoomed.
 */
@Composable
fun FullPicture(
    picture: ImageBitmap,
    description: String,
    onClose: () -> Unit,
    buttons: @Composable RowScope.() -> Unit = {},
    marks: DrawScope.(Rect) -> Unit = {},
) {
    var zoom by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }

    /** How large one pixel of the picture is on the screen. */
    fun scale(width: Float, height: Float) = minOf(width / picture.width, height / picture.height) * zoom

    /** Keeps the picture from being dragged further than its own edges. */
    fun limited(wanted: Offset, size: IntSize): Offset {
        val scale = scale(size.width.toFloat(), size.height.toFloat())
        val x = ((picture.width * scale - size.width) / 2).coerceAtLeast(0f)
        val y = ((picture.height * scale - size.height) / 2).coerceAtLeast(0f)
        return Offset(wanted.x.coerceIn(-x, x), wanted.y.coerceIn(-y, y))
    }
    Dialog(onClose, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            Image(
                picture,
                contentDescription = description,
                modifier = Modifier
                    .fillMaxSize()
                    .pointerInput(picture) {
                        detectTransformGestures { center, pan, change, _ ->
                            val before = zoom
                            zoom = (zoom * change).coerceIn(1f, LARGEST_ZOOM)
                            // What is between the fingers stays between them.
                            val fromMiddle = center - Offset(size.width / 2f, size.height / 2f)
                            offset = limited((offset - fromMiddle) * (zoom / before) + fromMiddle + pan, size)
                        }
                    }
                    .pointerInput(picture) {
                        detectTapGestures(
                            onDoubleTap = { at ->
                                val fromMiddle = at - Offset(size.width / 2f, size.height / 2f)
                                zoom = if (zoom > 1f) 1f else DOUBLE_TAP_ZOOM
                                offset = limited(fromMiddle * (1 - zoom), size)
                            },
                        )
                    }
                    .graphicsLayer {
                        scaleX = zoom
                        scaleY = zoom
                        translationX = offset.x
                        translationY = offset.y
                    },
            )
            Canvas(Modifier.fillMaxSize()) {
                val scale = scale(size.width, size.height)
                val middle = center + offset
                val half = Offset(picture.width * scale / 2, picture.height * scale / 2)
                marks(Rect(middle - half, middle + half))
            }
            Row(
                Modifier.align(Alignment.BottomCenter).safeDrawingPadding().padding(Space.four),
                horizontalArrangement = Arrangement.spacedBy(Space.two),
            ) {
                buttons()
                SecondaryButton(stringResource(R.string.close), onClose)
            }
        }
    }
}
