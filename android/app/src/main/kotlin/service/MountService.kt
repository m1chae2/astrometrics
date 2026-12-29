// Purpose: Own the telescope connection, so that it lives on while the screen is away.
package org.astrometrics.remote.service

import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Binder
import android.os.IBinder
import android.os.SystemClock
import android.util.Log
import androidx.core.app.ServiceCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import java.time.ZoneId
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.astrometrics.remote.R
import org.astrometrics.remote.mount.sunRisk
import org.astrometrics.remote.telescopes.ConnectionKind
import org.astrometrics.remote.telescopes.SavedTelescope

/**
 * A foreground service that holds the connection to a saved telescope.
 *
 * It runs only between Connect and Disconnect. Android never restarts it, so
 * nothing reconnects or moves by itself. Everything here runs on the main thread.
 */
class MountService : LifecycleService() {
    /** Hands the service to the screen of this same app. */
    inner class LocalBinder : Binder() {
        /** The running service. */
        val service: MountService get() = this@MountService
    }

    private val binder = LocalBinder()

    /** The telescope connection and its held arrow. */
    val controller = MountController(lifecycleScope) { status, isParking ->
        sunRisk(status, isParking, System.currentTimeMillis(), ZoneId.systemDefault())
    }
    private var desktopJob: Job? = null
    private var notificationPacer: NotificationPacer<MountContent>? = null
    private lateinit var latestContent: MountContent
    private val hiding = NotificationHiding(
        leaveForeground = { ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE) },
        enterForeground = ::enterForeground,
        onRefused = { Log.w("MountService", "Android refused the foreground, so the notification stays.", it) },
    )
    private val screenWatcher: (Boolean) -> Unit = { hiding.setAppOnScreen(it) }
    private var wifiLock: WifiManager.WifiLock? = null
    private val telescopeNameState = MutableStateFlow<String?>(null)

    /** The name of the telescope in use, or null when not connected to any. */
    val telescopeName: StateFlow<String?> = telescopeNameState.asStateFlow()

    /** Prepares the notification channel. */
    override fun onCreate() {
        super.onCreate()
        createNotificationChannels(this)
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

    /** Carries out Connect or Stop. */
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        when (intent?.action) {
            ACTION_CONNECT -> connect(intent)
            ACTION_STOP -> if (controller.isAttached) controller.stopEverything() else stopSelf()
            else -> if (!controller.isAttached) stopSelf()
        }
        return START_NOT_STICKY
    }

    /** Closes the connection when Android ends the service. */
    override fun onDestroy() {
        appScreen.unwatch(screenWatcher)
        closeConnection()
        super.onDestroy()
    }

    /** Closes the connection, removes the notification and ends the service. */
    fun disconnect() {
        closeConnection()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    /** Enters the foreground with the newest content. Android refuses this to an app it counts as away. */
    private fun enterForeground() {
        ServiceCompat.startForeground(
            this,
            MOUNT_NOTIFICATION_ID,
            buildMountNotification(this, latestContent),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
        )
        notificationPacer?.markShown(latestContent)
    }

    /** Becomes a foreground service and opens a connection to the telescope named in the message. */
    private fun connect(intent: Intent) {
        closeConnection()
        val name = intent.getStringExtra(EXTRA_NAME).orEmpty()
        val host = intent.getStringExtra(EXTRA_HOST).orEmpty()
        val port = intent.getIntExtra(EXTRA_PORT, 0)
        val kind = ConnectionKind.entries.firstOrNull { it.name == intent.getStringExtra(EXTRA_KIND) }
        // An entry saved without a name is named after its address, which stays off the lock screen.
        val title = if (name == host) getString(R.string.kind_telescope) else name
        val firstContent = MountContent(title, StatusWording.CONNECTING)
        // Android requires this call soon after startForegroundService, even if nothing else follows.
        latestContent = firstContent
        enterForeground()
        val newConnection = kind?.let { createMountConnection(it, host, port, intent.getStringExtra(EXTRA_ADDRESS)) }
        if (host.isEmpty() || newConnection == null) {
            disconnect()
            return
        }
        // A saved telescope is used without a desktop.
        desktopBridge.disconnect?.invoke()
        telescopeNameState.value = name
        acquireWifiLock()
        val pacer = NotificationPacer(
            scope = lifecycleScope,
            elapsedMillis = SystemClock::elapsedRealtime,
            shown = firstContent,
            isUrgent = ::isUrgentChange,
        ) {
            // While the notification is hidden, sending it would bring it back.
            if (hiding.mayPost) postNotification(MOUNT_NOTIFICATION_ID, buildMountNotification(this, it))
        }
        notificationPacer = pacer
        controller.attach(newConnection) { latest ->
            val wording = statusWording(latest)
            // The first status may still say disconnected, before the connection has started.
            if (wording != StatusWording.DISCONNECTED) {
                latestContent = MountContent(title, wording)
                pacer.offer(latestContent)
            }
        }
        newConnection.connect()
        // Only now, with everything in place, may the notification be hidden.
        hiding.sessionStarted()
        desktopJob = lifecycleScope.launch {
            desktopBridge.isOn.collect { if (it) disconnect() }
        }
    }

    /** Ends any move, closes the link and lets the Wi-Fi rest. */
    private fun closeConnection() {
        try {
            controller.detach()
        } finally {
            hiding.sessionEnded()
            desktopJob?.cancel()
            desktopJob = null
            // A change still waiting must not bring the notification back.
            notificationPacer?.cancel()
            notificationPacer = null
            telescopeNameState.value = null
            wifiLock?.let { if (it.isHeld) it.release() }
            wifiLock = null
        }
    }

    /** Asks the phone to keep Wi-Fi quick. Android applies this while the app is on screen. */
    private fun acquireWifiLock() {
        val wifiManager = applicationContext.getSystemService(WifiManager::class.java)
        wifiLock = wifiManager.createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "TelescopeRemote").apply {
            setReferenceCounted(false)
            acquire()
        }
    }

    companion object {
        /** The message that opens a connection. */
        const val ACTION_CONNECT = "org.astrometrics.remote.CONNECT"

        /** The message that stops the telescope. */
        const val ACTION_STOP = "org.astrometrics.remote.STOP"

        private const val EXTRA_NAME = "name"
        private const val EXTRA_HOST = "host"
        private const val EXTRA_PORT = "port"
        private const val EXTRA_KIND = "kind"
        private const val EXTRA_ADDRESS = "address"

        /** Starts the service and connects. Call it only while the app is on screen. */
        fun startConnection(context: Context, telescope: SavedTelescope) {
            val intent = Intent(context, MountService::class.java)
                .setAction(ACTION_CONNECT)
                .putExtra(EXTRA_NAME, telescope.name)
                .putExtra(EXTRA_HOST, telescope.host)
                .putExtra(EXTRA_PORT, telescope.port)
                .putExtra(EXTRA_KIND, telescope.kind.name)
                .putExtra(EXTRA_ADDRESS, telescope.address)
            context.startForegroundService(intent)
        }
    }
}
