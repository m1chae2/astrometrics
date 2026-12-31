// Purpose: Check how the desktop app's own status and jobs are read.
package org.astrometrics.remote.desktop

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.jsonObject
import org.astrometrics.remote.desktop.wire.SystemAlert
import org.astrometrics.remote.desktop.wire.TelescopeStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** A status as telescope:status writes it. */
private val STATUS = """
    {"ra":"16h 41m 14.40s","dec":"+36° 28′ 46.0″","altitude":"45° 30′ 0.0″","azimuth":"180° 15′ 0.0″",
     "tracking_status":"Tracking","connection_status":"Connected","target_name":"M 13","parked":false,
     "filter":"L","camera_status":"Exposing","camera_temperature":"-10.0°C","temperature":"4.5°C","humidity":"61%",
     "guiding_rms_total":0.5,"guiding_state":"guiding",
     "alignment_active":false,"alignment_attempts":[],"unasked_stop":{"kind":"tracking_ended","at_unix_ms":1800000000000}}
""".trimIndent()

/** What every status holds, with no reading in it. */
private const val BARE = """{"ra":"Unknown","dec":"Unknown","altitude":"Unknown","azimuth":"Unknown",
    "tracking_status":"Unknown","connection_status":"Connected"}"""

/** Tests for [readTelescope], [toDesktopJob] and [readAlerts]. */
class MonitorMessageTest {
    /** Reads JSON text as an object. */
    private fun json(text: String): JsonObject = Json.parseToJsonElement(text).jsonObject

    /** The telescope of a status that says nothing but these values. */
    private fun read(values: String) =
        readTelescope(wireJson.decodeFromJsonElement<TelescopeStatus>(JsonObject(json(BARE) + json("{$values}"))))

    /** A full status gives every value. */
    @Test
    fun fullStatus() {
        val telescope = readTelescope(wireJson.decodeFromString<TelescopeStatus>(STATUS))
        assertTrue(telescope.isConnected)
        assertEquals("Tracking", telescope.tracking)
        assertEquals("M 13", telescope.targetName)
        assertEquals("16h 41m 14s", telescope.rightAscension)
        assertEquals("+36° 28′ 46″", telescope.declination)
        assertEquals(45.5, telescope.altitudeDegrees!!, 1e-9)
        assertEquals(180.25, telescope.azimuthDegrees!!, 1e-9)
        assertEquals(4.5, telescope.outsideTemperatureCelsius!!, 1e-9)
        assertEquals(61.0, telescope.humidityPercent!!, 1e-9)
        assertEquals(0.5, telescope.guidingRmsArcsec!!, 1e-9)
        assertEquals(DesktopStop("tracking_ended", 1_800_000_000_000), telescope.stop)
        assertEquals(false, telescope.parked)
    }

    /** Placeholders are no readings. */
    @Test
    fun unknownValues() {
        val telescope = read(
            """"target_name":"-","filter":"-","temperature":"-","humidity":"0.0","parked":null,"unasked_stop":null""",
        )
        assertEquals(DesktopTelescope(isConnected = true, alignmentActive = false), telescope)
    }

    /** The stand-in zeros of an unreachable telescope are dropped. */
    @Test
    fun notConnected() {
        val telescope = read(""""connection_status":"Disconnected","ra":"00 00 00"""")
        assertFalse(telescope.isConnected)
        assertNull(telescope.rightAscension)
    }

    /** The desktop names each job and says which to tell of. A test run and its own download are not. */
    @Test
    fun jobs() {
        val jobs = listOf(
            job("stacking", "running", "M 13", "a", "Aligning").copy(progressDone = 3, progressTotal = 12),
            job("reindex", "queued", "global", "b"),
            job("diagnostics", "failed", "M 31", "c", "The check did not finish."),
            job("remote_sync", "running", "M 31", "d").copy(isListed = false),
            job("remote_sync", "running", "logs", "e"),
        ).mapNotNull { it.toDesktopJob() }
        assertEquals(
            listOf(
                DesktopJob("a", "Stacking", "M 13", "running", 3, 12, "Aligning"),
                DesktopJob("b", "Library reindex", null, "queued"),
                DesktopJob("e", "Download", null, "running"),
            ),
            jobs,
        )
        assertEquals(25, jobs[0].progressPercent)
    }

    /** An alert without words is not shown. */
    @Test
    fun alerts() {
        val told = wireJson.decodeFromString<List<SystemAlert>>(
            """[{"id":"g1","kind":"guiding_lost","message":"Guiding lost.","since":""},
                {"id":"x","kind":"wrong_filter","message":"","since":""}]""",
        )
        assertEquals(listOf(DesktopAlert("g1", "guiding_lost", "Guiding lost.")), readAlerts(told))
    }

    /** The desktop's own total and judgment count, also when it says that nothing is guiding. */
    @Test
    fun guidingJudgedByDesktop() {
        val high = read(""""guiding_rms_total":2.3,"guiding_limit_arcsec":1.9,"guiding_level":"high","guiding_state":"guiding"""")
        assertEquals(2.3, high.guidingRmsArcsec!!, 1e-9)
        assertEquals(true, high.isGuidingHigh)
        assertEquals(false, read(""""guiding_rms_total":1.2,"guiding_level":"good","guiding_state":"guiding"""").isGuidingHigh)
        assertNull(read(""""guiding_rms_total":null,"guiding_level":null""").guidingRmsArcsec)
        // Without a guider at work a number would be an old one.
        val calibrating = read(""""guiding_rms_total":1.2,"guiding_state":"calibrating"""")
        assertEquals(GuidingState.CALIBRATING, calibrating.guidingState)
        assertNull(calibrating.guidingRmsArcsec)
        assertNull(read(""""guiding_rms_total":1.2,"guiding_state":null""").guidingRmsArcsec)
        assertEquals(1.2, read(""""guiding_rms_total":1.2,"guiding_state":"guiding"""").guidingRmsArcsec!!, 1e-9)
        // Null until a focus was found.
        assertEquals(-1.4, read(""""temperature_change_since_focus_c":-1.4""").degreesSinceFocus!!, 1e-9)
        assertNull(read(""""temperature_change_since_focus_c":null""").degreesSinceFocus)
        assertEquals(1.6, read(""""refocus_limit_c":1.6""").refocusDegrees!!, 1e-9)
        assertNull(read(""""refocus_limit_c":null""").refocusDegrees)
    }
}
