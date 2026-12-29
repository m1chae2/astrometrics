// Purpose: The screen while nothing is connected: the saved connections, and the two ways to add one.
package org.astrometrics.remote.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import org.astrometrics.remote.R
import org.astrometrics.remote.telescopes.ConnectionKind
import org.astrometrics.remote.telescopes.SavedTelescope

/** Everything the user can do while nothing is connected. Comparable, so that a new report does not redraw the buttons. */
data class ConnectActions(
    val connect: (SavedTelescope) -> Unit,
    val edit: (SavedTelescope) -> Unit,
    val delete: (SavedTelescope) -> Unit,
    val addServer: () -> Unit,
    val scanCode: () -> Unit,
)

/**
 * The saved connections, where one tap connects, and below them the two ways to add one.
 *
 * @param awaitedId The desktop that is connected by itself once it answers, or null.
 */
@Composable
fun ConnectScreen(
    entries: List<SavedTelescope>,
    awaitedId: String?,
    isLocalNetworkRefused: Boolean,
    actions: ConnectActions,
) {
    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(Space.two),
    ) {
        if (isLocalNetworkRefused) LocalNetworkRefusedCard()
        if (entries.isNotEmpty()) {
            Panel(title = stringResource(R.string.connect_to), modifier = Modifier.fillMaxWidth()) {
                for (entry in entries) SavedRow(entry, entry.id == awaitedId, actions)
            }
        }
        Panel(title = stringResource(R.string.add_connection), modifier = Modifier.fillMaxWidth()) {
            Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(Space.two)) {
                Choice(R.string.kind_server, R.string.add_server_hint, actions.addServer)
                Choice(R.string.kind_desktop, R.string.add_desktop_hint, actions.scanCode)
            }
        }
    }
}

/** One saved connection. A desktop has no Edit: scanning its code again changes it. */
@Composable
private fun SavedRow(entry: SavedTelescope, isAwaited: Boolean, actions: ConnectActions) {
    val isServer = entry.kind == ConnectionKind.INDI
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(
            modifier = Modifier
                .weight(1f)
                .clip(look.controlShape)
                .clickable(
                    onClickLabel = stringResource(R.string.action_connect),
                    role = Role.Button,
                    onClick = { actions.connect(entry) },
                )
                .heightIn(min = Size.touchTarget)
                .padding(horizontal = Space.two, vertical = Space.one),
            verticalArrangement = Arrangement.Center,
        ) {
            Text(entry.name, fontWeight = FontWeight.SemiBold)
            Text(
                text = when {
                    isServer -> stringResource(R.string.saved_server, entry.host, entry.port)
                    isAwaited -> stringResource(R.string.saved_looking)
                    else -> stringResource(R.string.saved_desktop, entry.host)
                },
                color = look.textDim,
                style = MaterialTheme.typography.bodySmall,
            )
        }
        MoreMenu(
            listOfNotNull(
                MenuEntry(stringResource(R.string.edit), { actions.edit(entry) }).takeIf { isServer },
                MenuEntry(stringResource(R.string.delete), { actions.delete(entry) }),
            ),
        )
    }
}

/** One of the two ways to add a connection: what it is, and what it takes. */
@Composable
private fun RowScope.Choice(titleResource: Int, hintResource: Int, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        modifier = Modifier.weight(1f).fillMaxHeight(),
        shape = look.controlShape,
        color = look.primary.fill,
        contentColor = look.primary.content,
        border = BorderStroke(Size.border, look.primary.edge),
    ) {
        Column(Modifier.padding(Space.three), verticalArrangement = Arrangement.spacedBy(Space.one)) {
            Text(stringResource(titleResource), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(hintResource), style = MaterialTheme.typography.bodySmall)
        }
    }
}
