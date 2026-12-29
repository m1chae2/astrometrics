/*
 * Purpose: Check when a move needs a solar filter, and the Sun's place against
 * the Astropy Python library.
 */
package org.astrometrics.remote.mount

import java.time.Instant
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [sunRisk] and [sunPosition]. */
class SunRiskTest {
    private val site = Site(39.7, -105.0)
    private val denver = ZoneId.of("America/Denver")

    /** The Sun near noon in winter there: 27 degrees high, in the south. */
    private val noon = millis("2026-12-26T19:30:00Z")
    private val night = millis("2026-12-27T05:00:00Z")

    private fun millis(text: String) = Instant.parse(text).toEpochMilli()

    private fun risk(status: MountStatus, at: Long = noon, isParking: Boolean = false, zone: ZoneId = denver) =
        sunRisk(status, isParking, at, zone)

    /** Three moments of three seasons, as Astropy computes them. */
    @Test
    fun matchesAstropy() {
        for ((moment, rightAscension, declination) in listOf(
            Triple("2026-12-26T19:30:00Z", 18.365653, -23.341761),
            Triple("2026-06-21T03:00:00Z", 5.984372, 23.437765),
            Triple("2027-03-20T02:00:00Z", 23.953379, -0.303181),
        )) {
            val sun = sunPosition(millis(moment))
            assertEquals(rightAscension, sun.rightAscensionHours, 0.002)
            assertEquals(declination, sun.declinationDegrees, 0.02)
        }
    }

    /** With a position, only a move near the Sun is a risk. A park goes to an unknown place. */
    @Test
    fun knownPosition() {
        val away = MountStatus(site = site, altitudeDegrees = 60.0, azimuthDegrees = 0.0)
        val near = MountStatus(site = site, altitudeDegrees = 30.0, azimuthDegrees = 182.0)
        assertEquals(SunRisk.NONE, risk(away))
        assertEquals(SunRisk.UP, risk(away, isParking = true))
        assertEquals(SunRisk.NEAR, risk(near))
        assertEquals(SunRisk.NONE, risk(near, at = night))
        // The place among the stars is enough, and the nearer of the two counts.
        val byStars = away.copy(rightAscensionHours = 18.4, declinationDegrees = -23.0)
        assertEquals(SunRisk.NEAR, risk(byStars))
        assertEquals(SunRisk.NEAR, risk(byStars.copy(site = null)))
    }

    /** A mount that tells nothing is a risk by day, and none when it is surely dark. */
    @Test
    fun unknownPosition() {
        assertEquals(SunRisk.UP, risk(MountStatus(site = site)))
        assertEquals(SunRisk.MAYBE_UP, risk(MountStatus()))
        assertEquals(SunRisk.NONE, risk(MountStatus(), at = night))
        // 5 PM is dusk in December, and 9 PM in June.
        assertEquals(SunRisk.MAYBE_UP, risk(MountStatus(), at = millis("2026-12-27T00:00:00Z")))
        assertEquals(SunRisk.MAYBE_UP, risk(MountStatus(), at = millis("2026-06-21T03:00:00Z")))
    }

    /** South of the equator the days are long in December, also where the clocks never change. */
    @Test
    fun southernSummer() {
        val evening = millis("2026-12-26T09:30:00Z")
        assertEquals(SunRisk.MAYBE_UP, risk(MountStatus(), at = evening, zone = ZoneId.of("Australia/Sydney")))
        assertEquals(SunRisk.MAYBE_UP, risk(MountStatus(), at = evening, zone = ZoneId.of("Australia/Brisbane")))
    }
}
