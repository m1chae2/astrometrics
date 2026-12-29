// Purpose: Give tests the real texts of strings.xml without a phone.
package org.astrometrics.remote.service

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.astrometrics.remote.R
import org.w3c.dom.Element

/** Reads strings.xml from the source folder, where Gradle runs the tests. */
object TestWords : Words {
    private val textByName: Map<String, String> = DocumentBuilderFactory.newInstance()
        .newDocumentBuilder()
        .parse(File("src/main/res/values/strings.xml"))
        .getElementsByTagName("string")
        .let { nodes -> (0 until nodes.length).map { nodes.item(it) as Element } }
        .associate { it.getAttribute("name") to readResource(it.textContent) }

    /** Undoes the marks of strings.xml that these tests meet, as Android would. */
    private fun readResource(written: String): String = written
        .removeSurrounding("\"")
        .replace("\\'", "'")
        .replace(Regex("""\\u([0-9A-Fa-f]{4})""")) { it.groupValues[1].toInt(16).toChar().toString() }

    private val nameById: Map<Int, String> =
        R.string::class.java.fields.associate { it.getInt(null) to it.name }

    override fun text(id: Int, vararg values: Any): String {
        val text = textByName.getValue(nameById.getValue(id))
        return if (values.isEmpty()) text else text.format(*values)
    }
}
