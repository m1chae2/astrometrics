"""Compares a star's self-determined spectrum with its catalog entry.

The catalog (SIMBAD/Gaia) already has a spectral type and a B-V colour
for most stars, measured a different way, so this never feeds back into
the classification itself -- it is a check done after processing, to
catch a spectrum that probably is not this star's at all (a bright
neighbour's light, glare from a nearby bright star, or a name given to
the wrong object).

`analyze_spectrum` takes no catalog value. The pipeline and the recompute
script call `compare_analysis_to_catalog` with the catalog's type and colour
once the analysis is done, and record the answer for quality. The comparison
only reads the analysis; it never changes a measured value.
"""

from collections.abc import Sequence

import numpy as np

from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningEstimate
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectroscopy_quality import CatalogComparison
from astrometricslib.models.spectral_cross_checks import ReddeningRecord
from astrometricslib.models.stellar_source import types_differ_on_ladder
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import ResolutionProfile
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    GIANT_REFERENCE_SPECTRAL_TYPES,
    classify_spectral_type,
    is_catalog_giant,
    luminosity_class,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import SpectrumAnalysis

# The limit for "the measured type differs from the catalog type" is
# `DIFFERS_FROM_CATALOG_LETTER_STEPS` in
# `astrometricslib.models.stellar_source`, and `types_differ_on_ladder`
# applies it. This module defines no copy.

# A catalog colour redder than this is not compared. The references stop at
# M4V (B-V 1.64), so the map from window colour to B-V is not calibrated for
# later types.
MAXIMUM_CALIBRATED_B_MINUS_V = TunedParameter(
    name="spectroscopy.maximum_calibrated_b_minus_v",
    default=1.7,
    unit="mag",
    description="A catalog colour redder than this is not compared.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D19",
)

# A spectrum is flagged when its colour differs from the catalog's by more
# than this many magnitudes. On 2026-09-24, 30 of the 36 stars stayed within
# 0.30 mag (the worst, HD 150293, was 0.30 too red). The problem spectra were
# further out: TYC 3105-899-1 -0.58, Elnath +1.04 and HD 172449 +1.0 (which is
# also left unclassified, so gets no note). Arcturus (+0.39 to +0.47 across
# reruns) sits right at the threshold and is not reliably flagged. 0.4 is a
# judgement call from that one data set: it is above every ordinary star seen
# and well above the 0.09 mag median excess for F, G and early K stars, so
# ordinary reddening does not trigger it, but the gap is thin.
COLOUR_DISAGREEMENT_MAGNITUDES = TunedParameter(
    name="spectroscopy.colour_disagreement_magnitudes",
    default=0.4,
    unit="mag",
    description="A spectrum is flagged when its colour differs from the catalog's by more than this.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-27",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("36 stars from one night's run",),
    allowed_range=(0.1, 1.0),
    # A sample is a stored star with a catalog colour.
    minimum_sample=20,
)


def catalog_disagreement_note(catalog_spectral_type: str | None, classified_type: str | None) -> str:
    """Warn when the spectrum's type is far from the catalog's.

    A mismatch this large usually means the spectrum is not the catalog
    star's: a bright neighbour's light, glare from a very bright star's zero
    order, or the star's name having been given to the wrong object.

    Parameters
    ----------
    catalog_spectral_type : `str`, optional
        The star's catalog spectral type.
    classified_type : `str`, optional
        The type matched from the spectrum.

    Returns
    -------
    note : `str`
        The warning, or an empty string when the two types are within
        `DIFFERS_FROM_CATALOG_LETTER_STEPS` steps (the same class letter),
        or when either type is missing or not on the O-to-M ladder.
    """
    if not types_differ_on_ladder(classified_type, catalog_spectral_type):
        return ""
    return (
        f"the spectrum matches {classified_type} but the catalog gives {catalog_spectral_type}, "
        "a different spectral class letter: "
        "the spectrum may not be this star's "
        "(a bright neighbour, glare from a very bright star, or a wrong name)"
    )


def luminosity_class_note(
    catalog_spectral_type: str | None,
    classified_type: str | None,
    closest_giant: tuple[str, float] | None = None,
) -> str:
    """Explain the type of a star the catalog says is not a dwarf.

    The classification compares with main-sequence references only, because
    a slitless spectrum at this resolution cannot tell luminosity classes
    apart (see `GIANT_REFERENCE_SPECTRAL_TYPES`). So a catalog giant's type
    is the dwarf that looks most alike, and this note says so, and says which
    giant reference is closest.

    Parameters
    ----------
    catalog_spectral_type : `str`, optional
        The star's catalog spectral type, such as "K3II".
    classified_type : `str`, optional
        The type matched from the spectrum, such as "K7V".
    closest_giant : `tuple` [`str`, `float`], optional
        The closest giant reference and its score (relative RMS), when it
        has been worked out.

    Returns
    -------
    note : `str`
        The note, or an empty string when the catalog gives no giant class
        (I, II or III) or no type was matched.
    """
    catalog_class = luminosity_class(catalog_spectral_type)
    if not is_catalog_giant(catalog_spectral_type) or not classified_type or classified_type == "Unknown":
        return ""
    note = (
        f"the catalog gives this star luminosity class {catalog_class} ({catalog_spectral_type}), "
        f"but the type above is the closest main-sequence reference ({classified_type})"
    )
    if closest_giant is not None:
        giant_type, giant_rms = closest_giant
        note += f"; the closest giant or supergiant reference is {giant_type} (score {giant_rms:.2f})"
    return note + ". A slitless spectrum cannot reliably tell giants from dwarfs"


def colour_disagreement_note(catalog_b_minus_v: float | None, synthetic_colour: float | None) -> str:
    """Warn when the spectrum's colour is far from the catalog's.

    Parameters
    ----------
    catalog_b_minus_v : `float`, optional
        The star's catalog B-V, from SIMBAD.
    synthetic_colour : `float`, optional
        The B-V estimated from the spectrum by `synthetic_b_minus_v`.

    Returns
    -------
    note : `str`
        The warning, or an empty string when either colour is missing, or
        they are within `COLOUR_DISAGREEMENT_MAGNITUDES`. Also empty when
        the catalog colour is redder than `MAXIMUM_CALIBRATED_B_MINUS_V`,
        because the map is not calibrated there.
    """
    if catalog_b_minus_v is None or synthetic_colour is None:
        return ""
    if not (np.isfinite(catalog_b_minus_v) and np.isfinite(synthetic_colour)):
        return ""
    if catalog_b_minus_v > resolve(MAXIMUM_CALIBRATED_B_MINUS_V).value:
        return ""
    difference = synthetic_colour - catalog_b_minus_v
    if abs(difference) <= resolve(COLOUR_DISAGREEMENT_MAGNITUDES).value:
        return ""
    direction = "redder" if difference > 0 else "bluer"
    return (
        f"the spectrum is {abs(difference):.1f} mag {direction} than the catalog colour "
        f"(B-V {catalog_b_minus_v:.2f}, spectrum about {synthetic_colour:.2f}): the spectrum may not be "
        "this star's (a bright neighbour, glare from a very bright star, or a wrong name)"
    )


def compare_to_catalog(
    catalog_spectral_type: str | None,
    classified_type: str | None,
    closest_giant: tuple[str, float] | None,
    catalog_b_minus_v: float | None,
    synthetic_colour: float | None,
) -> CatalogComparison:
    """Build the full catalog comparison for one classified spectrum.

    Parameters
    ----------
    catalog_spectral_type : `str`, optional
        The star's catalog spectral type, when known.
    classified_type : `str`, optional
        The type matched from the spectrum, or "Unknown".
    closest_giant : `tuple` [`str`, `float`], optional
        The closest giant reference and its score, when the catalog calls
        this star a giant and that lookup was done.
    catalog_b_minus_v : `float`, optional
        The star's catalog B-V, from SIMBAD.
    synthetic_colour : `float`, optional
        The B-V estimated from the spectrum (see `synthetic_b_minus_v`),
        or `None` when it could not be measured.

    Returns
    -------
    comparison : `CatalogComparison`
        The structured comparison; see that class for what each field means.
    """
    is_luminosity_uncertain = bool(
        is_catalog_giant(catalog_spectral_type) and classified_type and classified_type != "Unknown"
    )
    # Spectrum colour minus catalog colour, in magnitudes (positive means
    # the spectrum is redder).
    b_minus_v_difference_mag = None
    if catalog_b_minus_v is not None and synthetic_colour is not None:
        if np.isfinite(catalog_b_minus_v) and np.isfinite(synthetic_colour):
            if catalog_b_minus_v <= resolve(MAXIMUM_CALIBRATED_B_MINUS_V).value:
                b_minus_v_difference_mag = float(synthetic_colour - catalog_b_minus_v)

    return CatalogComparison(
        spectral_type_note=catalog_disagreement_note(catalog_spectral_type, classified_type),
        is_luminosity_class_uncertain=is_luminosity_uncertain,
        luminosity_class_note=luminosity_class_note(catalog_spectral_type, classified_type, closest_giant),
        closest_giant_type=closest_giant[0] if closest_giant is not None else None,
        closest_giant_rms=closest_giant[1] if closest_giant is not None else None,
        b_minus_v_difference_mag=b_minus_v_difference_mag,
        colour_note=colour_disagreement_note(catalog_b_minus_v, synthetic_colour),
    )


def compare_analysis_to_catalog(
    analysis: SpectrumAnalysis,
    wavelength_angstrom: np.ndarray,
    catalog_spectral_type: str | None,
    catalog_b_minus_v: float | None,
    resolution_profile: ResolutionProfile | None = None,
    response_corrected_intensity_errors: Sequence[float] | np.ndarray | None = None,
) -> CatalogComparison | None:
    """Compare one finished analysis with the star's catalog entry.

    This reads the analysis and the catalog values and returns a comparison to
    record for quality. It never changes the analysis.

    Parameters
    ----------
    analysis : `SpectrumAnalysis`
        The result of `analyze_spectrum` for this spectrum.
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms, as given to
        `analyze_spectrum`.
    catalog_spectral_type : `str`, optional
        The star's catalog spectral type, when known.
    catalog_b_minus_v : `float`, optional
        The star's catalog B-V colour, when known.
    resolution_profile : `ResolutionProfile`, optional
        The profile given to `analyze_spectrum`. It is used to blur the giant
        references the same way as the classification did.
    response_corrected_intensity_errors : `Sequence` [`float`], optional
        The errors given to `analyze_spectrum`, for the giant references'
        reduced chi-square.

    Returns
    -------
    comparison : `CatalogComparison` or `None`
        The comparison, or `None` when nothing was classified (there is
        nothing to compare).
    """
    classification = analysis.classification
    classified_type = str(classification["spectral_type"])
    if classified_type == "Unknown":
        return None
    corrected_intensity = (
        None
        if analysis.response_corrected_intensity is None
        else np.asarray(analysis.response_corrected_intensity, dtype=float)
    )
    # For a star the catalog calls a giant, also find the closest giant
    # reference, so the note can say what the spectrum looks like once the
    # (unreliable) luminosity class is set aside.
    closest_giant = None
    if corrected_intensity is not None and is_catalog_giant(catalog_spectral_type):
        giant_result = classify_spectral_type(
            np.asarray(wavelength_angstrom, dtype=float),
            corrected_intensity,
            resolution_element_angstrom=analysis.resolution_element_angstrom,
            reference_types=GIANT_REFERENCE_SPECTRAL_TYPES,
            excluded_windows_angstrom=classification["excluded_windows_angstrom"],  # type: ignore[arg-type]
            resolution_profile=resolution_profile,
            intensity_errors=(
                None
                if response_corrected_intensity_errors is None
                else np.asarray(response_corrected_intensity_errors, dtype=float)
            ),
        )
        giant_rms = giant_result["classification_rms"]
        if giant_result["spectral_type"] != "Unknown" and isinstance(giant_rms, int | float):
            closest_giant = (str(giant_result["spectral_type"]), float(giant_rms))
    return compare_to_catalog(
        catalog_spectral_type,
        classified_type,
        closest_giant,
        catalog_b_minus_v,
        analysis.synthetic_b_minus_v,
    )


def record_gaia_reddening(
    reddening: ReddeningEstimate | None, classified_type: str | None
) -> ReddeningRecord | None:
    """Record Gaia's reddening for a star, beside the type measured here.

    The reddening is Gaia's, not this spectrum's. It is only recorded, for the
    later check of whether a reddening fitted from the spectra agrees with it.
    It was not removed from the spectrum: the classification used the observed
    spectrum, so the record's dereddened type is empty and its type shift is
    `None`.

    Parameters
    ----------
    reddening : `ReddeningEstimate`, optional
        The star's catalog colour excess, when Gaia has one.
    classified_type : `str`, optional
        The type measured from the spectrum, or "Unknown".

    Returns
    -------
    record : `ReddeningRecord` or `None`
        Gaia's E(B-V), its source and the type measured here, or `None` when
        there is no catalog reddening.
    """
    if reddening is None:
        return None
    return ReddeningRecord(
        ebv=reddening.ebv,
        ebv_source=reddening.source,
        gaia_source_id="" if reddening.gaia_source_id is None else str(reddening.gaia_source_id),
        observed_best_type="" if not classified_type or classified_type == "Unknown" else classified_type,
        dereddened_best_type="",
        type_shift_steps=None,
    )
