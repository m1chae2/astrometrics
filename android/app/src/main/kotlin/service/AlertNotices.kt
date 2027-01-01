/*
 * Purpose: Show the desktop's alerts as notifications.
 *
 * The desktop says what is wrong, and both show it. The phone decides only one thing itself: that
 * it cannot reach the desktop during a session ([ContactWatch]). An alert that
 * is new to the phone gets a notification, and one that has left the desktop's list loses it.
 * A stop of tracking that the phone already words from the telescope's report
 * ([knownStop]) gets none, so that it is not told twice.
 */
package org.astrometrics.remote.service

import android.content.Context
import android.os.PowerManager
import android.os.SystemClock
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopAlert
import org.astrometrics.remote.desktop.DesktopTelescope
import org.astrometrics.remote.desktop.MonitorLink
import org.astrometrics.remote.desktop.MonitorStatus

private const val GUIDING_LOST = "guiding_lost"
private const val CONTACT_LOST = "contact_lost"

/** How the id of the desktop's alert for a mount that stopped tracking begins. */
private const val TRACKING_ALERT_ID = "telescope_warning:tracking:"

/** The kinds that make the phone buzz. Any other is shown in silence. */
private val buzzingKinds = setOf(GUIDING_LOST, CONTACT_LOST)

/** The phone stays awake for this long after a picture or a guiding sample, which covers a move to the next target. */
private const val AWAKE_MILLIS = 10 * 60 * 1_000L

/**
 * What to do about the notifications after a report.
 *
 * @property told The ids of new alerts that the phone already tells in its own words.
 */
data class AlertChanges(
    val toShow: List<DesktopAlert>,
    val toWithdraw: List<String>,
    val told: List<String> = emptyList(),
)

/**
 * Compares the alerts shown with those of a report.
 *
 * @param shown The ids that have a notification.
 */
fun alertChanges(shown: Set<String>, status: MonitorStatus): AlertChanges {
    // While the desktop cannot be heard, or does not know, nothing is known to have begun or ended.
    val alerts = status.message?.alerts
    if (status.link != MonitorLink.CONNECTED || alerts == null) return AlertChanges(emptyList(), emptyList())
    val ids = alerts.map { it.id }.toSet()
    val isStopWorded = status.message?.telescope?.knownStop?.kind == TRACKING_ENDED
    val (told, fresh) = alerts.filter { it.id !in shown }
        .partition { isStopWorded && it.id.startsWith(TRACKING_ALERT_ID) }
    return AlertChanges(fresh, (shown - ids).toList(), told.map { it.id })
}

/** Whether an alert should make the phone buzz. */
fun isBuzzing(alert: DesktopAlert): Boolean = alert.kind in buzzingKinds

/** Whether something is going on that an alert may be about, so that the phone must not sleep through it. */
private fun isWorthWakingFor(telescope: DesktopTelescope): Boolean =
    telescope.guidingRmsArcsec != null || isTakingPicture(telescope.cameraStatus)

/**
 * The notifications of one connection. Use it from the main thread.
 *
 * A sleeping phone may leave a report unread for minutes. So the processor is kept awake while
 * pictures are taken. The screen stays off.
 */
class AlertNotices(private val context: Context, private val scope: CoroutineScope) {
    private val shown = mutableSetOf<String>()

    // Kept apart from the desktop's alerts, which stay as they are while it cannot be heard.
    private val contactWatch = ContactWatch()
    private val contactLost = DesktopAlert("contact", CONTACT_LOST, context.getString(R.string.contact_lost))
    private var isContactShown = false
    private var contactJob: Job? = null

    private val wakeLock = context.getSystemService(PowerManager::class.java)
        .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Astrometrics:alerts")
        .apply { setReferenceCounted(false) }

    /** Takes a report. */
    fun update(status: MonitorStatus) {
        val telescope = status.message?.telescope
        // Each time starts the ten minutes again. Then the phone may sleep.
        if (status.link == MonitorLink.CONNECTED && telescope != null &&
            (status.isSessionRunning || isWorthWakingFor(telescope))
        ) {
            wakeLock.acquire(AWAKE_MILLIS)
        }
        watchContact(status)
        val changes = alertChanges(shown, status)
        for (alert in changes.toShow) context.showAlert(alert, isBuzzing(alert))
        changes.toWithdraw.forEach(context::withdrawAlert)
        // One that the phone told itself is not shown later either.
        shown += changes.toShow.map { it.id } + changes.told
        shown -= changes.toWithdraw.toSet()
    }

    /** Tells when the desktop has been out of reach for too long, and takes that back once it is heard. */
    private fun watchContact(status: MonitorStatus) {
        val wasWaiting = contactWatch.millisUntilLost != null
        contactWatch.update(status, SystemClock.elapsedRealtime())
        val wait = contactWatch.millisUntilLost
        // The wait must not be slept through. Once it is over, the phone may sleep.
        if (wait != null && !wasWaiting) wakeLock.acquire(AWAKE_MILLIS)
        contactJob?.cancel()
        contactJob = wait?.let {
            scope.launch {
                delay(it)
                watchContact(status)
            }
        }
        if (contactWatch.isLost == isContactShown) return
        isContactShown = contactWatch.isLost
        if (isContactShown) context.showAlert(contactLost, isBuzzing(contactLost)) else context.withdrawAlert(contactLost.id)
    }

    /** Takes all of them away, when the connection ends. */
    fun close() {
        contactJob?.cancel()
        if (isContactShown) context.withdrawAlert(contactLost.id)
        isContactShown = false
        if (wakeLock.isHeld) wakeLock.release()
        shown.forEach(context::withdrawAlert)
        shown.clear()
    }
}
