// Purpose: Find out whether a desktop answers, before a connection to it is started.
package org.astrometrics.remote.desktop

import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.UnknownHostException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private const val CONNECT_TIMEOUT_MILLIS = 1_500
private const val LOOKUP_TIMEOUT_MILLIS = 3_000L

/**
 * True when something takes connections at the desktop's port. Nothing is sent, not even the key.
 *
 * The saved address is tried first, because it needs no name lookup.
 *
 * @param savedAddress An IPv4 address to try besides the name, or null.
 */
suspend fun isDesktopReachable(host: String, port: Int, savedAddress: String?): Boolean = withContext(Dispatchers.IO) {
    savedAddress != null && canConnect(InetAddress.getByName(savedAddress), port) ||
        addressesOf(host).any { canConnect(it, port) }
}

/** What the name leads to, or nothing. */
private fun addressesOf(host: String): List<InetAddress> = try {
    HostThenAddressDns(host, null, LOOKUP_TIMEOUT_MILLIS) { InetAddress.getAllByName(it).toList() }.lookup(host)
} catch (exception: UnknownHostException) {
    emptyList()
}

private fun canConnect(address: InetAddress, port: Int): Boolean = try {
    Socket().use { it.connect(InetSocketAddress(address, port), CONNECT_TIMEOUT_MILLIS) }
    true
} catch (exception: IOException) {
    false
}
