// Purpose: The newest picture, small on the Tonight screen and, after a tap, as large as the phone.
package org.astrometrics.remote.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import kotlinx.coroutines.delay
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.LastImage
import org.astrometrics.remote.desktop.NightPlan
import org.astrometrics.remote.service.Words
import org.astrometrics.remote.service.imageAge
import org.astrometrics.remote.service.isImageLate

private const val AGE_STEP_MILLIS = 1_000L

// Square, as most cameras' pictures are, so that nothing below moves when another camera is used.
private const val PREVIEW_SHAPE = 1f

/**
 * The picture with its target, filter, exposure and age. The age turns yellow when a newer one is overdue.
 *
 * @param isFilling True to take all the room there is, with the whole picture in it.
 */
@Composable
fun LastImagePanel(image: LastImage, plan: NightPlan?, words: Words, isFilling: Boolean = false) {
    var isOpen by rememberSaveable { mutableStateOf(false) }
    val picture by rememberPicture(image.picture)
    Panel(title = null, modifier = if (isFilling) Modifier.fillMaxSize() else Modifier.fillMaxWidth()) {
        Row(Modifier.padding(horizontal = Space.one), Arrangement.spacedBy(Space.two)) {
            Text(
                stringResource(R.string.label_last_image),
                Modifier.alignByBaseline(),
                color = look.textDim,
                style = MaterialTheme.typography.labelMedium,
            )
            Text(
                listOfNotNull(
                    image.targetName,
                    image.filterName,
                    image.exposureSeconds?.let { stringResource(R.string.exposure_seconds, it) },
                ).joinToString("  "),
                Modifier.weight(1f).alignByBaseline(),
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            ImageAge(image, plan, words, Modifier.alignByBaseline())
        }
        val shown = picture ?: return@Panel
        Image(
            shown,
            contentDescription = stringResource(R.string.last_image_description, image.targetName.orEmpty()),
            modifier = Modifier
                .fillMaxWidth()
                .then(if (isFilling) Modifier.weight(1f) else Modifier.aspectRatio(PREVIEW_SHAPE))
                .clip(look.controlShape)
                .clickable(onClickLabel = stringResource(R.string.open_image)) { isOpen = true },
            contentScale = ContentScale.Fit,
        )
    }
    val large = picture
    if (isOpen && large != null) {
        FullPicture(large, stringResource(R.string.label_last_image), onClose = { isOpen = false })
    }
}

/** Keeps the picture's place in a large window, until there is one. */
@Composable
fun NoImagePanel() {
    Panel(title = null, modifier = Modifier.fillMaxSize()) {
        Row(Modifier.padding(horizontal = Space.one), Arrangement.spacedBy(Space.two)) {
            val label = MaterialTheme.typography.labelMedium
            Text(stringResource(R.string.label_last_image), Modifier.alignByBaseline(), color = look.textDim, style = label)
            Text(stringResource(R.string.unknown_value), Modifier.alignByBaseline(), color = look.textDim)
        }
    }
}

/** How old the picture is. On its own, so that each second redraws only this text. */
@Composable
private fun ImageAge(image: LastImage, plan: NightPlan?, words: Words, modifier: Modifier) {
    val now by produceState(System.currentTimeMillis(), image) {
        while (true) {
            value = System.currentTimeMillis()
            delay(AGE_STEP_MILLIS)
        }
    }
    val age = imageAge(image, now, words) ?: return
    Text(
        age,
        modifier,
        color = if (isImageLate(image, plan, now)) look.caution else look.textDim,
        style = MaterialTheme.typography.bodyMedium,
    )
}
