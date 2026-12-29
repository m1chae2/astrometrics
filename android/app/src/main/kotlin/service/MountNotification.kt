// Purpose: Build the ongoing telescope notification with its Stop button.
package org.astrometrics.remote.service

import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.astrometrics.remote.R
import org.astrometrics.remote.ui.MainActivity

/** The number Android knows this notification by. */
const val MOUNT_NOTIFICATION_ID = 1

/**
 * Everything that can be seen in the telescope notification. Two equal values
 * look the same, so the notification is only sent again when this changes.
 */
data class MountContent(val title: String, val wording: StatusWording)

/** True for a change that must not wait: the link was lost, or a move has ended. */
fun isUrgentChange(old: MountContent, new: MountContent): Boolean =
    new.wording == StatusWording.RETRYING || old.wording == StatusWording.MOVING

/** Builds the notification for the telescope. Stop works from the lock screen without unlocking. */
fun buildMountNotification(context: Context, content: MountContent): Notification =
    ongoingNotification(context, content.wording.isTelescopeConnected)
        .setContentTitle(content.title)
        .setContentText(styledText(mountStateParts(content.wording, contextWords(context))))
        .setShortCriticalText(context.getString(content.wording.chipResource))
        .setShowWhen(false)
        .addAction(0, stopLabel(context), serviceAction(context, MountService.ACTION_STOP))
        .build()

/** A notification button's message to the service. It names the service class, so no other app can get it. */
private fun serviceAction(context: Context, action: String): PendingIntent =
    PendingIntent.getService(
        context,
        0,
        Intent(context, MountService::class.java).setAction(action),
        PendingIntent.FLAG_IMMUTABLE,
    )
