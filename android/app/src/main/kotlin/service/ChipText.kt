// Purpose: Choose the few words of the status bar chip while the telescope tracks.
package org.astrometrics.remote.service

import org.astrometrics.remote.R

/**
 * The longest chip text, in characters. Android draws a chip at most 96 dp wide,
 * icon included, and leaves out the whole text when it does not fit. "NGC 7331"
 * just fits on a Pixel 9, and "Tracking M 13" does not.
 */
const val LONGEST_CHIP_CHARACTERS = 8

/** A target without its second name, such as "M 52" for "M 52 - Bubble Nebula", for a narrow place. */
fun shortTarget(name: String): String = name.substringBefore(" - ").trim()

/**
 * The chip while tracking: the target's name, or "Tracking" when there is none.
 * A target's second name, as in "M 52 - Bubble Nebula", is left out.
 */
fun trackingChip(targetName: String?, words: Words): String {
    val shortName = targetName?.let(::shortTarget).orEmpty()
    return when {
        shortName.isEmpty() -> words.text(R.string.chip_tracking)
        shortName.length <= LONGEST_CHIP_CHARACTERS -> shortName
        // One character is kept for the three dots that show the name was cut.
        else -> shortName.take(LONGEST_CHIP_CHARACTERS - 1).trimEnd() + "\u2026"
    }
}
