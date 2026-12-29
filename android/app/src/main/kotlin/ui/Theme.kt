/*
 * Purpose: Every color and text size of the app, and the Material theme built from them.
 *
 * The names follow the tokens of the desktop app's theme.css, so that the two
 * can be compared. Sizes and corner radii are in Dimensions.kt.
 */
package org.astrometrics.remote.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/** The desktop's colors. Each is named after its token in theme.css. */
object Palette {
    val greyDarkest = Color(0xFF1E1E20)
    val greyDark = Color(0xFF242426)
    val greyMedium = Color(0xFF2E2E32)
    val greyLight = Color(0xFF44444A)
    val greyLighter = Color(0xFF54545C)
    val greyLightest = Color(0xFF64646E)
    val modalBackground = Color(0xFF1E1E24)
    val termBorder = Color(0xFF2E2E2E)

    val white = Color(0xFFFFFFFF)
    val textPrimary = Color(0xFFEAEAEA)
    val textDim = Color(0xFFAAAAAA)
    val textMuted = Color(0xFF888888)

    val accentBlue = Color(0xFF3584E4)
    val adwaitaBlue = Color(0xFF244A70)
    val adwaitaBlueLight = Color(0xFF3584E4)
    val slateBlue = Color(0xFF1F4868)
    val slateBlueLight = Color(0xFF4B8EC8)

    val accentRed = Color(0xFFE01B24)
    val buttonRedPending = Color(0xFFFF5252)

    // The camera and the target in the desktop's status bar.
    val statusCyan = Color(0xFF33C7DE)
    val statusCyanBright = Color(0xFF00FFFF)

    // Tracking is the desktop's success green. Stopped and out of reach are softened.
    val stateGood = Color(0xFF26A269)
    val stateBad = Color(0xFFD96A62)
    val stateCaution = Color(0xFFD9B84F)

    // The see-through surfaces of the desktop: white laid thinly over what is behind.
    val surfaceSubtle = white.copy(alpha = 0.04f)
    val borderControl = white.copy(alpha = 0.12f)
    val surfaceInsetStrong = Color.Black.copy(alpha = 0.2f)
}

/** One type scale: the desktop's sizes, a little larger for a phone held at arm's length. */
private val typography = Typography(
    titleLarge = TextStyle(fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.Bold),
    titleMedium = TextStyle(fontSize = 17.sp, lineHeight = 24.sp, fontWeight = FontWeight.Bold),
    bodyLarge = TextStyle(fontSize = 16.sp, lineHeight = 22.sp),
    bodyMedium = TextStyle(fontSize = 14.sp, lineHeight = 20.sp),
    bodySmall = TextStyle(fontSize = 13.sp, lineHeight = 18.sp),
    labelLarge = TextStyle(fontSize = 15.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium),
    labelMedium = TextStyle(
        fontSize = 12.sp,
        lineHeight = 16.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = 0.3.sp,
    ),
)

private val baseReading = TextStyle(
    fontSize = 17.sp,
    lineHeight = 24.sp,
    fontWeight = FontWeight.SemiBold,
    // Equally wide digits, so that a value does not shift as it changes.
    fontFeatureSettings = "tnum",
)

/** Readings such as altitude. */
val readingStyle: TextStyle
    @Composable @ReadOnlyComposable
    get() = baseReading.copy(fontFamily = look.readingFont)

/** The Tonight screen's main readings, large enough to read at a glance. */
val largeReadingStyle: TextStyle
    @Composable @ReadOnlyComposable
    get() = readingStyle.copy(fontSize = 28.sp, lineHeight = 34.sp)

/** The target on the Tonight screen, large enough to read from across the room. */
val targetStyle = TextStyle(fontSize = 38.sp, lineHeight = 44.sp, fontWeight = FontWeight.Bold)

// Material's own parts, such as the text cursor and the ripple, take their colors from here.
private val darkColors = darkColorScheme(
    primary = Palette.accentBlue,
    onPrimary = Palette.white,
    primaryContainer = Palette.adwaitaBlue,
    onPrimaryContainer = Palette.textPrimary,
    secondary = Palette.accentBlue,
    onSecondary = Palette.white,
    secondaryContainer = Palette.adwaitaBlue,
    onSecondaryContainer = Palette.textPrimary,
    tertiary = Palette.accentBlue,
    onTertiary = Palette.white,
    background = Palette.greyDarkest,
    onBackground = Palette.textPrimary,
    surface = Palette.greyDarkest,
    onSurface = Palette.textPrimary,
    surfaceVariant = Palette.greyMedium,
    onSurfaceVariant = Palette.textDim,
    error = Palette.buttonRedPending,
    onError = Palette.white,
    outline = Palette.greyLighter,
    outlineVariant = Palette.greyLight,
    surfaceContainerLowest = Palette.greyDarkest,
    surfaceContainerLow = Palette.greyDark,
    surfaceContainer = Palette.greyDark,
    surfaceContainerHigh = Palette.greyMedium,
    surfaceContainerHighest = Palette.greyMedium,
)

private val shapes = Shapes(
    extraSmall = Radius.md,
    small = Radius.md,
    medium = Radius.md,
    large = Radius.lg,
    extraLarge = Radius.lg,
)

/**
 * Applies one of the looks to everything inside.
 *
 * Both are dark, whatever the phone's setting: the app is used beside a telescope at night.
 *
 * @param onChangeStyle Changes to the other look.
 */
@Composable
fun RemoteTheme(style: AppStyle, onChangeStyle: () -> Unit, content: @Composable () -> Unit) {
    val isMaterial = style == AppStyle.MATERIAL
    val context = LocalContext.current
    val colors = remember(isMaterial, context) {
        if (isMaterial) dynamicDarkColorScheme(context) else darkColors
    }
    val chosenLook = remember(colors) { if (isMaterial) materialLook(colors) else desktopLook }
    MaterialTheme(
        colorScheme = colors,
        shapes = if (isMaterial) MaterialTheme.shapes else shapes,
        typography = typography,
    ) {
        CompositionLocalProvider(
            LocalLook provides chosenLook,
            LocalChangeStyle provides onChangeStyle,
            content = content,
        )
    }
}
