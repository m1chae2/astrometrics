// Purpose: Describe notification text as parts with a meaning, without any Android classes.
package org.astrometrics.remote.service

import org.astrometrics.remote.R

/** What a colored part of a text stands for. The screen and [styledText] pick the color. */
enum class PartTone {
    /** All is well, such as tracking. Green. */
    GOOD,

    /** The desktop cannot be reached, or something is not quite right. Yellow. */
    CAUTION,

    /** The telescope stopped without being asked to. Red. */
    BAD,

    /** A small label before a value. */
    LABEL,

    /** The target's name. Bright cyan, as in the desktop's status bar. */
    TARGET,

    /** The camera is exposing. Cyan, as in the desktop's status bar. */
    ACTIVE,
}

/**
 * A piece of text that is all styled the same way.
 *
 * @property text The words.
 * @property tone What the color stands for, or null for the ordinary text color.
 * @property isBold True for the words that should stand out.
 * @property isMono True for a state or a value, which the desktop writes in its fixed-width font.
 * @property isUnderlined True for the target's name, which the desktop underlines.
 */
data class TextPart(
    val text: String,
    val tone: PartTone? = null,
    val isBold: Boolean = false,
    val isMono: Boolean = false,
    val isUnderlined: Boolean = false,
)

/** The words of the parts without any style. */
fun List<TextPart>.plainText(): String = joinToString("") { it.text }

/** A colored dot and the state in words, such as "Tracking", as on the app's screens. */
fun stateParts(state: String, tone: PartTone?, words: Words): List<TextPart> = listOf(
    TextPart(words.text(R.string.state_dot), tone),
    TextPart(" "),
    TextPart(state, tone, isMono = true),
)
