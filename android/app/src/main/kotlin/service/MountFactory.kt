// Purpose: The one place that knows which class talks to which kind of telescope.
package org.astrometrics.remote.service

import java.net.InetAddress
import java.net.UnknownHostException
import org.astrometrics.remote.mount.IndiMountConnection
import org.astrometrics.remote.mount.MountConnection
import org.astrometrics.remote.telescopes.ConnectionKind

/**
 * Builds a connection that is not yet opened, or returns null for a kind that is not a telescope.
 *
 * @param savedAddress An IPv4 address to try besides the host name, or null.
 */
fun createMountConnection(
    kind: ConnectionKind,
    host: String,
    port: Int,
    savedAddress: String? = null,
): MountConnection? =
    when (kind) {
        ConnectionKind.INDI -> IndiMountConnection(host, port, findAddresses = { findAddresses(it, savedAddress) })
        // The desktop app can only be watched. MonitorService does that.
        ConnectionKind.ASTROMETRICS -> null
    }

/**
 * What the name leads to, and the saved address, which also serves when the
 * name cannot be found. The connection tries the IPv4 ones first.
 */
internal fun findAddresses(
    host: String,
    savedAddress: String?,
    lookupName: (String) -> List<InetAddress> = { InetAddress.getAllByName(it).toList() },
): List<InetAddress> {
    if (savedAddress == null) return lookupName(host)
    val byName = try {
        lookupName(host)
    } catch (exception: UnknownHostException) {
        emptyList()
    }
    // The saved address is digits only, so turning it into an InetAddress asks nobody.
    return (byName + InetAddress.getByName(savedAddress)).distinct()
}
