/*
 * Purpose: Turn text parts into the styled text Android shows in a notification.
 *
 * Android keeps only some styles in a promoted notification, and what it keeps
 * differs between versions. So each color is given twice: as the app's own color,
 * and as a "semantic style", which names a meaning and lets Android pick the color.
 * Android 17 drops the first and uses the second. The text must read well without either.
 */
package org.astrometrics.remote.service

import android.content.Context
import android.graphics.Typeface
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.text.style.TypefaceSpan
import android.text.style.UnderlineSpan
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.core.app.NotificationCompat
import org.astrometrics.remote.R
import org.astrometrics.remote.ui.Palette

/** The app's color for a tone. */
private fun toneColor(tone: PartTone): Color = when (tone) {
    PartTone.GOOD -> Palette.stateGood
    PartTone.CAUTION -> Palette.stateCaution
    PartTone.BAD -> Palette.stateBad
    PartTone.LABEL -> Palette.textDim
    PartTone.TARGET -> Palette.statusCyanBright
    PartTone.ACTIVE -> Palette.statusCyan
}

/** The meaning Android knows that is nearest to a tone, or null when none fits. */
internal fun semanticStyle(tone: PartTone): Int? = when (tone) {
    PartTone.GOOD -> NotificationCompat.SEMANTIC_STYLE_SAFE
    PartTone.CAUTION -> NotificationCompat.SEMANTIC_STYLE_CAUTION
    PartTone.BAD -> NotificationCompat.SEMANTIC_STYLE_DANGER
    PartTone.LABEL -> null
    // Android 17 drops the cyan of a live notification, so its blue stands in.
    PartTone.TARGET, PartTone.ACTIVE -> NotificationCompat.SEMANTIC_STYLE_INFO
}

/** The styles of one part. */
private fun spansFor(part: TextPart): List<Any> = buildList {
    if (part.isBold) add(StyleSpan(Typeface.BOLD))
    if (part.isMono) add(TypefaceSpan("monospace"))
    if (part.isUnderlined) add(UnderlineSpan())
    val tone = part.tone ?: return@buildList
    add(ForegroundColorSpan(toneColor(tone).toArgb()))
    semanticStyle(tone)?.let { add(NotificationCompat.createSemanticStyleAnnotation(it)) }
}

/** The word on a notification's Stop button, in red. Android decides whether the color shows. */
fun stopLabel(context: Context): CharSequence =
    styledText(listOf(TextPart(context.getString(R.string.action_stop), PartTone.BAD)))

/** Joins the parts into one text with their styles. */
fun styledText(parts: List<TextPart>): CharSequence {
    val builder = SpannableStringBuilder()
    for (part in parts) {
        val start = builder.length
        builder.append(part.text)
        for (span in spansFor(part)) {
            builder.setSpan(span, start, builder.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
    }
    return builder
}
