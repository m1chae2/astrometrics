// Purpose: Check that a QR code made by ZXing is read back from camera-like pictures.
package org.astrometrics.remote.scan

import com.google.zxing.BarcodeFormat
import com.google.zxing.qrcode.QRCodeWriter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

private const val LINK = "astrometrics-phone://connect?v=1&name=Laptop&host=robin-laptop.local" +
    "&address=192.168.1.20&port=5001&key=K7QF-2MXP-9RTD" // An example key. betterleaks:allow
private const val SIZE = 300

/** Tests for [decodeQrCode]. */
class QrDecoderTest {
    private val code = QRCodeWriter().encode(LINK, BarcodeFormat.QR_CODE, SIZE, SIZE)

    /**
     * A grey picture of the code, with the given row length. Unused bytes at the
     * end of a row are filled with a pattern, as they may hold anything.
     */
    private fun picture(
        rowStride: Int = SIZE,
        isInverted: Boolean = false,
        isDark: (x: Int, y: Int) -> Boolean = { x, y -> code[x, y] },
    ): ByteArray = ByteArray(rowStride * SIZE) { index ->
        val x = index % rowStride
        val y = index / rowStride
        val isBlack = if (x < SIZE) isDark(x, y) != isInverted else x % 2 == 0
        if (isBlack) 0 else 255.toByte()
    }

    /** A plain picture is read. */
    @Test
    fun upright() {
        assertEquals(LINK, decodeQrCode(picture(), SIZE, SIZE, SIZE))
    }

    /** A picture turned a quarter turn is read. */
    @Test
    fun rotated() {
        val turned = picture { x, y -> code[y, SIZE - 1 - x] }
        assertEquals(LINK, decodeQrCode(turned, SIZE, SIZE, SIZE))
    }

    /** Unused bytes at the end of each row are skipped, also when the last row has none. */
    @Test
    fun widerRows() {
        val wide = picture(rowStride = SIZE + 20)
        assertEquals(LINK, decodeQrCode(wide, SIZE + 20, SIZE, SIZE))
        assertEquals(LINK, decodeQrCode(wide.copyOf(wide.size - 20), SIZE + 20, SIZE, SIZE))
    }

    /** A light code on a dark background is read. */
    @Test
    fun inverted() {
        assertEquals(LINK, decodeQrCode(picture(isInverted = true), SIZE, SIZE, SIZE))
    }

    /** A picture without a code gives nothing. */
    @Test
    fun noCode() {
        assertNull(decodeQrCode(picture { _, _ -> false }, SIZE, SIZE, SIZE))
    }
}
