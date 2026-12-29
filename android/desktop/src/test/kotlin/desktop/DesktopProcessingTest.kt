// Purpose: Check how the library's targets are read from the desktop's answers.
package org.astrometrics.remote.desktop

import org.astrometrics.remote.desktop.wire.TargetCameraIndex
import org.astrometrics.remote.desktop.wire.TargetCameras
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [readTargets]. */
class DesktopProcessingTest {
    /** The kind and the stacks come from one answer, and the time from the other. */
    @Test
    fun targets() {
        val found = listOf(
            target("M 13").copy(objectType = "messier", stacks = listOf(stack("/s.fits"))),
            target("Vega").copy(stacks = listOf(stack(""))),
            target(""),
        )
        val index = TargetCameraIndex(emptyList(), mapOf("M 13" to TargetCameras(12.5, emptyMap())))
        assertEquals(
            listOf(LibraryTarget("M 13", true, "messier", 12_500), LibraryTarget("Vega", false, "star")),
            readTargets(found, index),
        )
        assertEquals(null, readTargets(found, null).first().imagedAtMillis)
    }
}
