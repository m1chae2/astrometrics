// Purpose: Keep the saved connections, the phone keys and the user's choices on the phone.
package org.astrometrics.remote.telescopes

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.MutablePreferences
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import java.util.UUID
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

/** The one settings file of the app. */
private val Context.settingsDataStore: DataStore<Preferences> by preferencesDataStore(name = "settings")

/** Reads and writes the saved settings. */
class AppSettings(private val context: Context) {
    private val telescopesKey = stringPreferencesKey("telescopes")
    private val askedNotificationsKey = booleanPreferencesKey("has_asked_notifications")
    private val materialStyleKey = booleanPreferencesKey("is_material_style")
    private val autoConnectKey = stringPreferencesKey("auto_connect_id")
    private val phoneKeyCipher = PhoneKeyCipher()

    /** The saved telescopes, sent again after each change. */
    val telescopeList: Flow<TelescopeList> =
        context.settingsDataStore.data.map { telescopeListFromJsonText(it[telescopesKey]) }

    /** Whether the app has already asked to show notifications. */
    val hasAskedNotifications: Flow<Boolean> =
        context.settingsDataStore.data.map { it[askedNotificationsKey] ?: false }

    /** Whether the app is drawn in Material 3, or else like the desktop app. */
    val isMaterialStyle: Flow<Boolean> =
        context.settingsDataStore.data.map { it[materialStyleKey] ?: false }

    /** The desktop to connect to by itself: empty for none, or null when it was never saved. */
    val autoConnectId: Flow<String?> = context.settingsDataStore.data.map { it[autoConnectKey] }

    /** Remembers the desktop to connect to by itself, or with null that there is none. */
    suspend fun setAutoConnect(id: String?) {
        context.settingsDataStore.edit { it[autoConnectKey] = id.orEmpty() }
    }

    /** Remembers the chosen look. */
    suspend fun setMaterialStyle(isMaterial: Boolean) {
        context.settingsDataStore.edit { it[materialStyleKey] = isMaterial }
    }

    /** Changes the telescope list in one step, so no other change is lost. */
    suspend fun changeTelescopeList(change: (TelescopeList) -> TelescopeList) {
        context.settingsDataStore.edit { it.changeList(change) }
    }

    /**
     * Saves one entry and chooses it.
     *
     * @param newPhoneKey A phone key to keep for it, or null to leave the saved one as it is.
     */
    suspend fun save(telescope: SavedTelescope, newPhoneKey: String? = null) {
        context.settingsDataStore.edit { preferences ->
            if (newPhoneKey != null) {
                preferences[stringPreferencesKey(phoneKeyName(telescope.id))] = phoneKeyCipher.encrypt(newPhoneKey)
            }
            preferences.changeList { it.save(telescope) }
        }
    }

    /** Saves a scanned desktop with its key, chooses it, and returns the saved entry. */
    suspend fun savePairing(code: PairingCode.Desktop): SavedTelescope {
        val list = telescopeList.first()
        val entry = list.entryFor(code, newId = UUID.randomUUID().toString())
        save(entry, code.phoneKey)
        return entry
    }

    /** The phone key of an entry, or null when none is saved or it cannot be read. */
    suspend fun phoneKey(id: String): String? {
        val encrypted = context.settingsDataStore.data.first()[stringPreferencesKey(phoneKeyName(id))]
        return encrypted?.let { phoneKeyCipher.decrypt(it) }
    }

    /** Changes the list, and drops the phone keys that no entry needs any more. */
    private fun MutablePreferences.changeList(change: (TelescopeList) -> TelescopeList) {
        val changed = change(telescopeListFromJsonText(this[telescopesKey]))
        this[telescopesKey] = changed.toJsonText()
        val savedNames = asMap().keys.map { it.name }
        for (name in unusedPhoneKeyNames(savedNames, changed)) {
            remove(stringPreferencesKey(name))
        }
    }

    /** Remembers that the notification question was asked, so it is not explained again. */
    suspend fun setAskedNotifications() {
        context.settingsDataStore.edit { it[askedNotificationsKey] = true }
    }
}
