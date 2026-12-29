// Purpose: Turn the telescope list into text for saving, and back again.
package org.astrometrics.remote.telescopes

import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/** Writes the list as JSON text. */
fun TelescopeList.toJsonText(): String {
    val written = JSONArray()
    for (telescope in entries) {
        written.put(
            JSONObject()
                .put("id", telescope.id)
                .put("name", telescope.name)
                .put("host", telescope.host)
                .put("port", telescope.port)
                .put("kind", telescope.kind.name)
                // A null value leaves the field out.
                .put("address", telescope.address),
        )
    }
    // "chosenId" is the name earlier versions used. It now means the chosen telescope.
    return JSONObject()
        .put("telescopes", written)
        .put("chosenId", chosenTelescopeId)
        .put("chosenDesktopId", chosenDesktopId)
        .toString()
}

/**
 * Reads a saved list. Nothing saved, or text that cannot be read, gives the
 * first-run list. A single damaged entry is left out.
 */
fun telescopeListFromJsonText(text: String?): TelescopeList {
    if (text == null) return TelescopeList.firstRun
    return try {
        val root = JSONObject(text)
        val entries = root.getJSONArray("telescopes")
        val telescopes = (0 until entries.length()).mapNotNull { readTelescope(entries.optJSONObject(it)) }
        // Earlier versions kept one chosen entry, which may be a desktop.
        val oldChosen = telescopes.firstOrNull { it.id == root.optString("chosenId") }
        val desktopId = root.optString("chosenDesktopId").ifEmpty { null }
        TelescopeList(
            entries = telescopes,
            chosenTelescopeId = oldChosen?.takeIf { it.kind == ConnectionKind.INDI }?.id,
            chosenDesktopId = desktopId ?: oldChosen?.takeIf { it.kind == ConnectionKind.ASTROMETRICS }?.id,
        )
    } catch (exception: JSONException) {
        TelescopeList.firstRun
    }
}

/** Reads one entry, or returns null when a needed part is missing or not allowed. */
private fun readTelescope(entry: JSONObject?): SavedTelescope? {
    if (entry == null) return null
    val id = entry.optString("id")
    val host = entry.optString("host")
    val port = entry.optInt("port")
    val kind = ConnectionKind.entries.firstOrNull { it.name == entry.optString("kind") }
    if (id.isEmpty() || !isValidHost(host) || !isValidPort(port) || kind == null) return null
    val name = entry.optString("name").ifEmpty { host }
    val address = entry.optString("address").takeIf { isValidIpv4(it) }
    return SavedTelescope(id, name, host, port, kind, address)
}
