/*
 * Purpose: Check the Alt and Az worked out from RA and Dec against values from
 * other sources: a textbook example and the Astropy Python library.
 */
package org.astrometrics.remote.mount

import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [horizontalPosition]. */
class HorizontalPositionTest {
    /**
     * Venus from Washington on 10 April 1987 at 19:21 UTC (Meeus, Astronomical
     * Algorithms, example 13.b). The book counts azimuth from the south: 68.0337.
     */
    @Test
    fun matchesTheTextbookExample() {
        val position = horizontalPosition(
            rightAscensionHours = 23 + 9 / 60.0 + 16.641 / 3600,
            declinationDegrees = -(6 + 43 / 60.0 + 11.61 / 3600),
            latitudeDegrees = 38 + 55 / 60.0 + 17 / 3600.0,
            longitudeDegrees = -(77 + 3 / 60.0 + 56 / 3600.0),
            utcMillis = 545_080_860_000,
        )
        assertEquals(15.1249, position.altitudeDegrees, 0.01)
        assertEquals(248.0337, position.azimuthDegrees, 0.01)
    }

    /** A southern site with an east longitude, 15 January 2025 at 11:00 UTC, as Astropy computes it. */
    @Test
    fun matchesAstropySouthOfTheEquator() {
        val position = horizontalPosition(5.5, -30.0, -33.9, 151.2, 1_736_938_800_000)
        assertEquals(79.775, position.altitudeDegrees, 0.02)
        assertEquals(70.621, position.azimuthDegrees, 0.05)
    }
}
