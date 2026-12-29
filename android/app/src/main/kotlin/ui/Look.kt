/*
 * Purpose: The two looks of the app: the desktop app's own, and Android's Material 3.
 *
 * Both draw the same layout. A screen never names a color itself: it takes one from [look] by
 * what it is for, so that neither look can be forgotten when a screen changes.
 */
package org.astrometrics.remote.ui

import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp

/** Which look the user chose. */
enum class AppStyle {
    /** The desktop app's colors, thin edges and fixed-width readings. */
    DESKTOP,

    /** Material 3, in the colors Android takes from the wallpaper. */
    MATERIAL,
}

/** How a button is filled, edged and written on. */
data class ButtonColors(val fill: Color, val edge: Color, val content: Color)

/**
 * Every color, shape and font that differs between the looks, named after its use.
 *
 * @property panelEdge The line around a panel, or transparent for none.
 * @property menu The background of menus, dialogs and notes, which lie above the panels.
 * @property textStrong Readings and headings.
 * @property accent Progress and the open tab.
 * @property primary The main action, an arrow, and the choice in use.
 * @property held An arrow under a finger.
 * @property danger STOP and other buttons that end something. Strong red in both looks.
 * @property selectedShape The choice in use. Material 3 shows it by shape as well as color.
 * @property readingFont The font of the readings. Digits must all be equally wide in it.
 */
data class Look(
    val style: AppStyle,
    val panel: Color,
    val panelEdge: Color,
    val menu: Color,
    val menuEdge: Color,
    val field: Color,
    val fieldEdge: Color,
    val text: Color,
    val textStrong: Color,
    val textDim: Color,
    val accent: Color,
    val primary: ButtonColors,
    val held: ButtonColors,
    val neutral: ButtonColors,
    val danger: ButtonColors,
    val disabled: ButtonColors,
    val good: Color,
    val caution: Color,
    val bad: Color,
    val target: Color,
    val active: Color,
    val panelShape: Shape,
    val controlShape: Shape,
    val selectedShape: Shape,
    val padShape: Shape,
    val readingFont: FontFamily,
)

/** The look of the desktop app, from the tokens of its theme.css. */
val desktopLook = Look(
    style = AppStyle.DESKTOP,
    panel = Palette.greyDark,
    panelEdge = Palette.greyLight,
    menu = Palette.modalBackground,
    menuEdge = Palette.greyLighter,
    field = Palette.surfaceSubtle,
    fieldEdge = Palette.borderControl,
    text = Palette.textPrimary,
    textStrong = Palette.white,
    textDim = Palette.textDim,
    accent = Palette.accentBlue,
    primary = ButtonColors(Palette.slateBlue, Palette.slateBlueLight, Palette.white),
    held = ButtonColors(Palette.slateBlueLight, Palette.slateBlueLight, Palette.white),
    neutral = ButtonColors(Palette.greyLight, Palette.greyLighter, Palette.white),
    danger = ButtonColors(Palette.accentRed, Palette.buttonRedPending, Palette.white),
    disabled = ButtonColors(Palette.greyMedium, Palette.greyMedium, Palette.textMuted),
    good = Palette.stateGood,
    caution = Palette.stateCaution,
    bad = Palette.stateBad,
    // Bright cyan is too loud in large type on a phone.
    target = Palette.statusCyan,
    active = Palette.statusCyan,
    panelShape = Radius.lg,
    controlShape = Radius.md,
    selectedShape = Radius.md,
    padShape = Radius.md,
    readingFont = FontFamily.Monospace,
)

/** Material 3 in these colors. Green, yellow and STOP's red mean the same in both looks, so they stay. */
fun materialLook(colors: ColorScheme) = Look(
    style = AppStyle.MATERIAL,
    panel = colors.surfaceContainer,
    panelEdge = Color.Transparent,
    menu = colors.surfaceContainerHigh,
    menuEdge = Color.Transparent,
    field = Color.Transparent,
    fieldEdge = colors.outline,
    text = colors.onSurface,
    textStrong = colors.onSurface,
    textDim = colors.onSurfaceVariant,
    accent = colors.primary,
    primary = ButtonColors(colors.primary, Color.Transparent, colors.onPrimary),
    held = ButtonColors(colors.primary, Color.Transparent, colors.onPrimary),
    neutral = ButtonColors(colors.secondaryContainer, Color.Transparent, colors.onSecondaryContainer),
    danger = ButtonColors(Palette.accentRed, Color.Transparent, Palette.white),
    disabled = ButtonColors(
        colors.onSurface.copy(alpha = 0.12f),
        Color.Transparent,
        colors.onSurface.copy(alpha = 0.38f),
    ),
    good = Palette.stateGood,
    caution = Palette.stateCaution,
    bad = colors.error,
    target = colors.primary,
    active = colors.tertiary,
    panelShape = RoundedCornerShape(20.dp),
    controlShape = RoundedCornerShape(12.dp),
    selectedShape = CircleShape,
    padShape = RoundedCornerShape(28.dp),
    readingFont = FontFamily.Default,
)

/** The look in use. Set by [RemoteTheme]. */
val LocalLook = staticCompositionLocalOf { desktopLook }

/** Changes to the other look. */
val LocalChangeStyle = staticCompositionLocalOf<() -> Unit> { {} }

/** The look in use. */
val look: Look
    @Composable @ReadOnlyComposable
    get() = LocalLook.current
