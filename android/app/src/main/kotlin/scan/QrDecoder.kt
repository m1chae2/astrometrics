/*
 * Purpose: Find and read a QR code in one camera picture, using the ZXing library.
 *
 * Everything happens on the phone. No Android classes are used, so it can be
 * tested on a computer.
 */
package org.astrometrics.remote.scan

import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.LuminanceSource
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader

private val hints = mapOf(DecodeHintType.TRY_HARDER to true)

/**
 * Reads the QR code in a grey picture.
 *
 * @param brightness One byte per dot, row after row.
 * @param rowStride The distance in bytes from the start of one row to the next.
 *   Cameras may leave unused bytes at the end of each row.
 * @return The text of the code, or null when no code can be read.
 */
fun decodeQrCode(brightness: ByteArray, rowStride: Int, width: Int, height: Int): String? {
    val picture = PlanarYUVLuminanceSource(brightness, rowStride, height, 0, 0, width, height, false)
    // A code drawn light on dark, as a dark screen theme may do, is tried the other way round.
    return read(picture) ?: read(picture.invert())
}

/** Reads one picture as it is. */
private fun read(picture: LuminanceSource): String? = try {
    QRCodeReader().decode(BinaryBitmap(HybridBinarizer(picture)), hints).text
} catch (exception: ReaderException) {
    // No code in this picture, or one too blurred to read. The next picture may be better.
    null
}
