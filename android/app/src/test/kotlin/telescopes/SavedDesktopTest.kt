// Purpose: Check that old saved lists still load, and that phone keys are kept and deleted correctly.
package org.astrometrics.remote.telescopes

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for desktop entries in the saved list. */
class SavedDesktopTest {
    private val desktop = SavedTelescope("desk", "Desk", "10.0.0.5", 5000, ConnectionKind.ASTROMETRICS)
    private val withTelescope =
        TelescopeList.firstRun.save(SavedTelescope("scope", "Backyard", "mount.local", 7624))

    /** A list saved before desktop entries existed loads unchanged. */
    @Test
    fun oldListLoadsUnchanged() {
        val old = """{"telescopes":[{"id":"scope","name":"Backyard",
            "host":"mount.local","port":7624,"kind":"INDI"}],"chosenId":"scope"}"""
        assertEquals(withTelescope, telescopeListFromJsonText(old))
    }

    /** An old list whose chosen entry was a desktop keeps that choice. */
    @Test
    fun oldChosenDesktop() {
        val old = """{"telescopes":[
            {"id":"scope","name":"Backyard","host":"mount.local","port":7624,"kind":"INDI"},
            {"id":"desk","name":"Desk","host":"10.0.0.5","port":5000,"kind":"ASTROMETRICS"}],"chosenId":"desk"}"""
        val list = telescopeListFromJsonText(old)
        assertEquals(withTelescope.save(desktop).entries, list.entries)
        assertEquals("desk", list.chosenDesktop?.id)
        assertEquals("scope", list.chosenTelescope?.id)
    }

    /** The desktop connected last is opened by itself, and none after a Disconnect or when it was deleted. */
    @Test
    fun desktopToOpen() {
        val list = withTelescope.save(desktop).save(desktop.copy(id = "laptop"))
        assertEquals("laptop", list.desktopToOpen(null)?.id)
        assertEquals("desk", list.desktopToOpen("desk")?.id)
        assertEquals(null, list.desktopToOpen(""))
        assertEquals(null, list.delete("desk").desktopToOpen("desk"))
        assertEquals(null, TelescopeList.firstRun.desktopToOpen(null))
    }

    /** Telescopes and desktops are listed apart, each with its own choice. */
    @Test
    fun twoChoices() {
        val second = desktop.copy(id = "laptop")
        val list = withTelescope.save(desktop).save(second).choose("desk").choose("scope")
        assertEquals(listOf("scope"), list.telescopes.map { it.id })
        assertEquals(listOf("desk", "laptop"), list.desktops.map { it.id })
        assertEquals("desk", list.chosenDesktop?.id)
        assertEquals("scope", list.chosenTelescope?.id)
        assertEquals("laptop", list.delete("desk").chosenDesktop?.id)
        assertEquals(list, telescopeListFromJsonText(list.toJsonText()))
    }

    /** A desktop entry is read back, and its JSON holds no key. */
    @Test
    fun desktopRoundTrip() {
        val list = withTelescope.save(desktop)
        val text = list.toJsonText()
        assertEquals(list, telescopeListFromJsonText(text))
        assertFalse(text.contains("key", ignoreCase = true))
    }

    /** A key is unused once its entry is deleted or is no longer a desktop. */
    @Test
    fun unusedKeys() {
        val names = listOf("telescopes", phoneKeyName("desk"))
        val withDesktop = withTelescope.save(desktop)
        assertTrue(unusedPhoneKeyNames(names, withDesktop).isEmpty())
        assertEquals(listOf("phone_key_desk"), unusedPhoneKeyNames(names, withDesktop.delete("desk")))
        val changed = withDesktop.save(desktop.copy(kind = ConnectionKind.INDI))
        assertEquals(listOf("phone_key_desk"), unusedPhoneKeyNames(names, changed))
    }

    /** Keys are letters, digits and dashes. */
    @Test
    fun keyCheck() {
        assertTrue(isValidPhoneKey("K7QF-2MXP-9RTD"))
        assertTrue(isValidPhoneKey("k7qf2mxp9rtd"))
        assertFalse(isValidPhoneKey(""))
        assertFalse(isValidPhoneKey("---"))
        assertFalse(isValidPhoneKey("K7QF 2MXP"))
        assertFalse(isValidPhoneKey("K7QF\n"))
    }
}
