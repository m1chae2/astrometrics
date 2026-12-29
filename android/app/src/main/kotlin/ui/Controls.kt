// Purpose: The shared buttons, toggle and text field, so they look the same everywhere.
package org.astrometrics.remote.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign

/** The one button of the app. A disabled one is flat gray. */
@Composable
private fun AppButton(
    label: String,
    colors: ButtonColors,
    onClick: () -> Unit,
    modifier: Modifier,
    isEnabled: Boolean,
    padding: PaddingValues = ButtonDefaults.ContentPadding,
    disabledColors: ButtonColors = look.disabled,
    shape: Shape = look.controlShape,
) {
    Button(
        onClick = onClick,
        modifier = modifier,
        enabled = isEnabled,
        shape = shape,
        colors = ButtonDefaults.buttonColors(
            containerColor = colors.fill,
            contentColor = colors.content,
            disabledContainerColor = disabledColors.fill,
            disabledContentColor = disabledColors.content,
        ),
        border = BorderStroke(Size.border, if (isEnabled) colors.edge else disabledColors.edge),
        contentPadding = padding,
    ) {
        // Only a label of several words may take a second line: a single word is never broken.
        Text(label, textAlign = TextAlign.Center, softWrap = ' ' in label)
    }
}

/** The blue button for the main action. */
@Composable
fun PrimaryButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, isEnabled: Boolean = true) {
    AppButton(label, look.primary, onClick, modifier, isEnabled)
}

/** The gray button for other actions. */
@Composable
fun SecondaryButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, isEnabled: Boolean = true) {
    AppButton(label, look.neutral, onClick, modifier, isEnabled)
}

/**
 * One choice of a set, in the desktop's toggle style: blue when it is the one in
 * use, gray otherwise. Put the set inside a `selectableGroup`.
 *
 * @param spokenLabel What a screen reader says instead of [label], or null.
 */
@Composable
fun ToggleButton(
    label: String,
    isSelected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    spokenLabel: String? = null,
    isEnabled: Boolean = true,
) {
    AppButton(
        label = label,
        colors = if (isSelected) look.primary else look.neutral,
        shape = if (isSelected) look.selectedShape else look.controlShape,
        onClick = onClick,
        // A screen reader hears a radio button, and whether it is the chosen one.
        modifier = modifier.heightIn(min = Size.touchTarget).semantics {
            role = Role.RadioButton
            selected = isSelected
            spokenLabel?.let { contentDescription = it }
        },
        isEnabled = isEnabled,
        disabledColors = if (isSelected) look.primary.copy(edge = look.primary.fill) else look.disabled,
        // Narrow edges, so that a whole set fits on one line.
        padding = PaddingValues(horizontal = Space.three, vertical = Space.two),
    )
}

/**
 * One button of the desktop's mount panel. A selected one shows the state the
 * telescope is in, and keeps that look when it cannot be pressed.
 *
 * @param isDanger True for a button that ends something, which is red while it can be pressed.
 */
@Composable
fun StateButton(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    isSelected: Boolean = false,
    isEnabled: Boolean = true,
    isDanger: Boolean = false,
) {
    AppButton(
        label = label,
        colors = when {
            isDanger -> look.danger
            isSelected -> look.primary
            else -> look.neutral
        },
        shape = if (isSelected) look.selectedShape else look.controlShape,
        onClick = onClick,
        modifier = modifier.heightIn(min = Size.touchTarget).semantics { selected = isSelected },
        isEnabled = isEnabled,
        padding = PaddingValues(horizontal = Space.two, vertical = Space.one),
        disabledColors = if (isSelected) look.primary.copy(edge = look.primary.fill) else look.disabled,
    )
}

/**
 * The text field.
 *
 * @param hint A line under the field, or null.
 */
@Composable
fun AppTextField(
    value: String,
    onChange: (String) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    hint: String? = null,
    isError: Boolean = false,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        modifier = modifier,
        label = { Text(label) },
        supportingText = hint?.let { { Text(it) } },
        isError = isError,
        keyboardOptions = keyboardOptions,
        singleLine = true,
        shape = look.controlShape,
        colors = OutlinedTextFieldDefaults.colors(
            focusedContainerColor = look.field,
            unfocusedContainerColor = look.field,
            errorContainerColor = look.field,
            focusedBorderColor = look.accent,
            unfocusedBorderColor = look.fieldEdge,
            unfocusedLabelColor = look.textDim,
        ),
    )
}
