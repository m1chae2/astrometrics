// Purpose: Decide which of the screens exist and which one is open. No drawing here, so tests can check it.
package org.astrometrics.remote.ui

import org.astrometrics.remote.R

/** The screens of the app. */
enum class AppTab(val titleResource: Int, val iconResource: Int) {
    /** The arrows. It always exists. */
    CONTROL(R.string.tab_control, R.drawable.ic_tab_control),

    /** The night: how it goes, its plan and the last picture. It exists only while a desktop connection is on. */
    TONIGHT(R.string.tab_tonight, R.drawable.ic_tab_tonight),

    /** Analysis and stacking of a target, and the picture they made. It exists only with a desktop, too. */
    PROCESSING(R.string.tab_processing, R.drawable.ic_tab_processing),
}

/**
 * The screens there are now.
 *
 * @param isDesktopOn True between Connect and Disconnect of a desktop, also while the link is lost.
 */
fun appTabs(isDesktopOn: Boolean): List<AppTab> =
    if (isDesktopOn) AppTab.entries else listOf(AppTab.CONTROL)

/** The screen to show: the one the user chose, or Control when that one is gone. */
fun shownTab(chosen: AppTab, tabs: List<AppTab>): AppTab = if (chosen in tabs) chosen else AppTab.CONTROL
