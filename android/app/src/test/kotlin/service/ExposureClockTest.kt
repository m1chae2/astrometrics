// Purpose: Test when a countdown is kept, restarted and dropped.
package org.astrometrics.remote.service

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Tests for [ExposureClock]. */
class ExposureClockTest {
    private val clock = ExposureClock()

    /** Rounded reports do not move the end. A new frame does, and the end of exposing drops it. */
    @Test
    fun countdown() {
        assertEquals(67_000L, clock.endsAt("Exposing (57s)", 10_000))
        assertEquals(67_000L, clock.endsAt("Exposing (57s)", 10_900))
        assertNull(clock.endsAt("Exposing (1s)", 66_500))
        assertEquals(131_000L, clock.endsAt("Exposing (60s)", 71_000))
        assertNull(clock.endsAt("Downloading", 132_000))
        assertNull(clock.endsAt("Idle", 133_000))
    }

    /** Seconds round up and stop at zero. */
    @Test
    fun seconds() {
        assertEquals(3, secondsLeft(12_100, 10_000))
        assertEquals(0, secondsLeft(9_000, 10_000))
        assertEquals(0, secondsLeft(null, 10_000))
    }
}
