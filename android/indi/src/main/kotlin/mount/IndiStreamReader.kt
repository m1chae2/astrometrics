/*
 * Purpose: Turn the text an INDI server sends into elements.
 *
 * INDI sends XML elements one after another, with no element around them all,
 * cut into pieces at any place. A normal XML parser cannot read that, so this
 * is a small scanner of its own. It never loads anything from outside the text,
 * and it limits how much it will hold, so a broken server cannot fill memory.
 */
package org.astrometrics.remote.mount

import java.io.IOException

/**
 * One XML element with what is inside it.
 *
 * @property name The tag name, such as `setSwitchVector`.
 * @property attributes The attributes of the tag, with entities already decoded.
 * @property children The elements directly inside this one.
 * @property text The text directly inside this one, trimmed.
 */
internal data class IndiElement(
    val name: String,
    val attributes: Map<String, String> = emptyMap(),
    val children: List<IndiElement> = emptyList(),
    val text: String = "",
)

/**
 * Reads a stream of INDI elements piece by piece.
 *
 * Binary data elements (BLOBs) are passed over without being kept.
 *
 * @property maximumElementCharacters The most characters kept for one outer element.
 */
internal class IndiStreamReader(private val maximumElementCharacters: Int = 1_000_000) {
    /** An element whose closing tag has not arrived yet. */
    private class OpenElement(val name: String, val attributes: Map<String, String>) {
        val children = mutableListOf<IndiElement>()
        val text = StringBuilder()
    }

    private val openElements = ArrayList<OpenElement>()
    private val tag = StringBuilder()
    private var isInTag = false
    private var quote: Char? = null
    private var keptCharacters = 0
    private var blobDepth = 0

    /**
     * Takes the next piece of the stream and returns the outer elements that it completed.
     *
     * @throws IOException when the text is badly formed or too large to keep.
     */
    fun feed(characters: CharArray, count: Int = characters.size): List<IndiElement> {
        val finished = mutableListOf<IndiElement>()
        for (index in 0 until count) {
            val character = characters[index]
            if (isInTag) readTagCharacter(character, finished) else readTextCharacter(character)
        }
        return finished
    }

    /** The same as the other [feed], for a piece held as a string. */
    fun feed(piece: String): List<IndiElement> = feed(piece.toCharArray())

    /** Handles one character that is outside any tag. */
    private fun readTextCharacter(character: Char) {
        if (character == '<') {
            isInTag = true
        } else if (openElements.isNotEmpty() && blobDepth == 0) {
            keep(1)
            openElements.last().text.append(character)
        }
    }

    /** Handles one character that is inside a tag, watching for quotes and comments. */
    private fun readTagCharacter(character: Char, finished: MutableList<IndiElement>) {
        val isComment = tag.startsWith("!--")
        if (isComment) {
            // Only the end of a comment matters, so drop the rest as it arrives.
            if (character == '>' && tag.endsWith("--") && tag.length >= 5) endTag(finished) else {
                tag.append(character)
                if (tag.length > 8) tag.delete(3, tag.length - 2)
            }
            return
        }
        val openQuote = quote
        if (openQuote != null) {
            if (character == openQuote) quote = null
        } else if (character == '"' || character == '\'') {
            quote = character
        } else if (character == '>') {
            endTag(finished)
            return
        }
        tag.append(character)
        if (tag.length > MAXIMUM_TAG_CHARACTERS) throw IOException("INDI tag is too long")
    }

    /** Acts on a whole tag: opens an element, closes one, or skips a comment or declaration. */
    private fun endTag(finished: MutableList<IndiElement>) {
        val content = tag.toString()
        tag.setLength(0)
        isInTag = false
        if (content.startsWith("!") || content.startsWith("?")) return
        if (content.startsWith("/")) {
            closeElement(content.drop(1).trim(), finished)
            return
        }
        val isEmptyElement = content.endsWith("/")
        val body = if (isEmptyElement) content.dropLast(1) else content
        val name = body.takeWhile { !it.isWhitespace() }
        if (name.isEmpty()) throw IOException("INDI tag has no name")
        if (openElements.size >= MAXIMUM_DEPTH) throw IOException("INDI elements are nested too deeply")
        keep(body.length)
        val attributes = ATTRIBUTE.findAll(body, name.length).associate { match ->
            match.groupValues[1] to decodeEntities(match.groupValues[2].ifEmpty { match.groupValues[3] })
        }
        openElements.add(OpenElement(name, attributes))
        if (name.endsWith("BLOB") || name.endsWith("BLOBVector")) blobDepth++
        if (isEmptyElement) closeElement(name, finished)
    }

    /** Finishes the innermost open element and hands it to its parent, or to the caller. */
    private fun closeElement(name: String, finished: MutableList<IndiElement>) {
        val open = openElements.removeLastOrNull()
        if (open == null || open.name != name) throw IOException("INDI closing tag does not match: $name")
        if (name.endsWith("BLOB") || name.endsWith("BLOBVector")) blobDepth--
        val element = IndiElement(open.name, open.attributes, open.children, decodeEntities(open.text.toString().trim()))
        val parent = openElements.lastOrNull()
        if (parent != null) {
            if (blobDepth == 0) parent.children.add(element)
        } else {
            keptCharacters = 0
            finished.add(element)
        }
    }

    /** Counts characters held for the current outer element, and refuses too many. */
    private fun keep(count: Int) {
        // Text between outer elements is never kept, so the count starts again with each one.
        keptCharacters += count
        if (keptCharacters > maximumElementCharacters) throw IOException("INDI element is too large")
    }

    /** Replaces the standard XML entities and character numbers. Unknown entities stay as written. */
    private fun decodeEntities(text: String): String {
        if ('&' !in text) return text
        return ENTITY.replace(text) { match ->
            val entity = match.groupValues[1]
            when {
                entity == "amp" -> "&"
                entity == "lt" -> "<"
                entity == "gt" -> ">"
                entity == "quot" -> "\""
                entity == "apos" -> "'"
                entity.startsWith("#") -> {
                    val isHexadecimal = entity.startsWith("#x")
                    val digits = entity.drop(if (isHexadecimal) 2 else 1)
                    val code = digits.toIntOrNull(if (isHexadecimal) 16 else 10)
                    if (code != null && Character.isValidCodePoint(code)) String(Character.toChars(code)) else match.value
                }
                else -> match.value
            }
        }
    }

    private companion object {
        const val MAXIMUM_TAG_CHARACTERS = 65_536
        const val MAXIMUM_DEPTH = 16
        val ATTRIBUTE = Regex("""\s([^\s=]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
        val ENTITY = Regex("&(#?[A-Za-z0-9]+);")
    }
}
