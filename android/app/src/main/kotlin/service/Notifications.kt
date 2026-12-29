/*
 * Purpose: The notification channels, what the two ongoing notifications share, and
 * the ones for the desktop's alerts.
 *
 * The ongoing ones ask Android to show them as a "Live Update", which keeps them at the top
 * of the lock screen with a chip in the status bar. Android may refuse, or the
 * user may switch it off. The notification is then shown in the ordinary way.
 */
package org.astrometrics.remote.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.compose.ui.graphics.toArgb
import androidx.core.app.NotificationCompat
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopAlert
import org.astrometrics.remote.ui.MainActivity
import org.astrometrics.remote.ui.Palette

private const val STATUS_CHANNEL_ID = "telescope_status"
private const val WAITING_CHANNEL_ID = "telescope_waiting"
private const val ALERT_CHANNEL_ID = "alerts"
private const val NOTICE_CHANNEL_ID = "notices"

/** The number Android knows the alerts by. Each also has its own id. */
private const val ALERT_NOTIFICATION_ID = 3

/** Pause, buzz, pause, buzz, in milliseconds: long enough to be felt in a pocket. */
private val alertBuzz = longArrayOf(0, 500, 250, 500)

/** The channel of earlier versions. Android hides its silent notifications on the lock screen. */
private const val OLD_CHANNEL_ID = "telescope_connection"

/**
 * Creates the notification channels. Calling it again does nothing.
 *
 * Android leaves channels of low importance off the lock screen, because it
 * counts them as silent. So the status channel has the default importance, with
 * its sound and vibration switched off. The waiting channel has low importance:
 * it is for the notification Android demands while there is nothing to show.
 *
 * The desktop's alerts have two channels of their own. The one buzzes without a sound, and is
 * the only one that does. The other is silent.
 */
fun createNotificationChannels(context: Context) {
    val statusChannel = NotificationChannel(
        STATUS_CHANNEL_ID,
        context.getString(R.string.status_channel_name),
        NotificationManager.IMPORTANCE_DEFAULT,
    ).apply {
        setSound(null, null)
        enableVibration(false)
    }
    val waitingChannel = NotificationChannel(
        WAITING_CHANNEL_ID,
        context.getString(R.string.waiting_channel_name),
        NotificationManager.IMPORTANCE_LOW,
    )
    val alertChannel = NotificationChannel(
        ALERT_CHANNEL_ID,
        context.getString(R.string.alert_channel_name),
        NotificationManager.IMPORTANCE_HIGH,
    ).apply {
        setSound(null, null)
        enableVibration(true)
        vibrationPattern = alertBuzz
    }
    val noticeChannel = NotificationChannel(
        NOTICE_CHANNEL_ID,
        context.getString(R.string.notice_channel_name),
        NotificationManager.IMPORTANCE_DEFAULT,
    ).apply {
        setSound(null, null)
        enableVibration(false)
    }
    val manager = context.getSystemService(NotificationManager::class.java)
    manager.createNotificationChannels(listOf(statusChannel, waitingChannel, alertChannel, noticeChannel))
    manager.deleteNotificationChannel(OLD_CHANNEL_ID)
}

/** Opens the app, as every notification does when tapped. */
private fun openAppIntent(context: Context): PendingIntent = PendingIntent.getActivity(
    context,
    0,
    Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
    PendingIntent.FLAG_IMMUTABLE,
)

/** Shows one of the desktop's alerts, in the desktop's words. */
fun Context.showAlert(alert: DesktopAlert, isBuzzing: Boolean) {
    val notification = NotificationCompat.Builder(this, if (isBuzzing) ALERT_CHANNEL_ID else NOTICE_CHANNEL_ID)
        .setSmallIcon(R.drawable.ic_alert)
        .setColor(Palette.stateBad.toArgb())
        .setContentTitle(alert.message)
        .setStyle(NotificationCompat.BigTextStyle())
        .setContentIntent(openAppIntent(this))
        .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
        .setCategory(NotificationCompat.CATEGORY_ERROR)
        .build()
    getSystemService(NotificationManager::class.java).notify(alert.id, ALERT_NOTIFICATION_ID, notification)
}

/** Takes the notification of an alert away. */
fun Context.withdrawAlert(id: String) {
    getSystemService(NotificationManager::class.java).cancel(id, ALERT_NOTIFICATION_ID)
}

/**
 * The start of an ongoing notification: without sound, and opening the app when tapped.
 *
 * @param isWorthShowing True to show it on the lock screen and ask for a Live
 *   Update; nothing in it is private. False leaves one small line in the
 *   notification drawer, which Android demands of an app that keeps listening.
 */
fun ongoingNotification(context: Context, isWorthShowing: Boolean): NotificationCompat.Builder {
    return NotificationCompat.Builder(context, if (isWorthShowing) STATUS_CHANNEL_ID else WAITING_CHANNEL_ID)
        .setSmallIcon(R.drawable.ic_notification)
        // Android uses this for the accents it lets an app choose, such as the small icon.
        .setColor(Palette.accentBlue.toArgb())
        .setContentIntent(openAppIntent(context))
        .setOngoing(true)
        .setOnlyAlertOnce(true)
        .setVisibility(
            if (isWorthShowing) NotificationCompat.VISIBILITY_PUBLIC else NotificationCompat.VISIBILITY_SECRET,
        )
        .setRequestPromotedOngoing(isWorthShowing)
        .setCategory(NotificationCompat.CATEGORY_SERVICE)
        .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
}

/** Replaces a notification. Does nothing when the user has refused notifications. */
fun Context.postNotification(id: Int, notification: Notification) {
    getSystemService(NotificationManager::class.java).notify(id, notification)
}
