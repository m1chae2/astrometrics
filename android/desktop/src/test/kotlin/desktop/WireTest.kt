// Purpose: Check how strictly the desktop's answers are read into their types.
package org.astrometrics.remote.desktop

import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.astrometrics.remote.desktop.wire.JobSummary
import org.astrometrics.remote.desktop.wire.Observation
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests for [wireJson]. */
class WireTest {
    /** The same JSON text without this field. */
    private fun without(text: String, field: String) = JsonObject(Json.parseToJsonElement(text).jsonObject - field).toString()

    /** A field that is missing is an error, not a silent blank. */
    @Test
    fun missingField() {
        val text = without(json(job("stacking", "running")), "status")
        assertThrows(SerializationException::class.java) { wireJson.decodeFromString<JobSummary>(text).status }
    }

    /** "remaining" may be empty, and then nothing is left. Without it at all, an observation is not taken for done. */
    @Test
    fun missingRemaining() {
        val whole = json(observation("1", "M 45", "planned"))
        assertEquals(null, wireJson.decodeFromString<Observation>(changed(whole, """{"remaining":null}""")).remaining)
        val text = without(whole, "remaining")
        assertThrows(SerializationException::class.java) { wireJson.decodeFromString<Observation>(text).remaining }
    }

    /** A field of a later desktop is left alone, and so is a new word. */
    @Test
    fun unknownField() {
        val later = """{"status":"new word","new_field":{"of":"a later desktop"}}"""
        assertEquals("new word", wireJson.decodeFromString<JobSummary>(changed(json(job("stacking", "running")), later)).status)
    }
}
