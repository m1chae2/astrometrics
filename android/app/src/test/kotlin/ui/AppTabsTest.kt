// Purpose: Check which tabs exist and which one opens.
package org.astrometrics.remote.ui

import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [appTabs] and [shownTab]. */
class AppTabsTest {
    /** Without a desktop connection there is only Control. */
    @Test
    fun whichTabsExist() {
        assertEquals(listOf(AppTab.CONTROL), appTabs(isDesktopOn = false))
        assertEquals(listOf(AppTab.CONTROL, AppTab.TONIGHT, AppTab.PROCESSING), appTabs(isDesktopOn = true))
    }

    /** The chosen tab opens while it exists, and Control takes over when it does not. */
    @Test
    fun whichTabOpens() {
        val both = appTabs(isDesktopOn = true)
        assertEquals(AppTab.TONIGHT, shownTab(AppTab.TONIGHT, both))
        assertEquals(AppTab.CONTROL, shownTab(AppTab.CONTROL, both))
        assertEquals(AppTab.CONTROL, shownTab(AppTab.TONIGHT, appTabs(isDesktopOn = false)))
    }
}
