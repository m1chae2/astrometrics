/*
 * Purpose: Check that the INDI stream reader copes with the ways a server can send its text.
 */
package org.astrometrics.remote.mount

import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests of [IndiStreamReader]. */
class IndiStreamReaderTest {
    private val sample = """<?xml version="1.0"?><!-- a > b -->
        <defSwitchVector device="Mount's &amp; more" name='A' message='x &gt; y &#65;&#x42; &nope;'>
          <defSwitch name="ONE" label='1 > 0'>
            On
          </defSwitch>
        </defSwitchVector><delProperty device='d'/>"""

    /** Several elements, both quote styles, entities and comments are read from one piece. */
    @Test
    fun readsSeveralElementsInOnePiece() {
        val elements = IndiStreamReader().feed(sample)
        assertEquals(listOf("defSwitchVector", "delProperty"), elements.map { it.name })
        assertEquals("Mount's & more", elements[0].attributes["device"])
        assertEquals("x > y AB &nope;", elements[0].attributes["message"])
        assertEquals("1 > 0", elements[0].children.single().attributes["label"])
        assertEquals("On", elements[0].children.single().text)
    }

    /** The result is the same wherever the stream is cut. */
    @Test
    fun readsPiecesCutAnywhere() {
        val whole = IndiStreamReader().feed(sample)
        for (size in 1..7) {
            val reader = IndiStreamReader()
            assertEquals(whole, sample.chunked(size).flatMap { reader.feed(it) })
        }
    }

    /** Unknown elements come through whole, so the caller can pass over them. */
    @Test
    fun keepsReadingAfterAnUnknownElement() {
        val elements = IndiStreamReader().feed("<odd><inner>t</inner></odd><message device='d' message='hi'/>")
        assertEquals(listOf("odd", "message"), elements.map { it.name })
    }

    /** Binary data is passed over, even when it is far larger than the limit. */
    @Test
    fun ignoresBlobsOfAnySize() {
        val reader = IndiStreamReader(maximumElementCharacters = 1_000)
        reader.feed("<setBLOBVector device='d' name='b'><oneBLOB name='x'>")
        repeat(100) { reader.feed("A".repeat(1_000)) }
        val elements = reader.feed("</oneBLOB></setBLOBVector><message device='d'/>")
        assertEquals(emptyList<IndiElement>(), elements[0].children)
        assertEquals("message", elements[1].name)
    }

    /** A server cannot make the reader hold more and more. */
    @Test
    fun refusesWhatIsTooLargeOrTooDeep() {
        assertThrows(IOException::class.java) { IndiStreamReader(100).feed("<a>" + "x".repeat(200)) }
        assertThrows(IOException::class.java) { IndiStreamReader(100).feed("<a>" + "<b/>".repeat(200)) }
        assertThrows(IOException::class.java) { IndiStreamReader().feed("<a b='" + "x".repeat(100_000)) }
        assertThrows(IOException::class.java) { IndiStreamReader().feed("<a>".repeat(100)) }
        assertThrows(IOException::class.java) { IndiStreamReader().feed("<a></b>") }
    }

    /** The limit is for one element, not for the whole stream. */
    @Test
    fun countsEachElementSeparately() {
        val reader = IndiStreamReader(100)
        repeat(1_000) { assertEquals(1, reader.feed("  <message device='d'/>\n").size) }
    }
}
