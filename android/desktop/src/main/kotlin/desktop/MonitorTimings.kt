// Purpose: The waiting times of the desktop link, in one place so that tests can shorten them.
package org.astrometrics.remote.desktop

/**
 * How long the link waits.
 *
 * @property pingIntervalMillis How often the phone checks that the link is alive.
 * @property retryDelaysMillis The waits before each retry. The last one repeats.
 * @property lookupTimeoutMillis How long to wait for a name lookup.
 * @property repeatPressMillis How often a held arrow is sent again.
 * @property refreshMillis How often the things the desktop does not push are asked for.
 * @property answerMillis How long an answer that is usually there at once may take, before what is shown counts as old.
 */
data class MonitorTimings(
    val pingIntervalMillis: Long = 20_000,
    val retryDelaysMillis: List<Long> = listOf(1_000, 2_000, 5_000, 10_000, 30_000),
    val lookupTimeoutMillis: Long = 3_000,
    val repeatPressMillis: Long = 500,
    val refreshMillis: Long = 5_000,
    val answerMillis: Long = 10_000,
) {
    /** The wait after this many failures in a row, counting from 0. */
    fun retryDelayMillis(failureCount: Int): Long =
        retryDelaysMillis[failureCount.coerceIn(0, retryDelaysMillis.lastIndex)]
}
