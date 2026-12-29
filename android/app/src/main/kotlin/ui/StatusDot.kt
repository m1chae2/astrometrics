// Purpose: The color of a state, and the small dot that goes in front of a status word.
package org.astrometrics.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import org.astrometrics.remote.service.PartTone

/** A dot. It only supports the word beside it, which carries the meaning. */
@Composable
fun StatusDot(color: Color) {
    Box(Modifier.size(Size.statusDot).background(color, CircleShape))
}

/** The color of a state. A state with no color of its own is the ordinary gray. */
@Composable
@ReadOnlyComposable
fun toneColor(tone: PartTone?): Color = when (tone) {
    PartTone.GOOD -> look.good
    PartTone.CAUTION -> look.caution
    PartTone.BAD -> look.bad
    PartTone.LABEL, null -> look.textDim
    PartTone.TARGET -> look.target
    PartTone.ACTIVE -> look.active
}
