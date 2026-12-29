// Purpose: What the app remembers about one telescope.
package org.astrometrics.remote.telescopes

/**
 * What an entry connects to.
 *
 * @property defaultPort The port its server normally listens on.
 */
enum class ConnectionKind(val defaultPort: Int) {
    /** A telescope's INDI server, which the phone can command. */
    INDI(7624),

    /** The Astrometrics desktop app, which the phone can only watch. */
    ASTROMETRICS(5000),
}

/**
 * One saved connection: a telescope or a desktop app. A desktop app's phone key
 * is not part of this class. It is kept apart, encrypted.
 *
 * @property id A made-up name that never changes, used to find this entry again.
 * @property name The name the user gave it.
 * @property host The network name or IP address of the computer to reach.
 * @property port The network port its server listens on.
 * @property kind The way to talk to it.
 * @property address A desktop's IPv4 address, tried when its name does not work, or null.
 */
data class SavedTelescope(
    val id: String,
    val name: String,
    val host: String,
    val port: Int,
    val kind: ConnectionKind = ConnectionKind.INDI,
    val address: String? = null,
)
