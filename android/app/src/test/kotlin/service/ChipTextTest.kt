// Purpose: Check how the status bar chip is shortened.
package org.astrometrics.remote.service

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for [trackingChip]. */
class ChipTextTest {
    /** The chip names the target. */
    @Test
    fun shortTarget() {
        assertEquals("M 13", trackingChip("M 13", TestWords))
    }

    /** No target leaves only the word. */
    @Test
    fun noTarget() {
        assertEquals("Tracking", trackingChip(null, TestWords))
        assertEquals("Tracking", trackingChip("  ", TestWords))
    }

    /** A second name is left out. */
    @Test
    fun secondName() {
        assertEquals("M 52", trackingChip("M 52 - Bubble Nebula", TestWords))
    }

    /** The longest name that fits is kept whole. */
    @Test
    fun longTarget() {
        assertEquals("NGC 7331", trackingChip("NGC 7331", TestWords))
    }

    /** A name that is too long by itself is cut and marked. */
    @Test
    fun veryLongTarget() {
        val chip = trackingChip("Andromeda Galaxy", TestWords)
        assertEquals("Androme\u2026", chip)
        assertTrue(chip.length <= LONGEST_CHIP_CHARACTERS)
    }
}
