// Purpose: The desktop's panel: a filled box with an edge, a bold title and a thin line under it.
package org.astrometrics.remote.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics

/**
 * A panel with its content stacked inside.
 *
 * @param title The heading, or null for a panel without one.
 */
@Composable
fun Panel(title: String?, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier = modifier,
        shape = look.panelShape,
        color = look.panel,
        border = BorderStroke(Size.border, look.panelEdge),
    ) {
        Column(Modifier.padding(Space.two), verticalArrangement = Arrangement.spacedBy(Space.two)) {
            if (title != null) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.one)) {
                    Text(
                        text = title,
                        style = MaterialTheme.typography.titleMedium,
                        color = look.textStrong,
                        modifier = Modifier.semantics { heading() },
                    )
                    HorizontalDivider(Modifier.fillMaxWidth(), Size.border, look.panelEdge)
                }
            }
            content()
        }
    }
}

/** A panel that only says something and, if wanted, offers one button. */
@Composable
fun MessageCard(message: String, buttonLabel: String? = null, onClick: () -> Unit = {}) {
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Text(message)
        if (buttonLabel != null) SecondaryButton(buttonLabel, onClick)
    }
}
