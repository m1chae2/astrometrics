// Purpose: Check how the targets are grouped, sorted and found.
package org.astrometrics.remote.service

import org.astrometrics.remote.desktop.LibraryTarget
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for [listedTargets]. */
class TargetSearchTest {
    private val targets = listOf(
        LibraryTarget("Vega", hasStack = true, kind = "star", imagedAtMillis = 30),
        LibraryTarget("M 13", hasStack = true, kind = "messier", imagedAtMillis = 10),
        LibraryTarget("M 5", hasStack = true, kind = "messier", imagedAtMillis = 20),
        LibraryTarget("IC 10", hasStack = true, kind = "ic"),
        LibraryTarget("M 1", hasStack = false, kind = "messier"),
    )

    /** The names in the order they are listed. */
    private fun names(group: TargetGroup, search: String = "", isNewestFirst: Boolean = false) =
        listedTargets(targets, group, search, isNewestFirst).map { it.id }

    /** A target without a stack is only in the group for those. M 5 comes before M 13. */
    @Test
    fun groups() {
        assertEquals(listOf("IC 10", "M 5", "M 13", "Vega"), names(TargetGroup.ALL))
        assertEquals(listOf("M 5", "M 13"), names(TargetGroup.MESSIER))
        assertEquals(listOf("IC 10"), names(TargetGroup.NGC_IC))
        assertEquals(listOf("Vega"), names(TargetGroup.STARS))
        assertEquals(emptyList<String>(), names(TargetGroup.PLANETS))
        assertEquals(listOf("M 1"), names(TargetGroup.NO_STACK))
    }

    /** The newest come first, and those of unknown date last. */
    @Test
    fun newest() {
        assertEquals(listOf("Vega", "M 5", "M 13", "IC 10"), names(TargetGroup.ALL, isNewestFirst = true))
    }

    /** A search looks in every group. Spaces and capitals do not matter. */
    @Test
    fun search() {
        assertEquals(listOf("M 1", "M 13"), names(TargetGroup.STARS, search = "m1"))
        assertEquals(emptyList<String>(), names(TargetGroup.ALL, search = "NGC"))
    }
}
