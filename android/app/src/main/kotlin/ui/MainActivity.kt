// Purpose: The one window of the app. It binds to the services and ends moves whenever the user looks away.
package org.astrometrics.remote.ui

import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import org.astrometrics.remote.service.MonitorService
import org.astrometrics.remote.service.MountService
import org.astrometrics.remote.service.appScreen
import org.astrometrics.remote.telescopes.AppSettings

/** Shows the main screen. */
class MainActivity : ComponentActivity() {
    private val mountLink = ServiceLink(
        context = this,
        type = MountService::class.java,
        serviceFrom = { (it as MountService.LocalBinder).service },
    )
    private val monitorLink = ServiceLink(
        context = this,
        type = MonitorService::class.java,
        serviceFrom = { (it as MonitorService.LocalBinder).service },
        // The app has just been opened, so look whether the link still works.
        onBound = { it.checkNow() },
    )

    /** Draws the screen from edge to edge. */
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        window.isNavigationBarContrastEnforced = false
        val settings = AppSettings(applicationContext)
        setContent { RemoteApp(settings, mountLink.service, monitorLink.service) }
    }

    /** Connects the screen to the services while the screen can be seen. */
    override fun onStart() {
        super.onStart()
        mountLink.bind()
        monitorLink.bind()
    }

    /** Lets the services hide their notifications, which the app's own screen replaces. */
    override fun onResume() {
        super.onResume()
        appScreen.windowResumed()
    }

    /** Ends any move when something comes in front of the app, then brings the notification back. */
    override fun onPause() {
        releaseHolds()
        // This must happen here, while Android still counts the app as visible.
        appScreen.windowPaused()
        super.onPause()
    }

    /** Ends any move when the window loses focus, such as when the notification shade is pulled down. */
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) releaseHolds()
    }

    /** Ends a held arrow, whichever way the telescope is driven. */
    private fun releaseHolds() {
        mountLink.service?.controller?.releaseHold()
        monitorLink.service?.controller?.releaseHold()
    }

    /** Ends any move and lets go of the services. */
    override fun onStop() {
        releaseHolds()
        mountLink.unbind()
        monitorLink.unbind()
        super.onStop()
    }
}
