// Purpose: Check reading of the desktop's QR code, and what a scan does to the saved list.
package org.astrometrics.remote.telescopes

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

private const val LINK = "astrometrics-phone://connect?v=1&name=Robin%27s%20laptop&host=robin-laptop.local" +
    "&address=192.168.1.20&port=5001&key=K7QF-2MXP-9RTD" // An example key. betterleaks:allow

/** Tests for [parsePairingCode] and [TelescopeList.entryFor]. */
class PairingCodeTest {
    private val code = parsePairingCode(LINK) as PairingCode.Desktop

    /** A full code is read and decoded, and printing it does not show the key. */
    @Test
    fun goodCode() {
        assertEquals("Robin's laptop", code.name)
        assertEquals("robin-laptop.local", code.host)
        assertEquals("192.168.1.20", code.address)
        assertEquals(5001, code.port)
        assertEquals("K7QF-2MXP-9RTD", code.phoneKey)
        assertFalse(code.toString().contains("K7QF"))
    }

    /** The address may be missing, and unknown extras are ignored. */
    @Test
    fun missingAddressAndExtras() {
        val read = parsePairingCode(LINK.replace("&address=192.168.1.20", "&colour=red")) as PairingCode.Desktop
        assertNull(read.address)
    }

    /** Anything that is not a whole, right code gives nothing. */
    @Test
    fun otherTexts() {
        val wrong = listOf(
            "",
            "hello there",
            "https://example.com/?v=1",
            LINK.replace("astrometrics-phone:", "astrometrics:"),
            LINK.replace("//connect", "//delete"),
            LINK.replace("v=1&", ""),
            LINK.replace("v=1", "v=0"),
            LINK.replace("host=robin-laptop.local", "host="),
            LINK.replace("host=robin-laptop.local", "host=evil.example%2Fpath"),
            LINK.replace("port=5001", "port=70000"),
            LINK.replace("&port=5001", ""),
            LINK.replace("key=K7QF-2MXP-9RTD", "key=K7QF"), // betterleaks:allow
            LINK.replace("address=192.168.1.20", "address=999.1.1.1"),
            LINK.replace("Robin%27s", "Robin%2"),
        )
        for (text in wrong) assertNull(text, parsePairingCode(text))
    }

    /** A newer version is told apart, so the user can be told. */
    @Test
    fun newerVersion() {
        assertEquals(PairingCode.FromNewerVersion, parsePairingCode(LINK.replace("v=1", "v=3")))
    }

    /** A code of the withdrawn version is told apart, so the user scans the present one. */
    @Test
    fun withdrawnVersion() {
        assertEquals(PairingCode.OutOfDate, parsePairingCode(LINK.replace("v=1", "v=2") + "&fp=abc"))
    }

    /** A first scan adds an entry with the code's name. */
    @Test
    fun firstScanAdds() {
        val entry = TelescopeList.firstRun.entryFor(code, newId = "new")
        assertEquals(
            SavedTelescope(
                id = "new",
                name = "Robin's laptop",
                host = "robin-laptop.local",
                port = 5001,
                kind = ConnectionKind.ASTROMETRICS,
                address = "192.168.1.20",
            ),
            entry,
        )
    }

    /** The same host, or the same address and port, updates the entry and keeps the user's name. */
    @Test
    fun rescanUpdates() {
        val byHost = SavedTelescope("a", "Desk", "Robin-Laptop.local", 5000, ConnectionKind.ASTROMETRICS)
        val byAddress = SavedTelescope("b", "Shed", "192.168.1.20", 5001, ConnectionKind.ASTROMETRICS)
        for (old in listOf(byHost, byAddress)) {
            val list = TelescopeList.firstRun.save(old)
            val changed = list.save(list.entryFor(code, newId = "new"))
            assertEquals(1, changed.entries.size)
            assertEquals(old.id, changed.chosenDesktopId)
            assertEquals(old.name, changed.chosenDesktop?.name)
            assertEquals(5001, changed.chosenDesktop?.port)
            assertEquals("192.168.1.20", changed.chosenDesktop?.address)
        }
    }

    /** A telescope entry with the same host is never taken over. */
    @Test
    fun telescopeIsNotOverwritten() {
        val telescope = SavedTelescope("t", "Scope", "robin-laptop.local", 7624)
        assertEquals("new", TelescopeList(listOf(telescope), "t").entryFor(code, newId = "new").id)
    }

    /** The address is saved and read back, and old lists have none. */
    @Test
    fun addressInJson() {
        val list = TelescopeList.firstRun.save(TelescopeList.firstRun.entryFor(code, newId = "new"))
        assertEquals(list, telescopeListFromJsonText(list.toJsonText()))
        val telescope = SavedTelescope("t", "Scope", "mount.local", 7624)
        assertFalse(TelescopeList.firstRun.save(telescope).toJsonText().contains("address"))
        assertFalse(list.toJsonText().contains("K7QF"))
    }
}
