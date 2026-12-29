// Purpose: The menu to choose a target of the library: a search field, groups, two orders and the list.
package org.astrometrics.remote.ui

import android.text.format.DateFormat
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import java.util.Date
import java.util.TimeZone
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.LibraryTarget
import org.astrometrics.remote.service.TargetGroup
import org.astrometrics.remote.service.listedTargets

private val utc = TimeZone.getTimeZone("UTC")

/** How strongly the chosen target's row is filled. */
private const val CHOSEN_FILL = 0.18f

/** The menu, as large as the phone, so that much of the list is in view. */
@Composable
fun TargetMenu(targets: List<LibraryTarget>, chosenId: String?, onChoose: (String) -> Unit, onClose: () -> Unit) {
    var search by rememberSaveable { mutableStateOf("") }
    var group by rememberSaveable { mutableStateOf(TargetGroup.ALL) }
    var isNewestFirst by rememberSaveable { mutableStateOf(true) }
    val listed = remember(targets, group, search, isNewestFirst) {
        listedTargets(targets, group, search, isNewestFirst)
    }
    Dialog(onClose, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Surface(Modifier.fillMaxSize()) {
            Column(
                Modifier.safeDrawingPadding().padding(Space.two),
                verticalArrangement = Arrangement.spacedBy(Space.two),
            ) {
                Row(
                    horizontalArrangement = Arrangement.spacedBy(Space.two),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        stringResource(R.string.choose_a_target),
                        Modifier.weight(1f).padding(horizontal = Space.one),
                        style = MaterialTheme.typography.titleLarge,
                        maxLines = 1,
                    )
                    Row(Modifier.selectableGroup(), Arrangement.spacedBy(Space.two)) {
                        ToggleButton(stringResource(R.string.sort_newest), isNewestFirst, { isNewestFirst = true })
                        ToggleButton(stringResource(R.string.sort_name), !isNewestFirst, { isNewestFirst = false })
                    }
                    SecondaryButton(stringResource(R.string.close), onClose, Modifier.heightIn(min = Size.touchTarget))
                }
                AppTextField(search, { search = it }, stringResource(R.string.search), Modifier.fillMaxWidth())
                // A search looks everywhere, so the groups would say nothing.
                if (search.isBlank()) Groups(targets, group) { group = it }
                TargetList(listed, chosenId, Modifier.weight(1f), onChoose)
            }
        }
    }
}

/** The groups that hold something, each with how many. */
@Composable
private fun Groups(targets: List<LibraryTarget>, chosen: TargetGroup, onChoose: (TargetGroup) -> Unit) {
    EvenRows(Modifier.fillMaxWidth().selectableGroup(), gap = Space.two) {
        for (group in TargetGroup.entries) {
            val count = targets.count(group::holds)
            if (count == 0 && group != TargetGroup.ALL) continue
            ToggleButton(
                label = stringResource(R.string.group_count, stringResource(group.titleResource), count),
                isSelected = group == chosen,
                onClick = { onChoose(group) },
            )
        }
    }
}

/** The list. It goes back to the top when what it lists changes. */
@Composable
private fun TargetList(targets: List<LibraryTarget>, chosenId: String?, modifier: Modifier, onChoose: (String) -> Unit) {
    val position = rememberLazyListState()
    LaunchedEffect(targets) { position.scrollToItem(0) }
    if (targets.isEmpty()) {
        Text(stringResource(R.string.no_targets), modifier.padding(Space.two), color = look.textDim)
        return
    }
    LazyColumn(modifier.fillMaxWidth().selectableGroup(), position) {
        items(targets, key = { it.id }) { TargetRow(it, it.id == chosenId) { onChoose(it.id) } }
    }
}

/** One target with the day it was last imaged. The chosen one has a blue edge, as on the desktop. */
@Composable
private fun TargetRow(target: LibraryTarget, isChosen: Boolean, onClick: () -> Unit) {
    val fill = if (isChosen) look.accent.copy(alpha = CHOSEN_FILL) else Color.Transparent
    Row(
        Modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min)
            .clip(look.controlShape)
            .background(fill)
            .selectable(selected = isChosen, role = Role.RadioButton, onClick = onClick),
    ) {
        Box(
            Modifier
                .width(Size.selectedEdge)
                .fillMaxHeight()
                .background(if (isChosen) look.accent else Color.Transparent),
        )
        Column(
            Modifier.heightIn(min = Size.touchTarget).padding(horizontal = Space.three, vertical = Space.one),
            verticalArrangement = Arrangement.Center,
        ) {
            Text(
                target.id,
                color = look.textStrong,
                fontWeight = if (isChosen) FontWeight.Bold else FontWeight.Normal,
                style = MaterialTheme.typography.bodyLarge,
            )
            target.imagedAtMillis?.let {
                // In UTC, as on the desktop, so that both name the same day.
                val format = DateFormat.getMediumDateFormat(LocalContext.current).apply { timeZone = utc }
                val day = format.format(Date(it))
                Text(
                    stringResource(R.string.imaged_on, day),
                    color = look.textDim,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}
