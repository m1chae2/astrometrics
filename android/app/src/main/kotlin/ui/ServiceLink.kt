// Purpose: Hold the screen's connection to one of the app's services.
package org.astrometrics.remote.ui

import android.app.Service
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.IBinder
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/**
 * Binds to a service and remembers it while bound.
 *
 * @param S The service's class.
 * @param serviceFrom Takes the service out of what Android hands over.
 * @param onBound Called each time the service arrives.
 */
class ServiceLink<S : Service>(
    private val context: Context,
    private val type: Class<S>,
    private val serviceFrom: (IBinder) -> S,
    private val onBound: (S) -> Unit = {},
) : ServiceConnection {
    private var isBound = false

    /** The service, or null when not bound. The screen redraws when it changes. */
    var service: S? by mutableStateOf(null)
        private set

    /** Starts the binding, creating the service if needed. */
    fun bind() {
        isBound = context.bindService(Intent(context, type), this, Context.BIND_AUTO_CREATE)
    }

    /** Lets go of the service. */
    fun unbind() {
        if (isBound) {
            context.unbindService(this)
            isBound = false
        }
        service = null
    }

    /** Keeps the service once Android hands it over. */
    override fun onServiceConnected(name: ComponentName, binder: IBinder) {
        val bound = serviceFrom(binder)
        service = bound
        onBound(bound)
    }

    /** Forgets a service that went away unexpectedly. */
    override fun onServiceDisconnected(name: ComponentName) {
        service = null
    }
}
