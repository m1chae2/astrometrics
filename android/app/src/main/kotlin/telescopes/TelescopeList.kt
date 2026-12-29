// Purpose: The saved telescopes and desktops and which are chosen, with the changes a user can make.
package org.astrometrics.remote.telescopes

/**
 * The saved connections: telescopes and desktop apps. Each of the two has its
 * own chosen entry, because the app can be connected to one of each.
 *
 * @property entries Every entry, in the order they were added.
 * @property chosenTelescopeId The telescope used last, or null.
 * @property chosenDesktopId The desktop used last, or null.
 */
data class TelescopeList(
    val entries: List<SavedTelescope>,
    val chosenTelescopeId: String?,
    val chosenDesktopId: String? = null,
) {
    /** The entries the phone can command. */
    val telescopes: List<SavedTelescope> get() = entries.filter { it.kind == ConnectionKind.INDI }

    /** The desktop apps the phone can watch. */
    val desktops: List<SavedTelescope> get() = entries.filter { it.kind == ConnectionKind.ASTROMETRICS }

    /** The chosen telescope. Falls back to the first one when the remembered one is gone. */
    val chosenTelescope: SavedTelescope?
        get() = telescopes.firstOrNull { it.id == chosenTelescopeId } ?: telescopes.firstOrNull()

    /** The chosen desktop, with the same fallback. */
    val chosenDesktop: SavedTelescope?
        get() = desktops.firstOrNull { it.id == chosenDesktopId } ?: desktops.firstOrNull()

    /**
     * The desktop to connect to by itself, or null for none.
     *
     * @param autoConnectId The one connected last, empty after a Disconnect, or null when that was never saved.
     */
    fun desktopToOpen(autoConnectId: String?): SavedTelescope? =
        if (autoConnectId == null) chosenDesktop else desktops.firstOrNull { it.id == autoConnectId }

    /** Adds a new entry, or replaces the one with the same id, and chooses it. */
    fun save(telescope: SavedTelescope): TelescopeList {
        val isKnown = entries.any { it.id == telescope.id }
        val changed = if (isKnown) {
            entries.map { if (it.id == telescope.id) telescope else it }
        } else {
            entries + telescope
        }
        return copy(entries = changed).choose(telescope.id)
    }

    /**
     * The entry to save for a scanned desktop. A desktop already saved, known by
     * its host name or by its address and port, keeps its id and the user's name
     * for it, and takes the rest from the code.
     *
     * @param newId The id to use for a desktop not saved yet.
     */
    fun entryFor(code: PairingCode.Desktop, newId: String): SavedTelescope {
        val known = entries.firstOrNull { entry ->
            val isSameHost = entry.host.equals(code.host, ignoreCase = true)
            // An entry typed in an earlier version may have the address in the host field.
            val isSameAddress = code.address != null && entry.port == code.port &&
                (entry.address == code.address || entry.host == code.address)
            entry.kind == ConnectionKind.ASTROMETRICS && (isSameHost || isSameAddress)
        }
        return SavedTelescope(
            id = known?.id ?: newId,
            name = known?.name ?: code.name,
            host = code.host,
            port = code.port,
            kind = ConnectionKind.ASTROMETRICS,
            address = code.address ?: known?.address,
        )
    }

    /** Removes an entry. If it was a chosen one, the first one left of its kind takes over. */
    fun delete(id: String): TelescopeList {
        val changed = copy(entries = entries.filterNot { it.id == id })
        return changed.copy(
            chosenTelescopeId = changed.chosenTelescope?.id,
            chosenDesktopId = changed.chosenDesktop?.id,
        )
    }

    /** Chooses an entry for its kind. An unknown id changes nothing. */
    fun choose(id: String): TelescopeList = when (entries.firstOrNull { it.id == id }?.kind) {
        ConnectionKind.INDI -> copy(chosenTelescopeId = id)
        ConnectionKind.ASTROMETRICS -> copy(chosenDesktopId = id)
        null -> this
    }

    companion object {
        /** The list a new install starts with: nothing saved yet. */
        val firstRun = TelescopeList(emptyList(), null)
    }
}
