// Purpose: The small line at the top of each screen: a dot, a name and a menu.
package org.astrometrics.remote.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import org.astrometrics.remote.R

/** One line of a menu. */
class MenuEntry(val label: String, val onClick: () -> Unit)

/**
 * The line. It is always one line high, so what is below never moves.
 *
 * @param dotColor Only supports the words in [spoken]; it says how the link is doing.
 * @param spoken What a screen reader says for the name, with the state of the link.
 * @param menu What the three dots offer, before the choice of the other look.
 */
@Composable
fun TopLine(name: String, dotColor: Color, spoken: String, menu: List<MenuEntry>) {
    Row(Modifier.fillMaxWidth().heightIn(min = Size.topLine), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) { Name(name, dotColor, spoken) }
        val styleLabel = when (look.style) {
            AppStyle.DESKTOP -> R.string.use_material_style
            AppStyle.MATERIAL -> R.string.use_desktop_style
        }
        MoreMenu(menu + MenuEntry(stringResource(styleLabel), LocalChangeStyle.current))
    }
}

/** The three dots, and the menu they open. The button reaches past the slim line, so that it is still easy to tap. */
@Composable
fun MoreMenu(entries: List<MenuEntry>) {
    var isOpen by remember { mutableStateOf(false) }
    Box(Modifier.height(Size.topLine), contentAlignment = Alignment.Center) {
        IconButton(onClick = { isOpen = true }, Modifier.requiredSize(Size.touchTarget)) {
            Icon(painterResource(R.drawable.ic_more), stringResource(R.string.menu_more), tint = look.textDim)
        }
        DropdownMenu(expanded = isOpen, onDismissRequest = { isOpen = false }, containerColor = look.menu) {
            for (entry in entries) {
                DropdownMenuItem(
                    text = { Text(entry.label) },
                    onClick = {
                        isOpen = false
                        entry.onClick()
                    },
                )
            }
        }
    }
}

/** The dot and name. A screen reader reads them as one item, and says politely when they change. */
@Composable
private fun Name(name: String, dotColor: Color, spoken: String) {
    Row(
        modifier = Modifier
            .semantics(mergeDescendants = true) {
                contentDescription = spoken
                liveRegion = LiveRegionMode.Polite
            }
            .padding(horizontal = Space.two),
        horizontalArrangement = Arrangement.spacedBy(Space.two),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        StatusDot(dotColor)
        Text(
            text = name,
            style = MaterialTheme.typography.bodySmall,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.clearAndSetSemantics {},
        )
    }
}
