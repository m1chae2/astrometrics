// Purpose: Let wording be chosen by plain functions that need no Android screen, so tests can check it.
package org.astrometrics.remote.service

import android.content.Context
import android.text.format.DateFormat
import java.util.Date

/** Looks up a text from strings.xml and fills in its blanks. */
fun interface Words {
    /** The text with this id, with [values] put into it. */
    fun text(id: Int, vararg values: Any): String
}

/** Looks the texts up in the app's own resources. */
fun contextWords(context: Context): Words = Words { id, values -> context.getString(id, *values) }

/** Writes a clock time the way the phone is set up to, with 12 or 24 hours. */
fun clockTime(context: Context): (Long) -> String = { DateFormat.getTimeFormat(context).format(Date(it)) }
