/*
 * Purpose: Hold one telescope connection and the held arrow, whichever way the
 * telescope is driven. The screen, the notification and every path that ends a
 * hold go through here. Everything runs on the main thread.
 */
package org.astrometrics.remote.service

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.astrometrics.remote.mount.MountConnection
import org.astrometrics.remote.mount.MountStatus
import org.astrometrics.remote.mount.SunRisk
import org.astrometrics.remote.press.Arrow
import org.astrometrics.remote.press.HeldArrow

private const val NUDGE_MILLISECONDS = 300L

/** What waits for the answer about a solar filter. */
enum class AskedMove { ARROW, PARK }

/** The question about a solar filter: before which move, and why. */
data class SunQuestion(val move: AskedMove, val risk: SunRisk)

/**
 * @param scope Ends with the service that owns this.
 * @param sunRisk Whether a move of this mount needs a solar filter. The flag is true for a park. The desktop
 *   does this check itself, so only the direct connection gives one.
 */
class MountController(
    private val scope: CoroutineScope,
    private val sunRisk: (status: MountStatus, isParking: Boolean) -> SunRisk = { _, _ -> SunRisk.NONE },
) {
    private var connection: MountConnection? = null
    private var statusJob: Job? = null
    private val statusState = MutableStateFlow(MountStatus())

    /** What the telescope last reported, or a disconnected status. */
    val status: StateFlow<MountStatus> = statusState.asStateFlow()

    /** The single held arrow. */
    val heldArrow = HeldArrow(mayPress = { isSafeFromSun(AskedMove.ARROW) }) { directions -> connection?.hold(directions) }

    /** True once the user has said that a solar filter is on. It counts for this connection. */
    private var isFilterOn = false
    private val sunQuestionState = MutableStateFlow<SunQuestion?>(null)

    /** The question about a solar filter that is open, or null. */
    val sunQuestion: StateFlow<SunQuestion?> = sunQuestionState.asStateFlow()

    /** True while a connection is attached. */
    val isAttached: Boolean get() = connection != null

    /**
     * Takes over a connection that the caller then opens.
     *
     * @param onStatus Called with each status.
     */
    fun attach(newConnection: MountConnection, onStatus: (MountStatus) -> Unit = {}) {
        detach()
        connection = newConnection
        statusJob = scope.launch {
            newConnection.status.collect { latest ->
                statusState.value = latest
                if (!latest.canMove && heldArrow.held.value != null) heldArrow.releaseAll()
                // A held arrow can also turn towards the Sun.
                if (heldArrow.held.value != null && !isSafeFromSun(AskedMove.ARROW)) heldArrow.releaseAll()
                onStatus(latest)
            }
        }
    }

    /** Ends any move and closes the connection. */
    fun detach() {
        try {
            heldArrow.releaseAll()
        } finally {
            statusJob?.cancel()
            statusJob = null
            connection?.close()
            connection = null
            statusState.value = MountStatus()
            isFilterOn = false
            sunQuestionState.value = null
        }
    }

    /** Ends any held arrow. Safe to call at any time. */
    fun releaseHold() {
        heldArrow.releaseAll()
    }

    /** Ends any held arrow and stops the telescope. */
    fun stopEverything() {
        try {
            heldArrow.releaseAll()
        } finally {
            connection?.stopEverything()
        }
    }

    /** Moves for a short, fixed time. This is for screen reader users, who cannot hold a button. */
    fun nudge(arrow: Arrow) {
        if (!statusState.value.canMove) return
        val pressNumber = heldArrow.press(arrow) ?: return
        scope.launch {
            try {
                delay(NUDGE_MILLISECONDS)
            } finally {
                heldArrow.release(pressNumber)
            }
        }
    }

    /** Chooses a speed. */
    fun setSpeed(id: String) {
        connection?.setSpeed(id)
    }

    /** Turns motor power on or off. */
    fun setMotorPower(isOn: Boolean) {
        if (!isOn) releaseHold()
        connection?.setMotorPower(isOn)
    }

    /** Turns tracking on or off. */
    fun setTracking(isOn: Boolean) {
        releaseHold()
        connection?.setTracking(isOn)
    }

    /** Parks or unparks. */
    fun setParked(isParked: Boolean) {
        releaseHold()
        if (isParked && !isSafeFromSun(AskedMove.PARK)) return
        connection?.setParked(isParked)
    }

    /** The user says that a solar filter is on. A park goes on. An arrow must be pressed again. */
    fun confirmSolarFilter() {
        val asked = sunQuestionState.value ?: return
        sunQuestionState.value = null
        isFilterOn = true
        if (asked.move == AskedMove.PARK) setParked(true)
    }

    /** The user has not said so. The next move asks again. */
    fun dismissSunQuestion() {
        sunQuestionState.value = null
    }

    /** Whether this move needs no question about a solar filter. If it does, the question opens. */
    private fun isSafeFromSun(move: AskedMove): Boolean {
        if (isFilterOn) return true
        val risk = sunRisk(statusState.value, move == AskedMove.PARK)
        if (risk == SunRisk.NONE) return true
        sunQuestionState.value = SunQuestion(move, risk)
        return false
    }

    /** Starts an alignment. */
    fun startAlignment() {
        releaseHold()
        connection?.startAlignment()
    }

    /** Ends an alignment. */
    fun stopAlignment() {
        releaseHold()
        connection?.stopAlignment()
    }
}
