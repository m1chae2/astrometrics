// Purpose: Ask about a solar filter before a move that could bring the telescope across the Sun.
package org.astrometrics.remote.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import org.astrometrics.remote.R
import org.astrometrics.remote.mount.SunRisk
import org.astrometrics.remote.service.MountController

/** Shows the question while this mount's controller has one. */
@Composable
fun SunDialog(controller: MountController) {
    val question by controller.sunQuestion.collectAsStateWithLifecycle()
    val risk = question?.risk ?: return
    ConfirmDialog(
        title = stringResource(R.string.one_solar_filter_question),
        message = stringResource(
            when (risk) {
                SunRisk.NEAR -> R.string.sun_is_near
                SunRisk.MAYBE_UP -> R.string.sun_may_be_up
                SunRisk.UP, SunRisk.NONE -> R.string.sun_is_up
            },
        ),
        confirmLabel = stringResource(R.string.filter_is_on),
        onConfirm = controller::confirmSolarFilter,
        onDismiss = controller::dismissSunQuestion,
    )
}
