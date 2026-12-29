// Purpose: The desktop's running jobs, each with a progress bar or its status.
package org.astrometrics.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.progressSemantics
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopJob
import org.astrometrics.remote.service.jobTitle
import org.astrometrics.remote.service.readable

/** The panel listing the running jobs. */
@Composable
fun JobsPanel(jobs: List<DesktopJob>, isOld: Boolean) {
    Panel(title = null, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.one), verticalArrangement = Arrangement.spacedBy(Space.three)) {
            for (job in jobs) JobRow(job, isOld)
        }
    }
}

/** One job: its name and percentage, or else its status, then a progress bar. */
@Composable
fun JobRow(job: DesktopJob, isOld: Boolean) {
    val percent = job.progressPercent
    val textColor = if (isOld) look.textDim else look.text
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.two)) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(Space.two),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(jobTitle(job), Modifier.weight(1f), color = textColor, fontWeight = FontWeight.SemiBold)
            if (percent != null) {
                Text(stringResource(R.string.percent, percent), color = textColor, style = readingStyle)
            } else {
                Text(readable(job.status), color = look.textDim)
            }
        }
        if (percent != null) ProgressBar(percent, if (isOld) look.textDim else look.accent)
    }
}

/** The progress bar: Material 3's own, or the desktop's sunken track with a blue fill. */
@Composable
fun ProgressBar(percent: Int, fill: Color) {
    val done = percent / 100f
    if (look.style == AppStyle.MATERIAL) {
        LinearProgressIndicator(progress = { done }, modifier = Modifier.fillMaxWidth(), color = fill)
        return
    }
    Box(
        Modifier
            .fillMaxWidth()
            .height(Size.progressBar)
            .progressSemantics(done)
            .clip(Radius.sm)
            .background(Palette.surfaceInsetStrong)
            .border(Size.border, look.panelEdge, Radius.sm),
    ) {
        Box(Modifier.fillMaxWidth(done).fillMaxHeight().background(fill))
    }
}
