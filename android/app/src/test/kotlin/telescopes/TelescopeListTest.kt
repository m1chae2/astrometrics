// Purpose: Check saving, reading, changing and validating the telescope list.
package org.astrometrics.remote.telescopes

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for the telescope list, its JSON text and its checks. */
class TelescopeListTest {
    private val first = SavedTelescope("first", "Backyard", "mount.local", 7624)
    private val second = SavedTelescope("second", "Backyard \"big\" one", "192.168.1.20", 7625)

    /** A new install has nothing saved and nothing chosen. */
    @Test
    fun firstRunList() {
        val list = telescopeListFromJsonText(null)
        assertTrue(list.entries.isEmpty())
        assertNull(list.chosenTelescope)
        assertNull(list.chosenDesktop)
    }

    /** What is written is read back the same. */
    @Test
    fun jsonRoundTrip() {
        val list = TelescopeList.firstRun.save(first).save(second)
        assertEquals(list, telescopeListFromJsonText(list.toJsonText()))
    }

    /** Text that cannot be read gives the first-run list. */
    @Test
    fun damagedTextGivesFirstRun() {
        assertEquals(TelescopeList.firstRun, telescopeListFromJsonText("not json"))
    }

    /** An entry with a bad port is left out. */
    @Test
    fun damagedEntryIsSkipped() {
        val text = """{"telescopes":[{"id":"a","host":"mount","port":0,"kind":"INDI"}]}"""
        assertTrue(telescopeListFromJsonText(text).telescopes.isEmpty())
    }

    /** A list the user emptied stays empty. */
    @Test
    fun emptyListStaysEmpty() {
        val empty = TelescopeList.firstRun.save(first).delete("first")
        assertNull(empty.chosenTelescope)
        assertEquals(empty, telescopeListFromJsonText(empty.toJsonText()))
    }

    /** Saving a known id replaces the entry. */
    @Test
    fun saveReplaces() {
        val list = TelescopeList.firstRun.save(first).save(second).save(second.copy(name = "New name"))
        assertEquals(2, list.telescopes.size)
        assertEquals("New name", list.chosenTelescope?.name)
    }

    /** Deleting the chosen entry chooses another; choosing an unknown one does nothing. */
    @Test
    fun deleteAndChoose() {
        val list = TelescopeList.firstRun.save(first).save(second)
        assertEquals("first", list.delete("second").chosenTelescopeId)
        assertEquals(list, list.choose("missing"))
    }

    /** Hosts must not be empty or have spaces. */
    @Test
    fun hostCheck() {
        assertTrue(isValidHost("mount.local"))
        assertTrue(isValidHost("10.0.0.2"))
        assertFalse(isValidHost(""))
        assertFalse(isValidHost("my mount"))
    }

    /** Ports run from 1 to 65535. */
    @Test
    fun portCheck() {
        assertEquals(1, parsePort("1"))
        assertEquals(65535, parsePort(" 65535 "))
        assertNull(parsePort("0"))
        assertNull(parsePort("65536"))
        assertNull(parsePort("seven"))
    }
}
