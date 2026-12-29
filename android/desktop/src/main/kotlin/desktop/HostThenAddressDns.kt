/*
 * Purpose: Find the desktop two ways: by its network name, then by its saved address.
 *
 * Network names such as laptop.local do not work on every network. The web
 * library tries the addresses given here one after another until one connects.
 */
package org.astrometrics.remote.desktop

import java.net.InetAddress
import java.net.UnknownHostException
import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import okhttp3.Dns

/** Threads for name lookups. A lookup cannot be stopped, so a slow one is left behind here. */
private val lookupThreads = Executors.newCachedThreadPool { task ->
    Thread(task, "desktop-name-lookup").apply { isDaemon = true }
}

/**
 * The addresses of one host: what its name leads to, then the saved address.
 *
 * @param host The only host the saved address belongs to.
 * @param savedAddress An IPv4 address to fall back on, or null.
 * @param timeoutMillis How long to wait for the name lookup.
 * @param lookupName Asks the network what a name leads to.
 */
internal class HostThenAddressDns(
    private val host: String,
    private val savedAddress: String?,
    private val timeoutMillis: Long,
    private val lookupName: (String) -> List<InetAddress>,
) : Dns {
    override fun lookup(hostname: String): List<InetAddress> {
        val saved = savedAddress?.takeIf { hostname.equals(host, ignoreCase = true) }
        // The saved address is digits only, so turning it into an InetAddress asks nobody.
        val addresses = (byName(hostname) + listOfNotNull(saved?.let(InetAddress::getByName))).distinct()
        return addresses.ifEmpty { throw UnknownHostException(hostname) }
    }

    /** What the name leads to, or nothing when the lookup fails or takes too long. */
    private fun byName(hostname: String): List<InetAddress> = try {
        lookupThreads.submit(Callable { lookupName(hostname) }).get(timeoutMillis, TimeUnit.MILLISECONDS)
    } catch (exception: ExecutionException) {
        emptyList()
    } catch (exception: TimeoutException) {
        emptyList()
    }
}
