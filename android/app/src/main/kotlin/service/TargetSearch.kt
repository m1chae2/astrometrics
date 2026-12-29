// Purpose: Group, sort and find the targets of the library, by the same rules as the desktop's list.
package org.astrometrics.remote.service

import org.astrometrics.remote.R
import org.astrometrics.remote.desktop.LibraryTarget

/**
 * A group of targets. As on the desktop, a target without a stack is only in the last one.
 *
 * @property kinds The desktop's words for the sorts of object in it, or null for every sort.
 */
enum class TargetGroup(val titleResource: Int, val kinds: Set<String>?) {
    ALL(R.string.group_all, null),
    MESSIER(R.string.group_messier, setOf("messier")),
    NGC_IC(R.string.group_ngc_ic, setOf("ngc", "ic")),
    STARS(R.string.group_stars, setOf("star")),
    PLANETS(R.string.group_planets, setOf("solar_system")),
    NO_STACK(R.string.no_stack, null),
    ;

    /** Whether the target belongs here. */
    fun holds(target: LibraryTarget): Boolean = when {
        this == NO_STACK -> !target.hasStack
        else -> target.hasStack && (kinds == null || target.kind in kinds)
    }
}

private val digits = Regex("""\d+""")

/** The name with every number made equally long, so that M 5 comes before M 13. */
private fun sortKey(name: String): String = digits.replace(name.lowercase()) { it.value.padStart(8, '0') }

/** The name without spaces or capitals, so that "m13" finds M 13. */
private fun plain(name: String): String = name.filterNot { it.isWhitespace() }.lowercase()

/**
 * The targets to list.
 *
 * @param search Part of a name. While there is one, every group is searched.
 * @param isNewestFirst True to sort by when they were last imaged, else by name.
 */
fun listedTargets(
    targets: List<LibraryTarget>,
    group: TargetGroup,
    search: String,
    isNewestFirst: Boolean,
): List<LibraryTarget> {
    val wanted = plain(search)
    val found = targets.filter { if (wanted.isEmpty()) group.holds(it) else wanted in plain(it.id) }
    val byName = compareBy<LibraryTarget> { sortKey(it.id) }
    return found.sortedWith(
        if (isNewestFirst) compareByDescending<LibraryTarget> { it.imagedAtMillis ?: Long.MIN_VALUE }.then(byName) else byName,
    )
}
