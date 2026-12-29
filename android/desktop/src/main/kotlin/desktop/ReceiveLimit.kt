/*
 * Purpose: Stop an oversized report before it fills the phone's memory.
 *
 * The web socket library holds a whole message in memory before handing it over,
 * and has no size setting. So the bytes are counted as they come off the network.
 */
package org.astrometrics.remote.desktop

import java.io.FilterInputStream
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.Socket
import javax.net.SocketFactory

/**
 * Counts the bytes received since the last whole message. Used by one reading
 * thread only.
 */
internal class ReceiveLimit(private val maximumBytes: Long) {
    private var receivedBytes = 0L

    /** Starts counting again, after a whole message has arrived. */
    fun reset() {
        receivedBytes = 0
    }

    /** Adds to the count, and fails the connection when there is too much. */
    fun add(byteCount: Int) {
        receivedBytes += byteCount
        if (receivedBytes > maximumBytes) throw IOException("The report is too large")
    }
}

/** Passes on a network stream while counting what goes through it. */
private class CountingInputStream(source: InputStream, private val limit: ReceiveLimit) : FilterInputStream(source) {
    /** Reads one byte. */
    override fun read(): Int = super.read().also { if (it >= 0) limit.add(1) }

    /** Reads a block of bytes. */
    override fun read(buffer: ByteArray, offset: Int, length: Int): Int =
        super.read(buffer, offset, length).also { if (it > 0) limit.add(it) }
}

/**
 * Makes sockets whose input is counted. The web socket library only ever asks
 * for a socket that is not yet connected, so the other forms are not offered.
 */
internal class LimitedSocketFactory(private val limit: ReceiveLimit) : SocketFactory() {
    /** Makes a socket that is not yet connected. */
    override fun createSocket(): Socket = object : Socket() {
        /** The socket's input, with counting. */
        override fun getInputStream(): InputStream = CountingInputStream(super.getInputStream(), limit)
    }

    /** Not offered. */
    override fun createSocket(host: String, port: Int): Socket = throw UnsupportedOperationException()

    /** Not offered. */
    override fun createSocket(host: String, port: Int, localHost: InetAddress, localPort: Int): Socket =
        throw UnsupportedOperationException()

    /** Not offered. */
    override fun createSocket(host: InetAddress, port: Int): Socket = throw UnsupportedOperationException()

    /** Not offered. */
    override fun createSocket(address: InetAddress, port: Int, localAddress: InetAddress, localPort: Int): Socket =
        throw UnsupportedOperationException()
}
