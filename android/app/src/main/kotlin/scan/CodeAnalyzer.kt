// Purpose: Look for a QR code in each camera picture. No picture is kept, logged or sent.
package org.astrometrics.remote.scan

import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy

/**
 * Receives the camera's pictures one at a time, off the main thread.
 *
 * @param onText Called with the text of each code that is read.
 */
class CodeAnalyzer(private val onText: (String) -> Unit) : ImageAnalysis.Analyzer {
    /** Reads one picture and hands it back to the camera. */
    override fun analyze(image: ImageProxy) {
        image.use {
            // The first plane of a camera picture is its brightness, which is all a QR code needs.
            val plane = it.planes[0]
            val brightness = ByteArray(plane.buffer.remaining())
            plane.buffer.get(brightness)
            decodeQrCode(brightness, plane.rowStride, it.width, it.height)?.let(onText)
        }
    }
}
