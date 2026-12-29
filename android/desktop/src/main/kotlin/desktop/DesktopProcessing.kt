// Purpose: The desktop's image processing for one target: its jobs, its newest stack and what is in it.
package org.astrometrics.remote.desktop

import java.util.Base64
import kotlinx.coroutines.flow.StateFlow
import org.astrometrics.remote.desktop.wire.StackIdentificationResult
import org.astrometrics.remote.desktop.wire.TargetCameraIndex
import org.astrometrics.remote.desktop.wire.TargetTransfer

/**
 * A target of the library.
 *
 * @property kind What sort of object the desktop takes it for, such as "messier" or "star", or null.
 * @property imagedAtMillis When its newest frame was taken, as clock time, or null when not known.
 */
data class LibraryTarget(
    val id: String,
    val hasStack: Boolean,
    val kind: String? = null,
    val imagedAtMillis: Long? = null,
)

/**
 * The newest picture made from a stack.
 *
 * @property madeAtMillis When it was made, as clock time, or null when not known.
 * @property stackPath The stack it shows, as the desktop names it.
 * @property picture The bytes of a PNG or a JPEG.
 */
class StackPicture(val stackPath: String?, val madeAtMillis: Long?, val picture: ByteArray)

/**
 * A star with a name of its own.
 *
 * @property x From the left edge, as a share of the picture's width.
 * @property y From the top edge, as a share of its height.
 */
data class NamedStar(val name: String, val x: Float, val y: Float)

/**
 * A galaxy, nebula or cluster, with the ellipse around it.
 *
 * @property x From the left edge, as a share of the picture's width.
 * @property y From the top edge, as a share of its height.
 * @property longAxis The whole length of the ellipse, as a share of the picture's width.
 * @property shortAxis The same across it.
 * @property angleDegrees How far the long axis is turned from the picture's rows, clockwise.
 */
data class SkyObject(
    val name: String,
    val x: Float,
    val y: Float,
    val longAxis: Float,
    val shortAxis: Float,
    val angleDegrees: Float,
)

/** What astrometry found in a stack. Both lists are empty when it has not run on it. */
data class SkyMarks(val objects: List<SkyObject> = emptyList(), val stars: List<NamedStar> = emptyList())

/**
 * One target's processing.
 *
 * @property isLoading True until the desktop has told whether there is a picture.
 * @property marks What is in the picture, or null until the desktop has told.
 * @property problem Why the last job or request failed, in the desktop's words, or null.
 */
data class ProcessingState(
    val targetId: String,
    val isLoading: Boolean = true,
    val stack: StackPicture? = null,
    val marks: SkyMarks? = null,
    val problem: String? = null,
)

/** Which work to do on a target. */
enum class ProcessingWork { ANALYSIS, STACKING }

/** Image processing on the desktop. Nothing here waits. The running jobs are in the desktop's status. */
interface DesktopProcessing {
    /** The targets of the library, or null until they are known. */
    val targets: StateFlow<List<LibraryTarget>?>

    /** The chosen target, or null when none is. */
    val state: StateFlow<ProcessingState?>

    /** Reads the targets again. */
    fun refreshTargets()

    /** Chooses a target, and fetches its newest stack. */
    fun choose(targetId: String)

    /** Starts work on the chosen target. */
    fun start(work: ProcessingWork)

    /** Ends that work on the chosen target. */
    fun cancel(work: ProcessingWork)
}

private const val MILLIS_PER_SECOND = 1_000

/**
 * Reads the answer of target:get for all targets.
 *
 * @param index The answer of target:get_camera_index, which has the times, or null.
 */
internal fun readTargets(found: List<TargetTransfer>, index: TargetCameraIndex?): List<LibraryTarget> =
    found.filter { it.id.isNotEmpty() }.map { entry ->
        LibraryTarget(
            id = entry.id,
            hasStack = entry.stacks.any { it.stackedImage.isNotBlank() },
            kind = entry.objectType,
            imagedAtMillis = index?.targets?.get(entry.id)?.lastFrameTime?.let { (it * MILLIS_PER_SECOND).toLong() },
        )
    }

/** The picture of a data address, "data:image/png;base64," and then the bytes, or null. */
internal fun readPicture(address: String): ByteArray? {
    val encoded = address.substringAfter("base64,", "").ifEmpty { null } ?: return null
    return try {
        Base64.getDecoder().decode(encoded)
    } catch (exception: IllegalArgumentException) {
        null
    }
}

// Only a star's place in a survey, which says nothing to a reader. A field has thousands of them.
private val surveyNames = listOf("Gaia ", "Unnamed", "UCAC", "TYC ", "2MASS", "Pul ", "Cl* ")

/** A pixel's place as a share of the picture's width or height. The middle of the first pixel is 1. */
private fun share(pixel: Double, size: Double): Float = ((pixel - 0.5) / size).toFloat()

/** Reads the names found on a stack. A picture of unknown size has no places on it. */
internal fun readMarks(found: StackIdentificationResult?): SkyMarks {
    if (found == null) return SkyMarks()
    val objects = found.objects.orEmpty().filter { it.referenceWidth > 0 && it.referenceHeight > 0 }
    val stars = found.stars.filter { it.referenceWidth > 0 && it.referenceHeight > 0 }
    return SkyMarks(
        objects = objects.map {
            SkyObject(
                it.name,
                share(it.x, it.referenceWidth),
                share(it.y, it.referenceHeight),
                longAxis = (it.majorAxisPx / it.referenceWidth).toFloat(),
                shortAxis = (it.minorAxisPx / it.referenceWidth).toFloat(),
                angleDegrees = it.angleDeg.toFloat(),
            )
        }.sortedByDescending { it.longAxis },
        stars = stars.filter { star -> surveyNames.none { star.name.startsWith(it) } }
            .map { NamedStar(it.name, share(it.x, it.referenceWidth), share(it.y, it.referenceHeight)) },
    )
}
