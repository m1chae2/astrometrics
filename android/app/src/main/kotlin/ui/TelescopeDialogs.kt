// Purpose: The dialogs that change the saved connections: the INDI server form and the delete question.
package org.astrometrics.remote.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import org.astrometrics.remote.R
import org.astrometrics.remote.telescopes.SavedTelescope
import org.astrometrics.remote.telescopes.TelescopeList

/** Which dialog is open. */
enum class ConnectionDialog { ADD, EDIT, DELETE }

/**
 * Shows the open dialog.
 *
 * @param entry The entry to edit or delete, or null for a new one.
 * @param onAdd Called with a new INDI server.
 */
@Composable
fun TelescopeDialogs(
    dialog: ConnectionDialog,
    entry: SavedTelescope?,
    onAdd: (SavedTelescope) -> Unit,
    onChange: ((TelescopeList) -> TelescopeList) -> Unit,
    onClose: () -> Unit,
) {
    when {
        dialog == ConnectionDialog.ADD -> TelescopeForm(
            existing = null,
            onSave = {
                onClose()
                onAdd(it)
            },
            onDismiss = onClose,
        )

        // The entry is gone, so there is nothing to ask.
        entry == null -> Unit

        dialog == ConnectionDialog.EDIT -> TelescopeForm(
            existing = entry,
            onSave = { changed ->
                onClose()
                onChange { it.save(changed) }
            },
            onDismiss = onClose,
        )

        else -> ConfirmDialog(
            title = stringResource(R.string.delete_title),
            message = stringResource(R.string.delete_message, entry.name),
            confirmLabel = stringResource(R.string.delete),
            onConfirm = {
                onClose()
                onChange { it.delete(entry.id) }
            },
            onDismiss = onClose,
        )
    }
}
