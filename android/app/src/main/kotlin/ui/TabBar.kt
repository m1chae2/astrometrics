// Purpose: The two tabs, in a bar at the bottom or, when the phone is sideways, in a rail at the side.
package org.astrometrics.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.ShortNavigationBar
import androidx.compose.material3.ShortNavigationBarItem
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Size as LineSize
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role

// The frame already keeps clear of the system bars.
private val noInsets = WindowInsets(0, 0, 0, 0)

/** The bar at the bottom: one equal part for each tab. */
@Composable
fun TabBar(tabs: List<AppTab>, selected: AppTab, onChoose: (AppTab) -> Unit) {
    if (look.style == AppStyle.MATERIAL) {
        // The short bar leaves the panels above the arrows their room.
        ShortNavigationBar(windowInsets = noInsets) {
            for (tab in tabs) {
                ShortNavigationBarItem(
                    selected = tab == selected,
                    onClick = { onChoose(tab) },
                    icon = { Icon(painterResource(tab.iconResource), contentDescription = null) },
                    label = { Text(stringResource(tab.titleResource)) },
                )
            }
        }
        return
    }
    Column(Modifier.fillMaxWidth().background(look.panel)) {
        HorizontalDivider(Modifier.fillMaxWidth(), Size.border, look.panelEdge)
        Row(Modifier.fillMaxWidth().selectableGroup()) {
            for (tab in tabs) DesktopTab(tab, tab == selected, isInRail = false, Modifier.weight(1f)) { onChoose(tab) }
        }
    }
}

/** The rail at the side, with the tabs one below the other. */
@Composable
fun TabRail(tabs: List<AppTab>, selected: AppTab, onChoose: (AppTab) -> Unit) {
    if (look.style == AppStyle.MATERIAL) {
        NavigationRail(windowInsets = noInsets) {
            for (tab in tabs) {
                NavigationRailItem(
                    selected = tab == selected,
                    onClick = { onChoose(tab) },
                    icon = { Icon(painterResource(tab.iconResource), contentDescription = null) },
                    label = { Text(stringResource(tab.titleResource)) },
                )
            }
        }
        return
    }
    Row(Modifier.fillMaxHeight().background(look.panel)) {
        Column(Modifier.widthIn(min = Size.tabRail).width(IntrinsicSize.Max).selectableGroup()) {
            for (tab in tabs) DesktopTab(tab, tab == selected, isInRail = true, Modifier.fillMaxWidth()) { onChoose(tab) }
        }
        VerticalDivider(Modifier.fillMaxHeight(), Size.border, look.panelEdge)
    }
}

/** One tab in the desktop's look. The open one has a blue line at its outer edge. */
@Composable
private fun DesktopTab(tab: AppTab, isSelected: Boolean, isInRail: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val accent = look.accent
    Row(
        modifier = modifier
            // A screen reader hears the word, "tab", and whether it is the open one.
            .selectable(selected = isSelected, role = Role.Tab, onClick = onClick)
            .drawBehind {
                if (isSelected) {
                    val edge = Size.selectedEdge.toPx()
                    drawRect(accent, size = if (isInRail) LineSize(edge, size.height) else LineSize(size.width, edge))
                }
            }
            .heightIn(min = Size.tabBar)
            .padding(horizontal = if (isInRail) Space.three else Space.one),
        // Below each other the icons stand in one line, beside each other each tab is centered.
        horizontalArrangement = Arrangement.spacedBy(Space.two, if (isInRail) Alignment.Start else Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val color = if (isSelected) look.textStrong else look.textDim
        Icon(painterResource(tab.iconResource), contentDescription = null, Modifier.size(Size.tabIcon), tint = color)
        Text(
            text = stringResource(tab.titleResource),
            color = color,
            style = MaterialTheme.typography.labelLarge,
        )
    }
}
