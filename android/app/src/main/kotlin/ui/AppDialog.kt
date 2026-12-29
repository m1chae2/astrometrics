// Purpose: Dialogs in the desktop's style, and the yes-or-no question.
package org.astrometrics.remote.ui

import androidx.compose.foundation.border
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.Dp
import org.astrometrics.remote.R

/** A dialog with the desktop's fill, edge and corners. */
@Composable
fun AppDialog(
    title: String,
    onDismiss: () -> Unit,
    confirmButton: @Composable () -> Unit,
    dismissButton: (@Composable () -> Unit)? = null,
    content: @Composable () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.border(Size.border, look.menuEdge, look.panelShape),
        shape = look.panelShape,
        containerColor = look.menu,
        titleContentColor = look.textStrong,
        textContentColor = look.text,
        // No tint for height: the desktop's dialogs are one flat color.
        tonalElevation = Dp.Hairline,
        title = { Text(title) },
        text = content,
        confirmButton = confirmButton,
        dismissButton = dismissButton,
    )
}

/** A question with a confirm button and a cancel button. */
@Composable
fun ConfirmDialog(
    title: String,
    message: String,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    AppDialog(
        title = title,
        onDismiss = onDismiss,
        confirmButton = { PrimaryButton(confirmLabel, onConfirm) },
        dismissButton = { SecondaryButton(stringResource(R.string.cancel), onDismiss) },
    ) {
        Text(message)
    }
}
