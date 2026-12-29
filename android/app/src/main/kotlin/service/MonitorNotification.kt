// Purpose: Build the ongoing desktop notification. It only tells: a button there is too easy to press by accident.
package org.astrometrics.remote.service

import android.app.Notification
import android.content.Context
import androidx.compose.ui.graphics.toArgb
import androidx.core.app.NotificationCompat
import androidx.core.graphics.drawable.IconCompat
import java.time.Duration
import java.time.Instant
import org.astrometrics.remote.R
import org.astrometrics.remote.ui.Palette

/** The number Android knows this notification by. */
const val MONITOR_NOTIFICATION_ID = 2

private const val FULL_PERCENT = 100

/** Builds the notification that shows this content. */
fun buildMonitorNotification(context: Context, content: MonitorContent): Notification {
    val text = styledText(content.text)
    // A notification has one style. The columns come first; a progress bar shows when there are none.
    val style = when {
        content.columns.isNotEmpty() -> columnStyle(content)
        content.progressPercent != null -> progressStyle(context, content.progressPercent)
        else -> NotificationCompat.BigTextStyle().bigText(text)
    }

    return ongoingNotification(context, content.isWorthShowing)
        // The "!" shape says "look" in the status bar, where Android gives the chip no color.
        .setSmallIcon(if (content.isAlert) R.drawable.ic_alert else R.drawable.ic_notification)
        .setContentTitle(styledText(content.title))
        .setContentText(text)
        // Screen readers may announce this when the notification appears.
        .setTicker(content.spoken)
        .setStyle(style)
        .setShortCriticalText(content.chip)
        // The time in the corner says when the values were last heard.
        .setShowWhen(content.heardAtMillis != null)
        .setWhen(content.heardAtMillis ?: 0)
        .build()
}

/**
 * The readings in columns, which Android spaces itself. While an exposure runs, the camera's
 * column is a timer that Android counts down. At its end the timer rests at 00:00.
 */
private fun columnStyle(content: MonitorContent): NotificationCompat.MetricStyle {
    val style = NotificationCompat.MetricStyle()
        // The chip keeps its own short text, not one of the columns.
        .setCriticalMetric(NotificationCompat.MetricStyle.METRIC_INDEX_NONE)
    content.columns.forEach { column ->
        val format = NotificationCompat.Metric.TimeDifference.FORMAT_CHRONOMETER
        val ends = content.exposureEndsAtMillis
        val value = when {
            !column.isTimer -> NotificationCompat.Metric.FixedText(column.value)
            ends != null -> NotificationCompat.Metric.TimeDifference.forTimer(Instant.ofEpochMilli(ends), format)
            else -> NotificationCompat.Metric.TimeDifference.forPausedTimer(Duration.ZERO, format)
        }
        val semanticStyle = column.tone?.let(::semanticStyle) ?: NotificationCompat.SEMANTIC_STYLE_UNSPECIFIED
        style.addMetric(NotificationCompat.Metric(value, column.label, semanticStyle))
    }
    return style
}

/**
 * A progress bar in the desktop's blue, with the app's mark riding on it.
 */
private fun progressStyle(context: Context, percent: Int): NotificationCompat.ProgressStyle {
    val segment = NotificationCompat.ProgressStyle.Segment(FULL_PERCENT)
        .setColor(Palette.accentBlue.toArgb())
    val tracker = IconCompat.createWithResource(context, R.drawable.ic_notification)
        .setTint(Palette.accentBlue.toArgb())
    return NotificationCompat.ProgressStyle()
        .addProgressSegment(segment)
        .setProgressTrackerIcon(tracker)
        .setProgress(percent)
}
