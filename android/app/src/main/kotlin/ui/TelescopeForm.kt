// Purpose: The form for adding or editing one INDI server. Desktops are only added by scanning their code.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import java.util.UUID
import org.astrometrics.remote.R
import org.astrometrics.remote.telescopes.ConnectionKind
import org.astrometrics.remote.telescopes.SavedTelescope
import org.astrometrics.remote.telescopes.isValidHost
import org.astrometrics.remote.telescopes.parsePort

/** Asks for an INDI server's name, host and port. A new one is saved and connected. The button works only when host and port are allowed. */
@Composable
fun TelescopeForm(existing: SavedTelescope?, onSave: (SavedTelescope) -> Unit, onDismiss: () -> Unit) {
    var name by rememberSaveable { mutableStateOf(existing?.name.orEmpty()) }
    var host by rememberSaveable { mutableStateOf(existing?.host.orEmpty()) }
    var portText by rememberSaveable {
        mutableStateOf((existing?.port ?: ConnectionKind.INDI.defaultPort).toString())
    }

    val trimmedHost = host.trim()
    val port = parsePort(portText)
    val isHostAllowed = isValidHost(trimmedHost)

    AppDialog(
        title = stringResource(if (existing == null) R.string.add_server else R.string.edit_server),
        onDismiss = onDismiss,
        content = {
            Column(
                Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(Space.two),
            ) {
                AppTextField(name, { name = it }, stringResource(R.string.field_name))
                AppTextField(
                    value = host,
                    onChange = { host = it },
                    label = stringResource(R.string.field_host),
                    // An empty field is not a mistake yet; the button just stays gray.
                    isError = host.isNotEmpty() && !isHostAllowed,
                    hint = if (host.isEmpty() || isHostAllowed) null else stringResource(R.string.error_host),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                )
                AppTextField(
                    value = portText,
                    onChange = { portText = it },
                    label = stringResource(R.string.field_port),
                    isError = port == null,
                    hint = if (port != null) null else stringResource(R.string.error_port),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                )
            }
        },
        confirmButton = {
            PrimaryButton(
                label = stringResource(if (existing == null) R.string.action_connect else R.string.save),
                isEnabled = isHostAllowed && port != null,
                onClick = {
                    if (port != null) {
                        onSave(
                            SavedTelescope(
                                id = existing?.id ?: UUID.randomUUID().toString(),
                                name = name.trim().ifEmpty { trimmedHost },
                                host = trimmedHost,
                                port = port,
                            ),
                        )
                    }
                },
            )
        },
        dismissButton = { SecondaryButton(stringResource(R.string.cancel), onDismiss) },
    )
}
