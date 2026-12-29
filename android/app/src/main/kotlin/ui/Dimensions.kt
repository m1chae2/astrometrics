// Purpose: Every size and corner radius of the app, named after the desktop's tokens.
package org.astrometrics.remote.ui

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.unit.dp

/** The desktop's spacing scale and the few fixed sizes. */
object Space {
    val one = 4.dp
    val two = 8.dp
    val three = 12.dp
    val four = 16.dp

    /** The space between the screen's edge and its panels. */
    val framePadding = 6.dp

    /** The space between the buttons of the arrow pad. */
    val navigatorGap = 6.dp
}

/** Line widths and the sizes of small parts. */
object Size {
    val border = 1.dp

    /** The limits of an arrow pad button. */
    val smallestPadButton = 72.dp
    val largestPadButton = 128.dp
    val selectedEdge = 3.dp
    val statusDot = 8.dp

    /** The height of the line with the name and the three dots. */
    val topLine = 32.dp
    val progressBar = 7.dp

    /** The smallest thing a finger is asked to hit. */
    val touchTarget = 48.dp

    /** The narrowest speed button, so that short names are still easy to hit. */
    val speedButton = 64.dp

    /** The height of the bar with the two tabs. */
    val tabBar = 62.dp

    /** The least width of the same tabs when they stand at the side. */
    val tabRail = 80.dp
    val tabIcon = 20.dp

    /** The width of a target's card in a row: a name such as "NGC 2903", a warning and the handle. */
    val nightCard = 300.dp
}

/** The desktop's corner radii. */
object Radius {
    val sm = RoundedCornerShape(4.dp)

    /** Buttons and fields. */
    val md = RoundedCornerShape(6.dp)

    /** Panels and dialogs. */
    val lg = RoundedCornerShape(8.dp)
}
