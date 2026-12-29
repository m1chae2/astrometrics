/*
 * Purpose: Keep watching the desktop app while the screen is away.
 *
 * This may run all night, so it holds no wake lock and no Wi-Fi lock. The phone
 * sleeps as usual, and the link is checked again when the screen comes on.
 */
package org.astrometrics.remote.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.os.Binder
import android.os.IBinder
import android.os.SystemClock
import android.util.Log
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.DesktopMonitor
import org.astrometrics.remote.desktop.DesktopNight
import org.astrometrics.remote.desktop.DesktopProcessing
import org.astrometrics.remote.desktop.MonitorStatus
import org.astrometrics.remote.desktop.WebSocketDesktopMonitor
import org.astrometrics.remote.telescopes.AppSettings
import org.astrometrics.remote.telescopes.ConnectionKind
import org.astrometrics.remote.telescopes.SavedTelescope

/** How long before its end a countdown is taken away, so that Android never counts below zero. */
private const val COUNTDOWN_MARGIN_MILLIS = 1_000L

/**
 * A foreground service that holds the one [DesktopMonitor] and the desktop's telescope.
 *
 * It runs only between Connect and Disconnect, and Android never restarts it.
 * Everything here runs on the main thread.
 */
class MonitorService : LifecycleService() {
    /** Hands the service to the screen of this same app. */
    inner class LocalBinder : Binder() {
        /** The running service. */
        val service: MonitorService get() = this@MonitorService
    }

    private val binder = LocalBinder()

    /** The desktop's telescope and its held arrow. */
    val controller = MountController(lifecycleScope)
    private var monitor: DesktopMonitor? = null
    private var sessionJob: Job? = null
    private var notificationPacer: NotificationPacer<MonitorContent>? = null
    private var alertNotices: AlertNotices? = null
    private lateinit var latestContent: MonitorContent
    private val hiding = NotificationHiding(
        leaveForeground = { ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE) },
        enterForeground = ::enterForeground,
        onRefused = { Log.w("MonitorService", "Android refused the foreground, so the notification stays.", it) },
    )
    private val screenWatcher: (Boolean) -> Unit = { hiding.setAppOnScreen(it) }
    private val statusState = MutableStateFlow(MonitorStatus())
    private val processingState = MutableStateFlow<DesktopProcessing?>(null)
    private val nightState = MutableStateFlow<DesktopNight?>(null)
    private val desktopState = MutableStateFlow<SavedTelescope?>(null)
    private val words = contextWords(this)

    /** What is known about the desktop. */
    val status: StateFlow<MonitorStatus> = statusState.asStateFlow()

    /** Tonight on that desktop, or null while none is connected. */
    val night: StateFlow<DesktopNight?> = nightState.asStateFlow()

    /** Image processing on that desktop, or null while none is connected. */
    val processing: StateFlow<DesktopProcessing?> = processingState.asStateFlow()

    /** The desktop being watched, or null when none is. */
    val desktop: StateFlow<SavedTelescope?> = desktopState.asStateFlow()

    private val screenOnReceiver = object : BroadcastReceiver() {
        /** Checks the link when the screen comes on, as it may have died during sleep. */
        override fun onReceive(context: Context, intent: Intent) = checkNow()
    }

    /** Prepares the notification channel and listens for the screen coming on. */
    override fun onCreate() {
        super.onCreate()
        createNotificationChannels(this)
        ContextCompat.registerReceiver(
            this,
            screenOnReceiver,
            IntentFilter(Intent.ACTION_SCREEN_ON),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        appScreen.watch(screenWatcher)
    }

    /** Gives the screen access to the service. */
    override fun onBind(intent: Intent): IBinder {
        super.onBind(intent)
        return binder
    }

    /** Ends any move when the screen lets go of the service. */
    override fun onUnbind(intent: Intent?): Boolean {
        controller.releaseHold()
        return super.onUnbind(intent)
    }

    /** Carries out Connect. */
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        when (intent?.action) {
            ACTION_CONNECT -> connect(intent)
            else -> if (desktopState.value == null) stopSelf()
        }
        return START_NOT_STICKY
    }

    /** Closes the link when Android ends the service. */
    override fun onDestroy() {
        unregisterReceiver(screenOnReceiver)
        appScreen.unwatch(screenWatcher)
        closeMonitor()
        desktopBridge.clear()
        super.onDestroy()
    }

    /** Connects again at once if the link may be dead. */
    fun checkNow() {
        monitor?.checkNow()
    }

    /** Closes the link, removes the notification and ends the service. */
    fun disconnect() {
        closeMonitor()
        desktopBridge.clear()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    /** Enters the foreground with the newest content. Android refuses this to an app it counts as away. */
    private fun enterForeground() {
        ServiceCompat.startForeground(
            this,
            MONITOR_NOTIFICATION_ID,
            buildMonitorNotification(this, latestContent),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
        )
        notificationPacer?.markShown(latestContent)
    }

    /** Becomes a foreground service and starts watching the desktop named in the message. */
    private fun connect(intent: Intent) {
        closeMonitor()
        val id = intent.getStringExtra(EXTRA_ID).orEmpty()
        val name = intent.getStringExtra(EXTRA_NAME).orEmpty()
        val host = intent.getStringExtra(EXTRA_HOST).orEmpty()
        val port = intent.getIntExtra(EXTRA_PORT, 0)
        val address = intent.getStringExtra(EXTRA_ADDRESS)
        val firstContent = MonitorContent(
            title = stateParts(getString(R.string.status_connecting), null, words),
            text = listOf(TextPart(getString(R.string.waiting_for_report))),
            spoken = getString(R.string.status_connecting),
        )
        // Android requires this call soon after startForegroundService.
        latestContent = firstContent
        enterForeground()
        desktopState.value = SavedTelescope(id, name, host, port, ConnectionKind.ASTROMETRICS, address)
        desktopBridge.disconnect = ::disconnect
        desktopBridge.isOn.value = true
        val pacer = NotificationPacer(
            scope = lifecycleScope,
            elapsedMillis = SystemClock::elapsedRealtime,
            shown = firstContent,
            isUrgent = ::isUrgentChange,
        ) {
            // While the notification is hidden, sending it would bring it back.
            if (hiding.mayPost) postNotification(MONITOR_NOTIFICATION_ID, buildMonitorNotification(this, it))
        }
        notificationPacer = pacer
        sessionJob = lifecycleScope.launch {
            // The key is read here, and not sent in the message, so that it stays inside the app.
            // With no key the desktop refuses, and the screen says what to do.
            val phoneKey = AppSettings(applicationContext).phoneKey(id).orEmpty()
            val newMonitor = WebSocketDesktopMonitor(
                host = host,
                port = port,
                phoneKey = phoneKey,
                // This clock keeps counting while the phone sleeps.
                elapsedMillis = SystemClock::elapsedRealtime,
                savedAddress = address,
            )
            monitor = newMonitor
            nightState.value = newMonitor.night
            processingState.value = newMonitor.processing
            controller.attach(newMonitor.mount)
            newMonitor.connect()
            val notices = AlertNotices(this@MonitorService, lifecycleScope)
            alertNotices = notices
            val exposureClock = ExposureClock()
            var countdownEnd: Job? = null
            newMonitor.status.collect { latest ->
                statusState.value = latest
                notices.update(latest)
                // The first status may still say disconnected, before the link has started.
                if (latest != MonitorStatus()) {
                    val camera = latest.message?.telescope?.cameraStatus
                    val exposureEnds = exposureClock.endsAt(camera, latest.heardAtMillis)
                    latestContent =
                        monitorContent(latest, words, exposureEnds, clockTime(this@MonitorService))
                    pacer.offer(latestContent)
                    // Takes the countdown away at its end, also when no newer report arrives.
                    countdownEnd?.cancel()
                    countdownEnd = latestContent.exposureEndsAtMillis?.let { end ->
                        launch {
                            delay(end - System.currentTimeMillis() - COUNTDOWN_MARGIN_MILLIS)
                            latestContent = latestContent.copy(exposureEndsAtMillis = null)
                            pacer.offer(latestContent)
                        }
                    }
                }
            }
        }
        // Only now, with everything in place, may the notification be hidden.
        hiding.sessionStarted()
    }

    /** Closes the link and forgets what was heard. */
    private fun closeMonitor() {
        hiding.sessionEnded()
        sessionJob?.cancel()
        sessionJob = null
        alertNotices?.close()
        alertNotices = null
        // Ends a held move first, while the link is still there to say so.
        controller.detach()
        notificationPacer?.cancel()
        notificationPacer = null
        // Detaching closed it.
        monitor = null
        nightState.value = null
        processingState.value = null
        desktopState.value = null
        statusState.value = MonitorStatus()
    }

    companion object {
        /** The message that starts watching. */
        const val ACTION_CONNECT = "org.astrometrics.remote.WATCH"

        private const val EXTRA_ID = "id"
        private const val EXTRA_NAME = "name"
        private const val EXTRA_HOST = "host"
        private const val EXTRA_PORT = "port"
        private const val EXTRA_ADDRESS = "address"

        /** Starts the service and connects. Call it only while the app is on screen. */
        fun startConnection(context: Context, desktop: SavedTelescope) {
            val intent = Intent(context, MonitorService::class.java)
                .setAction(ACTION_CONNECT)
                .putExtra(EXTRA_ID, desktop.id)
                .putExtra(EXTRA_NAME, desktop.name)
                .putExtra(EXTRA_HOST, desktop.host)
                .putExtra(EXTRA_PORT, desktop.port)
                .putExtra(EXTRA_ADDRESS, desktop.address)
            context.startForegroundService(intent)
        }
    }
}
