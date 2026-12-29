// Purpose: Name the stored phone keys, and find the ones that must be deleted.
package org.astrometrics.remote.telescopes

private const val PHONE_KEY_PREFIX = "phone_key_"

/** The name a phone key is stored under. */
fun phoneKeyName(id: String): String = PHONE_KEY_PREFIX + id

/** The stored phone keys that no desktop entry in the list needs. */
fun unusedPhoneKeyNames(savedNames: List<String>, list: TelescopeList): List<String> {
    val needed = list.desktops
        .map { phoneKeyName(it.id) }
        .toSet()
    return savedNames.filter { it.startsWith(PHONE_KEY_PREFIX) && it !in needed }
}
