"""Runs the standard analyses on one extracted spectrum.

Both the spectroscopy pipeline (when a spectrum is first extracted) and
the recompute script (when stored spectra are re-analyzed) need the same
steps: compare an already response-corrected spectrum with the reference
spectra, and test for the named absorption features and emission lines.
Keeping them here means the two can never drift apart. Removing the
instrument's own tilt happens before this, alongside the
quantum-efficiency correction (see `pre_processing.instrument_response`).

The analysis reads the spectrum alone. It takes no catalog value: not the
star's catalog type, its catalog colour, its catalog reddening or its catalog
object kind. Comparing the result with the catalog happens afterward, in
`post_processing.compare_to_catalog`, and never changes a measured value.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import ExtinctionCorrection
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    ResolutionProfile,
    resolve_resolution_element_angstrom,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_line_detector import (
    AIRGLOW_LINE_GROUPS,
    HYDROGEN_LINE_GROUPS,
    NEBULA_LINE_GROUPS,
    VERDICT_NEBULA_LIGHT,
    detect_emission_lines,
    detects_only_hydrogen_lines,
    is_emission_line_source,
    line_half_width_angstrom,
    mark_lines_within_resolution,
    refuse_nebula_light_lines,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_redshift import (
    EmissionRedshift,
    measure_emission_redshift,
)
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import DetectionLimits
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    NEIGHBOR_DOMINATED_SHARE,
    blurred_reference_spectrum,
    classify_spectral_type,
    emission_line_star_type_range,
    reported_spectral_type,
    type_range_and_class_probability,
    unclassified_result,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    BALMER_FEATURE_FOR_LINE_GROUP,
    EMISSION_ONLY_FEATURES,
    FLAG_EMISSION_IS_AIRGLOW,
    FLAG_EMISSION_NEEDS_EXTENDED_SOURCE,
    FLAG_EMISSION_NEEDS_HOT_STAR,
    FLAG_EMISSION_ON_NEIGHBOR_LIGHT,
    HOT_STAR_EMISSION_LINE_TYPES,
    KIND_EMISSION,
    MINIMUM_EMISSION_HEIGHT,
    MINIMUM_REPORTED_DEPTH,
    NAMED_FEATURES,
    VERDICT_DETECTED,
    VERDICT_INCONCLUSIVE,
    VERDICT_NOT_COVERED,
    VERDICT_NOT_MEASURABLE,
    VERDICT_POSSIBLE,
    center_search_tolerance_angstrom,
    detect_named_features,
    measure_template_feature_depth,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
    MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE,
    MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION,
    MINIMUM_SPECTRUM_SIGNAL_TO_NOISE,
    estimate_usable_range_signal_to_noise,
)
from astrometricslib.pipelines.spectroscopy.processing.synthetic_colour import synthetic_b_minus_v
from astrometricslib.pipelines.spectroscopy.processing.titanium_oxide_band import (
    is_band_missing_for_m_type,
    measure_titanium_oxide_index,
    titanium_oxide_feature_entry,
)


@dataclass(frozen=True)
class SpectrumAnalysis:
    """What the standard analyses found in one spectrum.

    Attributes
    ----------
    classification : `dict`
        The result of `classify_spectral_type` (or an "Unknown" result
        saying why no classification was made).
    features : `list` [`dict`]
        The result of `detect_named_features`.
    response_applied : `bool`
        Whether an instrument response was removed before classifying.
    resolution_element_angstrom : `float`
        How much the instrument blurred this spectrum, in Angstroms. Both
        the classification and the feature tests were run at this width.
    is_resolution_measured : `bool`
        `True` when the resolution came from this spectrum's own trail
        width, `False` when the fixed fallback was used.
    signal_to_noise : `float` or `None`
        How strongly the spectrum stands out from its own scatter (see
        `estimate_usable_range_signal_to_noise`), `None` when it could not be
        judged.
    response_corrected_intensity : `list` [`float`] or `None`
        The spectrum with the instrument's own tilt removed (see
        `apply_instrument_response`) -- the same brightness values the
        classifier compared against reference spectra. This is the
        physically meaningful "normalized flux" for display and for
        measuring line depths; `None` when no instrument response was
        available or applied (`response_applied` is `False`), in which
        case a caller should fall back to QE-corrected or raw counts and
        say so, rather than label them "normalized".
    extinction_correction : `dict` or `None`
        Whether the airmass extinction correction was applied to
        `response_corrected_intensity`, and the target and reference
        airmasses (see `ExtinctionCorrection.as_dict`). `None` when the
        caller did not try the correction.
    synthetic_b_minus_v : `float` or `None`
        The B-V colour measured from the spectrum itself (see
        `synthetic_colour`), in magnitudes. `None` when the spectrum was not
        classified, so the colour was not tried, or when it could not be
        measured.
    emission_redshift : `EmissionRedshift` or `None`
        The redshift of an emission-line source (see
        `emission_redshift.measure_emission_redshift`), with its error, or
        the reason no number was given. `None` when the spectrum is not an
        emission-line source, so no redshift was tried.
    """

    classification: dict[str, object]
    features: list[dict[str, object]]
    response_applied: bool
    resolution_element_angstrom: float
    is_resolution_measured: bool
    signal_to_noise: float | None = None
    emission_lines: list[dict[str, object]] = field(default_factory=list)
    is_emission_line_source: bool = False
    response_corrected_intensity: list[float] | None = None
    extinction_correction: dict[str, object] | None = None
    synthetic_b_minus_v: float | None = None
    emission_redshift: EmissionRedshift | None = None


# An emission line is left out of the classification over this many resolution
# elements either side of where it was measured. A line the instrument has
# blurred is down to 0.2% of its height at 1.5 of its own widths, but a real
# emission line is wider than the instrument's blur: gamma Cas's H-alpha
# measured about 80 A across against a 50 A resolution element, so the window
# is two resolution elements (100 A, 2.9 sigma of that line) either side to
# leave under 2% of its height in the comparison. Checked on that one star.
EMISSION_EXCLUSION_HALF_WIDTH_RESOLUTION_ELEMENTS = TunedParameter(
    name="spectroscopy.emission_exclusion_half_width_resolution_elements",
    default=2.0,
    unit="× resolution",
    description=(
        "An emission line is left out of the classification over this many resolution elements either side."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D45",
)


# The emission-line detector's verdict words, which the star's emission lines
# (see `_emission_lines_from_features`) share.
EMISSION_LINE_NOT_SEEN = "not_seen"
EMISSION_LINE_NOT_COVERED = "not_covered"


def hold_back_emission_on_neighbor_light(
    features: list[dict[str, object]], neighbor_share: float | None
) -> None:
    """Lower an emission bump when the spectrum is mostly a neighbor's.

    A spectrum whose box light is mostly another star's (`neighbor_share` at
    or above `NEIGHBOR_DOMINATED_SHARE`, the same limit that withholds its
    stellar type) is not this star's light, so a bump in it says nothing about
    this star. Its detected or possible emission bumps become
    `VERDICT_INCONCLUSIVE` with `FLAG_EMISSION_ON_NEIGHBOR_LIGHT`. Of the 76
    detected or possible emission bumps stored on 2026-12-20, 12 sat on
    spectra at or above 0.5 (He I 5876, [O III], [S II], He II and
    hydrogen bumps alike), among them every forbidden or helium line of those
    spectra.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`; changed in place.
    neighbor_share : `float` or `None`
        The estimated neighbor share of the box light, or `None` when
        unknown (nothing is held back then).
    """
    if neighbor_share is None or neighbor_share < resolve(NEIGHBOR_DOMINATED_SHARE).value:
        return
    for feature in features:
        if feature.get("kind") == KIND_EMISSION and feature["verdict"] in (
            VERDICT_DETECTED,
            VERDICT_POSSIBLE,
        ):
            feature["verdict"] = VERDICT_INCONCLUSIVE
            flags = list(feature.get("flags") or [])  # type: ignore[call-overload]
            flags.append(FLAG_EMISSION_ON_NEIGHBOR_LIGHT)
            feature["flags"] = flags


def gate_emission_lines_without_feature_analysis(
    lines: list[dict[str, object]], has_wide_trail: bool, neighbor_share: float | None
) -> list[dict[str, object]]:
    """Hold back the emission lines of a spectrum that skips the feature test.

    A faint spectrum, or one with too few usable samples, returns the
    emission-line detector's raw lines. The star rules the full analysis
    applies did not run on them, so a one-sample spike or the sky's own glow
    was stored as the star's emission (2026-12-20: [Ar III] on an M 27 field
    star, [O III] and He II on M 57, M 13 and Albireo field stars, [O I] 6300
    on a Vega field star). This applies the rules that need no star type.
    Each detected or possible line becomes `VERDICT_INCONCLUSIVE` with a flag
    that says why when:

    - the target is not extended and the line is not hydrogen: forbidden
      lines are tested only on glowing gas
      (`FLAG_EMISSION_NEEDS_EXTENDED_SOURCE`), and helium lines need the
      star's own type, which this spectrum has not
      (`FLAG_EMISSION_NEEDS_HOT_STAR`);
    - the line is [O I] 6300, the night sky's glow, on a point source
      (`FLAG_EMISSION_IS_AIRGLOW`). On an extended target it only gets the
      flag, because a nebula does shine in that line;
    - the spectrum is mostly a neighbor's light
      (`hold_back_emission_on_neighbor_light`).

    Parameters
    ----------
    lines : `list` [`dict`]
        The entries from `detect_emission_lines`.
    has_wide_trail : `bool`
        `True` when the pipeline measured the target as extended.
    neighbor_share : `float` or `None`
        The estimated neighbor share of the box light.

    Returns
    -------
    gated : `list` [`dict`]
        Copies of the entries; the input is not changed.
    """
    limit = resolve(NEIGHBOR_DOMINATED_SHARE).value
    on_neighbor_light = neighbor_share is not None and neighbor_share >= limit
    gated: list[dict[str, object]] = []
    for entry in lines:
        copied = dict(entry)
        gated.append(copied)
        if copied["verdict"] not in ("detected", "possible"):
            continue
        members = [str(member) for member in copied["members"]]  # type: ignore[attr-defined]
        flags: list[str] = []
        if all(member in AIRGLOW_LINE_GROUPS for member in members):
            flags.append(FLAG_EMISSION_IS_AIRGLOW)
            holds_back = not has_wide_trail
        elif not has_wide_trail and any(member not in HYDROGEN_LINE_GROUPS for member in members):
            helium_only = all(member in HOT_STAR_EMISSION_LINE_TYPES for member in members)
            flags.append(FLAG_EMISSION_NEEDS_HOT_STAR if helium_only else FLAG_EMISSION_NEEDS_EXTENDED_SOURCE)
            holds_back = True
        else:
            holds_back = False
        if on_neighbor_light:
            flags.append(FLAG_EMISSION_ON_NEIGHBOR_LIGHT)
            holds_back = True
        if flags:
            copied["flags"] = flags
        if holds_back:
            copied["verdict"] = VERDICT_INCONCLUSIVE
    return gated


def _hold_helium_emission_to_own_type(
    features: list[dict[str, object]],
    wavelength_angstrom: np.ndarray,
    corrected_intensity: np.ndarray | None,
    resolution_element_angstrom: float,
    resolution_profile: ResolutionProfile | None,
    response_corrected_intensity_errors: np.ndarray | None,
) -> None:
    """Apply the own-type rule to helium bumps, typing the star only if needed.

    Typing is the slow step, and a helium bump is rare, so the star is typed
    here only when one is detected or possible. That type leaves out every
    other emission line (not the helium ones) and is used for the rule alone;
    the final type is made afterwards with all the emission left out.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`; changed in place.
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    corrected_intensity : `numpy.ndarray` or `None`
        The response-corrected spectrum, or `None` when there is none.
    resolution_element_angstrom : `float`
        The spectrum's resolution element, in Angstroms.
    resolution_profile : `ResolutionProfile` or `None`
        How the blur changes along the spectrum.
    response_corrected_intensity_errors : `numpy.ndarray` or `None`
        The errors of `corrected_intensity`.
    """
    helium_hits = [
        feature
        for feature in features
        if str(feature["feature"]) in HOT_STAR_EMISSION_LINE_TYPES
        and feature.get("kind") == KIND_EMISSION
        and feature["verdict"] in (VERDICT_DETECTED, VERDICT_POSSIBLE)
    ]
    if not helium_hits:
        return
    classification: dict[str, object] | None = None
    if corrected_intensity is not None:
        other_windows, _ = _emission_windows(
            [feature for feature in features if feature not in helium_hits], resolution_element_angstrom
        )
        classification = classify_spectral_type(
            wavelength_angstrom,
            corrected_intensity,
            resolution_element_angstrom=resolution_element_angstrom,
            excluded_windows_angstrom=other_windows,
            resolution_profile=resolution_profile,
            intensity_errors=response_corrected_intensity_errors,
        )
    demote_helium_emission_on_cool_stars(features, classification)


def _emission_windows(
    features: list[dict[str, object]], resolution_element_angstrom: float
) -> tuple[list[tuple[float, float]], list[str]]:
    """Find the windows of the emission lines the feature test found.

    Emission fills the lines a star of its type shows in absorption, so
    comparing the star with the reference spectra there would make it look
    like a different type. Only emission that is detected or possible counts,
    and so does a line the sky bands show too (nebula light), which is in the
    star's own box all the same.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`.
    resolution_element_angstrom : `float`
        The instrument's resolution element, in Angstroms.

    Returns
    -------
    windows : `list` [`tuple` [`float`, `float`]]
        The (low, high) window around each emission line, in Angstroms.
    names : `list` [`str`]
        The short names of those lines, for example ``"H-alpha"``.
    """
    half_width = (
        resolve(EMISSION_EXCLUSION_HALF_WIDTH_RESOLUTION_ELEMENTS).value * resolution_element_angstrom
    )
    windows: list[tuple[float, float]] = []
    names: list[str] = []
    for feature in features:
        if feature.get("kind") != KIND_EMISSION or feature["verdict"] not in (
            VERDICT_DETECTED,
            VERDICT_POSSIBLE,
            VERDICT_NEBULA_LIGHT,
        ):
            continue
        centre = float(feature["measured_wavelength_angstrom"])  # type: ignore[arg-type]
        windows.append((centre - half_width, centre + half_width))
        names.append(str(feature["feature"]).split("(")[-1].strip(")"))
    return windows, names


def _shows_emission(features: list[dict[str, object]]) -> bool:
    """Say whether the star shows an emission line worth an "e".

    A star that does is an emission-line star, such as a Be star: a star
    with Balmer emission over its own absorption spectrum. One measurement
    decides it: the feature test's hydrogen bump (H-alpha or H-beta) is
    detected or possible. A possible bump is a maybe, so the "e" it gives is
    a maybe too; the spectrum's features table shows which verdict the bump
    has. The emission-line detector does not have to agree.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`.

    Returns
    -------
    shows_emission : `bool`
        `True` when a Balmer emission feature counts. A line the sky bands
        show too (nebula light) does not.
    """
    balmer_names = set(BALMER_FEATURE_FOR_LINE_GROUP.values())
    return any(
        _is_found_by_feature_test(feature) for feature in features if str(feature["feature"]) in balmer_names
    )


def _refuse_nebula_light_on_feature_bumps(
    detector_lines: list[dict[str, object]],
    features: list[dict[str, object]],
    wavelength_angstrom: np.ndarray,
    lower_band_level: np.ndarray,
    upper_band_level: np.ndarray,
    half_width_angstrom: float,
    resolution_element_angstrom: float,
    star_intensity: np.ndarray,
) -> list[dict[str, object]]:
    """Refuse nebula light in the lines only the feature test found.

    A star's emission lines are the feature test's bumps, but the nebula-light
    test first ran on the emission-line detector's own lines. A bump the
    feature test calls detected or possible while the detector does not (its
    line model is narrower and its limits differ) was never compared with the
    sky bands, so nebula light in a field star's box was listed as the star's
    emission (M 27 and M 57, 2026-12-20). Each such line is compared with the
    bands the same way, using the detector's fit of the line.

    Parameters
    ----------
    detector_lines : `list` [`dict`]
        The entries from `detect_emission_lines`, after
        `refuse_nebula_light_lines`.
    features : `list` [`dict`]
        The results of `detect_named_features`.
    wavelength_angstrom : `numpy.ndarray`
        The wavelength grid shared by the star and the bands.
    lower_band_level, upper_band_level : `numpy.ndarray`
        The sky level of each band beside the trail, on the same grid.
    half_width_angstrom : `float`
        The half-width the detector used for the star.
    resolution_element_angstrom : `float`
        The spectrum's resolution element, in Angstroms.
    star_intensity : `numpy.ndarray`
        The star's brightness the lines were fitted on.

    Returns
    -------
    lines : `list` [`dict`]
        A copy of `detector_lines`; a line the feature test found and the
        bands show too has the verdict nebula light and the bands' keys.
    """
    by_name = {str(feature["feature"]): feature for feature in features}
    candidates = []
    for line in detector_lines:
        feature = by_name.get(BALMER_FEATURE_FOR_LINE_GROUP.get(str(line["line"]), str(line["line"])))
        if (
            feature is not None
            and feature.get("kind") == KIND_EMISSION
            and feature["verdict"] in (VERDICT_DETECTED, VERDICT_POSSIBLE)
            and line["verdict"] not in (VERDICT_DETECTED, VERDICT_POSSIBLE, VERDICT_NEBULA_LIGHT)
            and "members" in line
            and "amplitude" in line
        ):
            candidates.append({**line, "verdict": feature["verdict"]})
    if not candidates:
        return detector_lines
    refused = {
        str(line["line"]): line
        for line in refuse_nebula_light_lines(
            candidates,
            wavelength_angstrom,
            lower_band_level,
            upper_band_level,
            half_width_angstrom,
            resolution_element_angstrom=resolution_element_angstrom,
            star_intensity=star_intensity,
        )
        if line["verdict"] == VERDICT_NEBULA_LIGHT
    }
    return [refused.get(str(line["line"]), line) for line in detector_lines]


def _emission_lines_from_features(
    features: list[dict[str, object]], detector_lines: list[dict[str, object]]
) -> list[dict[str, object]]:
    """Give a star's emission lines from the feature test's bump measurements.

    Each line the emission-line detector names (`NEBULA_LINE_GROUPS`) that the
    feature test ran on gets one entry (a point source is tested for
    hydrogen only, so its list holds H-beta and H-alpha), in the detector's
    layout, read from the feature test's entry for
    that line: the Balmer lines from their named feature, every other line
    from its `EMISSION_ONLY_FEATURES` entry. The verdict is the feature
    test's: detected and possible stay, a bump that is not there (or, for a
    Balmer line, a dip that stood out more) is ``"not_seen"``, a line the
    test could not measure is ``"not_measurable"`` and one the spectrum does
    not reach is ``"not_covered"``.

    The detector's one refusal is kept. A line the detector found in the sky
    bands too is nebula light, so its feature entry and its line get the
    verdict ``"nebula_light"``, with the bands that show it.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`; a nebula-light entry is
        changed in place.
    detector_lines : `list` [`dict`]
        The entries from `detect_emission_lines`, after
        `refuse_nebula_light_lines`.

    Returns
    -------
    lines : `list` [`dict`]
        One entry per group of `NEBULA_LINE_GROUPS`, in that order. Each
        also has ``"source"`` (``"feature_test"``), and a covered one
        ``"significance"`` and ``"depth"``.
    """
    by_name = {str(feature["feature"]): feature for feature in features}
    refused = {
        str(member): line
        for line in detector_lines
        if line["verdict"] == VERDICT_NEBULA_LIGHT
        for member in line["members"]  # type: ignore[attr-defined]
    }
    lines: list[dict[str, object]] = []
    for name, members in NEBULA_LINE_GROUPS:
        feature = by_name.get(BALMER_FEATURE_FOR_LINE_GROUP.get(name, name))
        rest_wavelengths = [rest for rest, _ in members]
        line: dict[str, object] = {
            "line": name,
            "members": [name],
            "rest_wavelengths_angstrom": rest_wavelengths,
            "is_blend": False,
            "second_order_ghost_angstrom": 2.0 * min(rest_wavelengths),
            "source": "feature_test",
        }
        lines.append(line)
        if feature is None:
            # A line the feature test did not run on this spectrum (the nebula
            # lines are not tested on a point source) is not listed: it was
            # never looked for, which is not "not covered" or "not seen".
            lines.pop()
            continue
        if feature["verdict"] == VERDICT_NOT_COVERED:
            line["verdict"] = EMISSION_LINE_NOT_COVERED
            continue
        verdict = str(feature["verdict"])
        if verdict == VERDICT_NOT_MEASURABLE:
            line["verdict"] = VERDICT_NOT_MEASURABLE
            continue
        if feature.get("kind") != KIND_EMISSION:
            # A Balmer line whose dip stood out more than its bump.
            line["verdict"] = EMISSION_LINE_NOT_SEEN
            continue
        line["verdict"] = (
            verdict if verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE) else EMISSION_LINE_NOT_SEEN
        )
        line["significance"] = feature.get("significance")
        line["depth"] = feature.get("depth")
        if verdict in (VERDICT_DETECTED, VERDICT_POSSIBLE) and name in refused:
            line["verdict"] = VERDICT_NEBULA_LIGHT
            feature["verdict"] = VERDICT_NEBULA_LIGHT
            for key in ("nebula_light_bands", "nebula_light_significance"):
                line[key] = feature[key] = refused[name][key]
    return lines


# The classes from hottest to coolest, for reading the hot end of a type range.
_CLASS_ORDER = "OBAFGKM"


def _hottest_class_letter(classification: dict[str, object], shows_hydrogen_emission: bool) -> str | None:
    """Give the hottest class the star's own measured type allows.

    The hot end of the star's 68% type range, the range the star's record
    reports. A star that shows hydrogen emission has its range widened one
    class hotter (see `emission_line_star_type_range`), because the emission
    disc makes the continuum read cooler. A star without it keeps the range
    as measured.

    Parameters
    ----------
    classification : `dict`
        The result of `classify_spectral_type`, with its ``spectral_type``
        and ``ranked_types``.
    shows_hydrogen_emission : `bool`
        `True` when the star shows its own hydrogen emission.

    Returns
    -------
    letter : `str` or `None`
        The hottest class letter among the best reference and the early end of
        the type range, or `None` when the star has no measured type.
    """
    best = classification.get("spectral_type")
    if not best or best == "Unknown":
        return None
    labels = [str(best)]
    type_range, _ = type_range_and_class_probability(classification.get("ranked_types") or [])  # type: ignore[arg-type]
    if type_range is not None:
        labels.append(
            (emission_line_star_type_range(type_range) if shows_hydrogen_emission else type_range)[0]
        )
    letters = [label[0] for label in labels if label[0] in _CLASS_ORDER]
    return min(letters, key=_CLASS_ORDER.index) if letters else None


def demote_helium_emission_on_cool_stars(
    features: list[dict[str, object]], classification: dict[str, object] | None
) -> None:
    """Hold a helium emission bump to the star's own measured type.

    A point-source star is tested for He I 5876 and He II 4686 emission
    (`HOT_STAR_EMISSION_LINE_TYPES`), but only a hot star shows them. On a
    cool star the same bump is a sodium D shoulder or an artifact (the F, G, K
    and M stars of 2026-12-20). A detected or possible helium bump on a star
    whose hottest allowed class is not in the line's list becomes
    `VERDICT_INCONCLUSIVE` with `FLAG_EMISSION_NEEDS_HOT_STAR`. No catalog
    type is read: the star's own measured type decides.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`; changed in place.
    classification : `dict` or `None`
        The star's own classification, or `None` when it has none (every
        helium bump is then held back).
    """
    letter = (
        None if classification is None else _hottest_class_letter(classification, _shows_emission(features))
    )
    for feature in features:
        allowed = HOT_STAR_EMISSION_LINE_TYPES.get(str(feature["feature"]))
        if (
            allowed is None
            or feature.get("kind") != KIND_EMISSION
            or feature["verdict"] not in (VERDICT_DETECTED, VERDICT_POSSIBLE)
        ):
            continue
        if letter is None or letter not in allowed:
            feature["verdict"] = VERDICT_INCONCLUSIVE
            feature["flags"] = [*(feature.get("flags") or []), FLAG_EMISSION_NEEDS_HOT_STAR]  # type: ignore[misc]


def _is_found_by_feature_test(feature: dict[str, object]) -> bool:
    """Say whether the feature test found an emission bump.

    Parameters
    ----------
    feature : `dict`
        One result of `detect_named_features`.

    Returns
    -------
    is_found : `bool`
        `True` for an emission bump that is detected or possible.
    """
    return feature.get("kind") == KIND_EMISSION and feature["verdict"] in (
        VERDICT_DETECTED,
        VERDICT_POSSIBLE,
    )


# Classes (the letter of the reported type) hot enough that the G band cannot
# be there.
CLASSES_WITHOUT_G_BAND = ("O", "B", "A")

# The name of the G band in `NAMED_FEATURES`.
_G_BAND_NAME = "G band (CH)"


def withhold_g_band_from_hot_stars(
    features: list[dict[str, object]], spectral_type: str
) -> list[dict[str, object]]:
    """Leave the G band out of the features of an O, B or A star.

    Why the G band is not reported for hot stars
    --------------------------------------------
    The G band is an absorption band of the CH molecule (carbon bonded to
    hydrogen) near 4300 Angstroms. A molecule is held together by a bond, and
    CH's bond holds only about 3.5 eV of energy. In a hot atmosphere, fast
    collisions and strong starlight break molecules apart, so CH survives only
    in cooler stars. The band is strong in G and K stars (which is where its
    name comes from) and starts to show in the cooler F stars. Above about
    7,500 K (types O, B and A) there is no CH to absorb, and hydrogen lines
    dominate the spectrum (they are strongest in A stars).

    A dip near 4300 Angstroms in such a star is therefore not the G band. It
    is the wing of H-gamma (4340 Angstroms, only 40 Angstroms away, closer than
    this instrument can separate) or a dip left by the continuum fit. So the
    row is left out, as a row for a line the spectrum never reaches is: a
    feature that was not tested for this star has no verdict. It is not
    `not_detected`, which would claim the band was looked for and found
    absent. H-gamma keeps its own row and its own verdict. If H-gamma had
    named the G band as sharing its dip, that label is cleared, because the
    G band row no longer exists.

    Source: OpenStax, Astronomy 2e, section 17.3 "The Spectra of Stars (and
    Brown Dwarfs)": molecules appear only in the spectra of the cooler
    classes, and the hydrogen lines peak in A stars. The book does not name
    the G band itself; the CH origin and the dissociation limit come from
    stellar-atmosphere physics.

    Evidence that prompted the rule (survey of 773 stored spectra on the
    copy, 2026-12-17): detected or possible G band rows appeared in B and A
    stars, among them HD 5797 (B8V), HD 5777 (A5III), HD 5513 (B9V), BD+60 114
    and gam Cas (HD 5394, B0.5IVe, with a 2% dip that is an artifact).

    The type used is the star's own, from the shape of its spectrum. The
    classifier compares the shape against reference stars and reads no lines,
    so using the type to judge a line does not feed back into the type. A
    spectrum with no type ("Unknown") keeps its G band row, and so do F, G, K
    and M stars.

    Parameters
    ----------
    features : `list` [`dict`]
        The results of `detect_named_features`.
    spectral_type : `str`
        The reported type of the star, such as ``"A0"``, ``"Be"`` or
        ``"Unknown"``.

    Returns
    -------
    features : `list` [`dict`]
        `features` unchanged for a star that is not O, B or A; otherwise a
        copy without the G band row.
    """
    if spectral_type[:1] not in CLASSES_WITHOUT_G_BAND:
        return features
    kept = [dict(entry) for entry in features if entry.get("feature") != _G_BAND_NAME]
    for entry in kept:
        if entry.get("blended_with") == _G_BAND_NAME:
            entry["blended_with"] = None
    return kept


def mark_features_expected_by_best_fit(
    classification: dict[str, object],
    features: list[dict[str, object]],
    emission_lines: list[dict[str, object]],
    wavelength_angstrom: np.ndarray,
    resolution_element_angstrom: float,
    resolution_profile: ResolutionProfile | None,
    zero_point_uncertainty_angstrom: float | None,
    emission_half_width_angstrom: float,
) -> None:
    """Say, for each feature, whether the best-fit reference spectrum shows it.

    The reference is the one the classifier ranked first, blurred to this
    spectrum's resolution exactly as the classifier compared it. Each feature
    is measured on that reference with the dip measurement the feature test
    uses (`measure_template_feature_depth`). The reference shows the feature
    when the depth, in the feature's own direction, reaches the feature
    test's own floor for that direction: `MINIMUM_REPORTED_DEPTH` for a dip
    (absorption) and `MINIMUM_EMISSION_HEIGHT` for a bump
    (emission), below which the feature test calls a bump the spectrum's own
    ripple. The references hold no emission lines, so an emission line is
    expected only where a reference's own shape (such as the gap between two
    absorption lines or the peaks between TiO bands) stands that high.

    This is only an interpretation stored beside each entry as
    ``"expected_by_best_fit"``. The titanium oxide band is not handled here: it
    carries its own answer (see `_titanium_oxide_band_entry`). The note changes
    no verdict, no type and no window. The value is `None` when the star has no
    type, or the reference does not cover the feature.

    Parameters
    ----------
    classification : `dict`
        The result of `classify_spectral_type`.
    features : `list` [`dict`]
        The entries from `detect_named_features`; changed in place.
    emission_lines : `list` [`dict`]
        The entries from `detect_emission_lines`; changed in place.
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    resolution_element_angstrom : `float`
        The spectrum's resolution element, in Angstroms.
    resolution_profile : `ResolutionProfile` or `None`
        How the resolution changes along the spectrum, as given to the
        classifier.
    zero_point_uncertainty_angstrom : `float` or `None`
        The uncertainty of the wavelength zero point, which sets how far the
        feature test searches for each center.
    emission_half_width_angstrom : `float`
        The half-width the emission lines were fitted with, in Angstroms.
    """
    ranked_types = classification.get("ranked_types") or []
    template: tuple[np.ndarray, np.ndarray] | None = None
    if ranked_types:
        template = blurred_reference_spectrum(
            str(ranked_types[0]["spectral_type"]),
            resolution_element_angstrom,
            resolution_profile,  # type: ignore[index]
        )
    minimum_dip_depth = resolve(MINIMUM_REPORTED_DEPTH).value
    minimum_bump_height = resolve(MINIMUM_EMISSION_HEIGHT).value
    tolerance = center_search_tolerance_angstrom(
        np.sort(np.asarray(wavelength_angstrom, dtype=float)), zero_point_uncertainty_angstrom
    )
    named = {str(feature["name"]): feature for feature in (*NAMED_FEATURES, *EMISSION_ONLY_FEATURES)}

    def expected(rest_wavelength: float, half_window: float, is_emission: bool) -> bool | None:
        """Say whether the best-fit reference shows one feature.

        Returns
        -------
        shown : `bool` or `None`
            Whether it does, or `None` when that cannot be told.
        """
        if template is None:
            return None
        depth = measure_template_feature_depth(
            template[0],
            template[1],
            rest_wavelength,
            half_window,
            resolution_element_angstrom,
            tolerance,
            is_emission=is_emission,
        )
        if depth is None:
            return None
        return bool(depth >= (minimum_bump_height if is_emission else minimum_dip_depth))

    for entry in features:
        definition = named.get(str(entry.get("feature")))
        if definition is None or entry.get("verdict") == VERDICT_NOT_COVERED:
            entry["expected_by_best_fit"] = None
            continue
        is_emission = entry.get("kind") == KIND_EMISSION
        entry["expected_by_best_fit"] = expected(
            float(definition["wavelength_angstrom"]),  # type: ignore[arg-type]
            float(definition["window_angstrom"]),  # type: ignore[arg-type]
            is_emission,
        )
    for line in emission_lines:
        rest_wavelengths = [float(value) for value in line.get("rest_wavelengths_angstrom") or []]  # type: ignore[attr-defined]
        if line.get("verdict") == VERDICT_NOT_COVERED or not rest_wavelengths:
            line["expected_by_best_fit"] = None
            continue
        line["expected_by_best_fit"] = expected(
            float(np.mean(rest_wavelengths)), emission_half_width_angstrom, True
        )


def _titanium_oxide_band_entry(
    classification: dict[str, object],
    wavelength_angstrom: np.ndarray,
    response_corrected_intensity: np.ndarray | None,
    errors: np.ndarray | None,
    resolution_element_angstrom: float,
    resolution_profile: ResolutionProfile | None,
    sample_correlation: Sequence[float],
) -> dict[str, object]:
    """Measure the titanium oxide band and mark a type M that lacks it.

    The band is an index of the star's own brightness (see
    `titanium_oxide_band`); the type plays no part in measuring or finding
    it. When the reported type is M and the band is clearly missing,
    ``classification["is_titanium_oxide_band_missing"]`` is set to `True`.
    The type stays as it is and no other type is suggested: the index does
    not say what such a star is instead.

    Parameters
    ----------
    classification : `dict`
        The result of `classify_spectral_type` with the reported type;
        changed in place.
    wavelength_angstrom : `numpy.ndarray`
        The spectrum's wavelengths, in Angstroms.
    response_corrected_intensity : `numpy.ndarray` or `None`
        The response-corrected brightness, not-a-number where another star's
        light was in the box.
    errors : `numpy.ndarray` or `None`
        The 1-sigma error of each `response_corrected_intensity` value.
    resolution_element_angstrom : `float`
        The spectrum's resolution element, in Angstroms.
    resolution_profile : `ResolutionProfile` or `None`
        How the resolution changes along the spectrum.
    sample_correlation : `Sequence` [`float`]
        The correlation of the noise of samples 1, 2, ... apart.

    Returns
    -------
    entry : `dict`
        The band's entry for the feature results.
    """
    index = measure_titanium_oxide_index(
        wavelength_angstrom, response_corrected_intensity, errors, sample_correlation
    )
    classification["is_titanium_oxide_band_missing"] = str(classification["spectral_type"]).startswith(
        "M"
    ) and is_band_missing_for_m_type(index)
    reference_index = None
    ranked_types = classification.get("ranked_types") or []
    if ranked_types:
        reference_wavelength, reference_flux = blurred_reference_spectrum(
            str(ranked_types[0]["spectral_type"]),  # type: ignore[index]
            resolution_element_angstrom,
            resolution_profile,
        )
        # A reference has no noise: only the scatter between stars counts.
        reference_index = measure_titanium_oxide_index(
            reference_wavelength, reference_flux, np.zeros_like(reference_flux)
        )
    return titanium_oxide_feature_entry(index, reference_index)


# A flagged neighbour is left out of the comparison only when its flux is at
# least this fraction of the target's own -- a neighbour a hundred times
# fainter geometrically overlaps but cannot realistically move the target's
# shape. A neighbour with no known flux (`neighbor_flux_ratio` is `None`) is
# left out anyway: that is the more cautious reading of missing evidence,
# not a measured value. Provisional, no real pair has been checked with this
# threshold yet.
NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO = TunedParameter(
    name="spectroscopy.neighbor_contamination_minimum_flux_ratio",
    default=0.05,
    unit="fraction",
    description=(
        "A flagged neighbour is left out of the comparison only "
        "when its flux is at least this fraction of the target's."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D45",
)


def _neighbor_contamination_windows(
    possible_neighbor_contamination: list[dict[str, float | None]] | None,
) -> list[tuple[float, float]]:
    """Turn flagged neighbour windows into (low, high) pairs worth excluding.

    Parameters
    ----------
    possible_neighbor_contamination : `list` [`dict`], optional
        `SpectrumExtraction.possible_neighbor_contamination` (see
        `find_neighbor_contamination_windows`): every window where another
        known star's position falls inside this star's own reading box,
        each with that neighbour's flux relative to this star's own.

    Returns
    -------
    windows : `list` [`tuple` [`float`, `float`]]
        The windows severe enough to leave out of the comparison (see
        `NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO`).
    """
    neighbor_contamination_minimum_flux_ratio = resolve(NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO).value
    if not possible_neighbor_contamination:
        return []
    windows: list[tuple[float, float]] = []
    for window in possible_neighbor_contamination:
        ratio = window.get("neighbor_flux_ratio")
        if ratio is not None and ratio < neighbor_contamination_minimum_flux_ratio:
            continue
        windows.append((float(window["wavelength_low_angstrom"]), float(window["wavelength_high_angstrom"])))
    return windows


def _measure_redshift(
    zero_order_wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    intensity_errors: np.ndarray | None,
    emission_lines: list[dict[str, object]],
    resolution_element_angstrom: float,
    emission_half_width_angstrom: float,
    lower_band_level: np.ndarray | None,
    upper_band_level: np.ndarray | None,
) -> EmissionRedshift:
    """Measure the redshift of an emission-line source.

    Parameters
    ----------
    zero_order_wavelength_angstrom : `numpy.ndarray`
        The wavelengths on the zero-order scale (no zero-point shift
        applied), in Angstroms.
    intensity : `numpy.ndarray`
        The brightness the emission lines were detected on.
    intensity_errors : `numpy.ndarray` or `None`
        The 1-sigma error of each `intensity` value. `None` gives no
        redshift, with a reason, because its error could not be found.
    emission_lines : `list` [`dict`]
        The lines `detect_emission_lines` found at rest, after the
        nebula-light test.
    resolution_element_angstrom : `float`
        The instrument blur (a FWHM), in Angstroms.
    emission_half_width_angstrom : `float`
        The line box half-width the detector used, in Angstroms.
    lower_band_level, upper_band_level : `numpy.ndarray` or `None`
        The sky level beside the trail, for the nebula-light test.

    Returns
    -------
    redshift : `EmissionRedshift`
        The measurement, or the reason there is no number.
    """
    from astropy import units as u  # lazy: slow to import
    from astropy.nddata import StdDevUncertainty
    from specutils import Spectrum

    errors = np.asarray(intensity_errors, dtype=float) if intensity_errors is not None else None
    if errors is not None and errors.shape != intensity.shape:
        errors = None
    spectrum = Spectrum(
        spectral_axis=zero_order_wavelength_angstrom * u.AA,
        flux=intensity * u.dimensionless_unscaled,
        uncertainty=StdDevUncertainty(errors) if errors is not None else None,
    )
    return measure_emission_redshift(
        spectrum,
        emission_lines,
        resolution_element_angstrom,
        emission_half_width_angstrom,
        zero_point_err_angstrom=None,
        lower_band_level=lower_band_level,
        upper_band_level=upper_band_level,
    )


def analyze_spectrum(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    response_corrected_intensity: np.ndarray | None,
    trail_width_px: Sequence[float] | None = None,
    extraction_box_width_px: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
    possible_neighbor_contamination: list[dict[str, float | None]] | None = None,
    extinction_correction: ExtinctionCorrection | None = None,
    intensity_errors: np.ndarray | None = None,
    response_corrected_intensity_errors: np.ndarray | None = None,
    valid_fraction: float | None = None,
    zero_point_uncertainty_angstrom: float | None = None,
    lower_band_level: np.ndarray | None = None,
    upper_band_level: np.ndarray | None = None,
    applied_zero_point_offset_angstrom: float | None = None,
    has_wide_trail: bool = False,
    detection_limits: DetectionLimits | None = None,
    neighbor_share: float | None = None,
    sample_correlation: Sequence[float] = (),
) -> SpectrumAnalysis:
    """Classify a spectrum and test it for the named absorption features.

    The analysis reads the spectrum only. It takes no catalog value, so a
    star's catalog type, colour, reddening or object kind cannot change any
    number it returns.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        The spectrum's wavelengths, in Angstroms.
    intensity : `np.ndarray`
        The spectrum's brightness. Corrected for the sensor's quantum
        efficiency when one is known.
    response_corrected_intensity : `np.ndarray` or `None`
        `intensity` with the instrument's full response (grating, optics,
        atmosphere) also removed (see
        `pre_processing.instrument_response.apply_instrument_response`),
        or `None` when no instrument response was available or `intensity`
        was not quantum-efficiency corrected to begin with -- the response
        was derived from corrected spectra, so it is only ever applied to
        corrected ones. The caller computes this alongside the
        quantum-efficiency correction, before calling this function; it is
        the same brightness values the classifier compares against
        reference spectra.
    trail_width_px : `Sequence` [`float`], optional
        The width (sigma, in pixels) of the spectrum's trail at each
        sample, lined up one to one with `wavelength_angstrom`. It gives
        this spectrum's own resolution (see `spectral_resolution`); when
        it is missing or unusable, a fixed fallback resolution is used.
    extraction_box_width_px : `float`, optional
        The width, in pixels, of the box the spectrum was extracted from.
        It sets how wide the emission lines are expected to be (see
        `line_half_width_angstrom`); without it the lines are taken to be
        as narrow as the instrument blur, which suits a point source.
    resolution_profile : `ResolutionProfile`, optional
        How the instrument's blur changes along the spectrum (see
        `load_line_spread_profile`). When given, the references are blurred
        by it at each wavelength; the single width from `trail_width_px`
        still sets the feature windows and the counting of independent
        measurements.
    possible_neighbor_contamination : `list` [`dict`], optional
        `SpectrumExtraction.possible_neighbor_contamination` (see
        `find_neighbor_contamination_windows` in `pipeline.py`): windows
        where a different, independently detected star's own known
        position falls inside this star's reading box. Severe ones (see
        `NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO`) are left out of the
        comparison alongside the emission windows, not instead of them --
        the two causes are unrelated and either can apply to the same
        spectrum.
    extinction_correction : `ExtinctionCorrection`, optional
        The record of the airmass extinction correction the caller applied
        to `response_corrected_intensity` (see
        `pre_processing.atmospheric_extinction`). The analysis does not
        apply it; it stores the record in the result so the airmasses and
        the applied or skipped status travel with the spectrum.
    intensity_errors : `np.ndarray`, optional
        The 1-sigma error of each `intensity` value (see
        `pre_processing.intensity_variance`). The feature test uses it to give
        each feature an equivalent width and its error, and to refuse an
        emission bump that is weak on the samples' own errors. It changes no
        verdict of an absorption line.
    response_corrected_intensity_errors : `np.ndarray`, optional
        The 1-sigma error of each `response_corrected_intensity` value. The
        classifier uses it to give each reference a reduced chi-square next to
        its RMS; it changes no ranking, decision or threshold there. The
        titanium oxide band needs it for its own error.
    valid_fraction : `float`, optional
        The share of the trail's samples that were usable (on the image and
        inside the camera's range) when the spectrum was extracted. Below
        `MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION` the absorption features and
        the classification are skipped, like a spectrum below the
        signal-to-noise limit, because too few control windows are left to
        calibrate the feature p-values. `None` (the default) means the share
        is not known, and no skip is made.
    zero_point_uncertainty_angstrom : `float`, optional
        The uncertainty of the zero-point shift already applied to
        `wavelength_angstrom`, in Angstroms. When given, the feature test
        searches only
        `ZERO_POINT_SEARCH_TOLERANCE_UNCERTAINTIES` times that far from each
        rest wavelength. `None` (no shift applied) keeps the wider search.
    lower_band_level, upper_band_level : `numpy.ndarray`, optional
        The sky level of the band before and after the reading box at each
        step, in ADU per pixel, on the same grid as `wavelength_angstrom`.
        When both are given, an emission line the star shares with a band is
        refused as nebula light (see `refuse_nebula_light_lines`). A refused
        line is not counted as detected, so it does not make the star an
        emission-line source. `None` skips the test.
    applied_zero_point_offset_angstrom : `float` or `None`, optional
        The zero-point offset already removed from `wavelength_angstrom`, in
        Angstroms (`shift_wavelengths` subtracts it). The redshift of an
        emission-line source is measured on the scale set by the zero-order
        position alone, so the offset is added back for that step only: the
        zero-point fit slides the lines to rest, which would erase the
        redshift. `None` (the default) means no offset was removed.
    has_wide_trail : `bool`, optional
        `True` when the pipeline measured the target as extended (a wide
        trail, see `pre_processing.extended_trail`). One strongly detected
        line that is not hydrogen and not airglow then makes it glowing gas
        (see `is_emission_line_source`). A point source keeps the two-line
        rule.
    detection_limits : `DetectionLimits`, optional
        The setup's measured "detected" and "possible" significances for the
        absorption-line test. `None` keeps the fixed defaults.
    neighbor_share : `float`, optional
        The pipeline's estimate of the neighbors' share of the star's box
        light (`neighbor_share_estimate`). At or above
        `NEIGHBOR_DOMINATED_SHARE` an emission bump is not reported as
        detected or possible (`hold_back_emission_on_neighbor_light`).
        `None` means unknown and holds nothing back.

    Returns
    -------
    analysis : `SpectrumAnalysis`
        The classification, the feature results and the emission lines.
        A star whose signal-to-noise is below
        `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE` gets an "Unknown" classification
        that says so, and no features or emission lines, unless its emission
        lines make it an emission-line source (see below): the emission test
        runs before this cut, because a spectrum of only emission lines has a
        median near zero and always reads below it. A star between that
        and `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` gets an "Unknown"
        classification and no absorption features or response-corrected
        spectrum, but its emission lines are still tested and reported. The
        signal-to-noise is in the result in both cases. A star whose
        `valid_fraction` is below `MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION` is
        treated the same way as one below the second limit, with a reason
        that names the usable share.
        A spectrum that is an emission-line source (see
        `is_emission_line_source`) is glowing gas, such as a nebula, not one
        star's light. It is not held to the second limit or to the
        usable-share limit, its stellar classification is replaced by an
        "Unknown" result saying so, and the absorption features are left
        empty. Its emission lines are still tested and reported. This is the
        only way an object counts as extended: the spectrum's own emission
        decides, never a catalog label. Its redshift is measured (see
        `SpectrumAnalysis.emission_redshift`).
    """
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    intensity = np.asarray(intensity, dtype=float)

    # How much the instrument blurred THIS spectrum. The classifier and the
    # feature detector both compare the spectrum with sharper reference
    # spectra, so they need to blur the references by the same amount.
    resolution_element_angstrom, is_resolution_measured = resolve_resolution_element_angstrom(
        wavelength_angstrom, trail_width_px
    )

    # Before anything is compared with anything: is there a spectrum at all?
    # A star too faint for the frames leaves only sky noise, and the
    # classifier and the feature detector would still give it an answer.
    signal_to_noise = estimate_usable_range_signal_to_noise(
        wavelength_angstrom, intensity, resolution_element_angstrom
    )
    # The estimate takes the spectrum's median as the signal, and that is
    # about zero for a spectrum that is only emission lines, so glowing gas
    # always fails this cut. The cut is therefore applied after the emission
    # test below, which can still rescue the spectrum (2026-12-17, copy of the
    # real library: M 27 had S/N 0.92 and M 57 0.6, so neither was ever
    # tested for emission lines).
    fails_signal_to_noise_cut = (
        signal_to_noise is not None and signal_to_noise < resolve(MINIMUM_SPECTRUM_SIGNAL_TO_NOISE).value
    )

    # The line tests must read the same samples the plot shows. The stored
    # (plotted) spectrum is the response-corrected one, and it is NaN outside
    # the range where the instrument response is valid (about 4200-8000 A).
    # The brightness passed in here is only corrected for the sensor's
    # quantum efficiency, and it is finite from 3800 A. Its rising blue edge
    # looked like a deep dip, so Ca H&K and H-delta were "detected" below
    # 4207 A where nothing is plotted (2026-12-17, real library: 43 spectra,
    # Ca H&K 13 detected and 13 possible, H-delta 8 and 11; HD 5747 showed
    # Ca H&K at 3902.6 A with depth 0.478). So wherever the corrected
    # spectrum is NaN, the brightness and its errors become NaN too. Both
    # detectors already drop non-finite samples, so a window that loses too
    # many falls to "not covered". With no corrected spectrum nothing changes.
    if response_corrected_intensity is not None:
        outside_response_range = ~np.isfinite(np.asarray(response_corrected_intensity, dtype=float))
        if outside_response_range.shape == intensity.shape and outside_response_range.any():
            intensity = np.where(outside_response_range, np.nan, intensity)
            if intensity_errors is not None:
                intensity_errors = np.where(
                    outside_response_range, np.nan, np.asarray(intensity_errors, dtype=float)
                )

    # Stretches where another star's light is in the box are blanked before
    # any line test reads the spectrum. A line found there is that star's, and
    # the stretch is blanked in the stored spectrum too, so a line "detected"
    # on samples the reader cannot see would have nothing to show for it
    # (2026-12-20: H-alpha detected, depth 0.92, on a star with no stored
    # sample from 6500 to 6630 A). The windows are the ones the classifier
    # already leaves out (see `_neighbor_contamination_windows`).
    contamination_windows = _neighbor_contamination_windows(possible_neighbor_contamination)
    if contamination_windows:
        in_contamination_window = np.zeros(wavelength_angstrom.shape, dtype=bool)
        for window_low, window_high in contamination_windows:
            in_contamination_window |= (wavelength_angstrom >= window_low) & (
                wavelength_angstrom <= window_high
            )
        if in_contamination_window.shape == intensity.shape and in_contamination_window.any():
            intensity = np.where(in_contamination_window, np.nan, intensity)
            if intensity_errors is not None:
                intensity_errors = np.where(
                    in_contamination_window, np.nan, np.asarray(intensity_errors, dtype=float)
                )

    # Emission lines are tested for every spectrum, including a faint one and
    # one below the signal-to-noise cut (see `fails_signal_to_noise_cut`). The
    # emission-line detector was measured on its own, and it keeps working
    # below the absorption-feature limit, so it gets a lower floor than the
    # feature test.
    half_width_angstrom = (
        line_half_width_angstrom(wavelength_angstrom, extraction_box_width_px)
        if extraction_box_width_px is not None
        else resolution_element_angstrom
    )
    emission_half_width_angstrom = max(half_width_angstrom, resolution_element_angstrom)
    emission_lines = detect_emission_lines(
        wavelength_angstrom,
        intensity,
        emission_half_width_angstrom,
        resolution_element_angstrom=resolution_element_angstrom,
    )
    # A line the sky bands show at the same place is the nebula's, not the
    # star's. The bands are tested with the star's own width and resolution.
    if lower_band_level is not None and upper_band_level is not None:
        emission_lines = refuse_nebula_light_lines(
            emission_lines,
            wavelength_angstrom,
            lower_band_level,
            upper_band_level,
            emission_half_width_angstrom,
            resolution_element_angstrom=resolution_element_angstrom,
            star_intensity=intensity,
        )
    is_emission_source = is_emission_line_source(emission_lines, has_wide_trail)
    # A star bright enough to classify whose detected lines are all hydrogen
    # is a star with its own hydrogen emission, such as a Be star (gamma Cas
    # shows H-alpha and H-beta), not glowing gas: a nebula also shines in
    # lines of other atoms. It is classified like any star, and the "e" and
    # the wider type range below say that it shows emission.
    if (
        is_emission_source
        and detects_only_hydrogen_lines(emission_lines)
        and (
            signal_to_noise is None
            or signal_to_noise >= resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value
        )
    ):
        is_emission_source = False

    # Not glowing gas and below the cut: there is no measurable spectrum.
    if fails_signal_to_noise_cut and not is_emission_source:
        return SpectrumAnalysis(
            unclassified_result(
                "no measurable spectrum: the star is too faint here, its signal-to-noise is "
                f"{signal_to_noise:.1f} per resolution element and at least "
                f"{resolve(MINIMUM_SPECTRUM_SIGNAL_TO_NOISE).value:g} is needed"
            ),
            [],
            False,
            resolution_element_angstrom,
            is_resolution_measured,
            signal_to_noise,
        )

    # A star above the cut above but below the feature limit has a continuum,
    # yet too little signal for an absorption line to be found (see
    # `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE`). Its spectrum and its
    # emission lines are kept, and the absorption-feature test, the
    # classification and the response-corrected spectrum are not run. An
    # emission-line source goes on to the glowing-gas branch below as before.
    if (
        signal_to_noise is not None
        and signal_to_noise < resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value
        and not is_emission_source
    ):
        return SpectrumAnalysis(
            unclassified_result(
                "spectrum kept without feature analysis or classification: its signal-to-noise is "
                f"{signal_to_noise:.1f} per resolution element and at least "
                f"{resolve(MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE).value:g} "
                f"is needed to find an absorption line; "
                "emission lines were still tested"
            ),
            [],
            False,
            resolution_element_angstrom,
            is_resolution_measured,
            signal_to_noise,
            gate_emission_lines_without_feature_analysis(emission_lines, has_wide_trail, neighbor_share),
            is_emission_source,
        )

    # A spectrum with too few usable samples (most of the trail ran off the
    # image or out of the camera's range) leaves too few control windows to
    # calibrate the feature p-values (see
    # `MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION`). It is skipped the same way
    # as a faint one, so no star is judged on a p-value without controls.
    if (
        valid_fraction is not None
        and valid_fraction < resolve(MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION).value
        and not is_emission_source
    ):
        return SpectrumAnalysis(
            unclassified_result(
                "spectrum kept without feature analysis or classification: only "
                f"{valid_fraction:.0%} of its samples were usable and at least "
                f"{resolve(MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION).value:.0%} "
                "is needed to calibrate the feature tests on the spectrum's own noise; "
                "emission lines were still tested"
            ),
            [],
            False,
            resolution_element_angstrom,
            is_resolution_measured,
            signal_to_noise,
            gate_emission_lines_without_feature_analysis(emission_lines, has_wide_trail, neighbor_share),
            is_emission_source,
        )

    if is_emission_source:
        # The light is mostly emission lines: glowing gas (a nebula, or a
        # cluster with nebulosity), not one star's. Matching it to a
        # single-star reference gave M 27 (a planetary nebula) G8V, which is
        # meaningless. The absorption-line tests are left empty for the same
        # reason. Its lines are known, so their shift (the redshift) is
        # measured, on the zero-order scale with the zero-point shift undone.
        redshift = _measure_redshift(
            (
                wavelength_angstrom + applied_zero_point_offset_angstrom
                if applied_zero_point_offset_angstrom is not None
                else wavelength_angstrom
            ),
            intensity,
            intensity_errors,
            emission_lines,
            resolution_element_angstrom,
            emission_half_width_angstrom,
            lower_band_level,
            upper_band_level,
        )
        return SpectrumAnalysis(
            unclassified_result(
                "glowing gas: the spectrum is made of emission lines, so a stellar type does not apply"
            ),
            [],
            False,
            resolution_element_angstrom,
            is_resolution_measured,
            signal_to_noise,
            emission_lines,
            True,
            emission_redshift=redshift,
        )

    # Emission is looked for first, because the classification has to leave
    # it out.
    features = detect_named_features(
        wavelength_angstrom,
        intensity,
        resolution_element_angstrom=resolution_element_angstrom,
        resolution_profile=resolution_profile,
        errors=intensity_errors,
        zero_point_uncertainty_angstrom=zero_point_uncertainty_angstrom,
        detection_limits=detection_limits,
        trail_width_px=None if trail_width_px is None else np.asarray(trail_width_px, dtype=float),
        # Only an extended target is tested for the nebula lines. On a point
        # source they were chance outliers, sodium D shoulders and a
        # neighbor's light; only hydrogen emission was real.
        include_nebula_lines=has_wide_trail,
        # The helium lines are tested for a point source too, but are called
        # emission only when the bump passes the measured test and the star's
        # own type is hot (see `demote_helium_emission_on_cool_stars`).
        helium_lines=() if has_wide_trail else tuple(HOT_STAR_EMISSION_LINE_TYPES),
        sample_correlation=sample_correlation,
    )
    hold_back_emission_on_neighbor_light(features, neighbor_share)
    corrected_intensity = (
        None
        if response_corrected_intensity is None
        else np.asarray(response_corrected_intensity, dtype=float)
    )
    _hold_helium_emission_to_own_type(
        features,
        wavelength_angstrom,
        corrected_intensity,
        resolution_element_angstrom,
        resolution_profile,
        response_corrected_intensity_errors,
    )
    if lower_band_level is not None and upper_band_level is not None:
        emission_lines = _refuse_nebula_light_on_feature_bumps(
            emission_lines,
            features,
            wavelength_angstrom,
            lower_band_level,
            upper_band_level,
            emission_half_width_angstrom,
            resolution_element_angstrom,
            intensity,
        )
    # A star's emission lines are the feature test's bump measurements, the
    # same method as its absorption lines. The detector above only decided
    # that this is not glowing gas (and refused nebula light). A line closer
    # to a named absorption feature than the resolution can separate is
    # marked as blended with it, on the line and on its feature entry.
    emission_lines = mark_lines_within_resolution(
        _emission_lines_from_features(features, emission_lines), features, resolution_element_angstrom
    )
    feature_for_line = {
        line_name: BALMER_FEATURE_FOR_LINE_GROUP.get(line_name, line_name)
        for line_name, _ in NEBULA_LINE_GROUPS
    }
    for line in emission_lines:
        if line.get("blended_with"):
            for feature in features:
                if (
                    feature["feature"] == feature_for_line[str(line["line"])]
                    and feature.get("kind") == KIND_EMISSION
                ):
                    existing = feature.get("blended_with")
                    feature["blended_with"] = (
                        f"{existing}, {line['blended_with']}" if existing else line["blended_with"]
                    )
    emission_windows, emission_names = _emission_windows(features, resolution_element_angstrom)
    # Two unrelated causes can each make part of the spectrum untrustworthy
    # for classification -- emission filling an absorption line, and a
    # different star's light landing in the box -- so both sets of windows
    # are excluded together, not one replacing the other.
    excluded_windows = emission_windows + _neighbor_contamination_windows(possible_neighbor_contamination)

    synthetic_colour: float | None = None
    if corrected_intensity is None:
        classification = unclassified_result(
            "no instrument response is available for this camera, so the spectrum cannot be compared"
        )
    else:
        # The classification reads the observed spectrum only. Reddening is
        # not removed first: the dust's effect is judged across all stars
        # (see the reddening check), not taken from a catalog.
        classification = classify_spectral_type(
            wavelength_angstrom,
            corrected_intensity,
            resolution_element_angstrom=resolution_element_angstrom,
            excluded_windows_angstrom=excluded_windows,
            resolution_profile=resolution_profile,
            intensity_errors=response_corrected_intensity_errors,
        )
        if classification["spectral_type"] != "Unknown" and not classification["reason"]:
            synthetic_colour = synthetic_b_minus_v(wavelength_angstrom, corrected_intensity)
            classification["reason"] = (
                f"the {' and '.join(emission_names)} emission was left out of the comparison"
                if emission_names
                else None
            )

    # The reference label stays in `ranked_types`. The reported type is the
    # class letter, with a subtype only when decisive and an "e" for emission
    # (see `reported_spectral_type`).
    has_emission_feature = _shows_emission(features)
    # A typed star that shows its own emission is an emission-line star. Its
    # continuum type is less sure (see `build_classification`).
    classification["is_emission_line_star"] = (
        has_emission_feature and classification["spectral_type"] != "Unknown"
    )
    classification["spectral_type"] = reported_spectral_type(classification, has_emission_feature)
    # The type is known only now, so the G band rule runs after it (see
    # `withhold_g_band_from_hot_stars`).
    features = withhold_g_band_from_hot_stars(features, str(classification["spectral_type"]))
    # Last of all, and read-only for the findings: which features the
    # best-fit reference shows is stored beside each entry as an
    # interpretation.
    mark_features_expected_by_best_fit(
        classification,
        features,
        emission_lines,
        wavelength_angstrom,
        resolution_element_angstrom,
        resolution_profile,
        zero_point_uncertainty_angstrom,
        emission_half_width_angstrom,
    )
    # The band is read on the samples the plot shows: outside the response
    # range and under another star's light, `intensity` is already blank.
    # A spectrum too short for the line tests gets no rows at all.
    if features:
        features.append(
            _titanium_oxide_band_entry(
                classification,
                wavelength_angstrom,
                None
                if corrected_intensity is None
                else np.where(np.isfinite(intensity), corrected_intensity, np.nan),
                response_corrected_intensity_errors,
                resolution_element_angstrom,
                resolution_profile,
                sample_correlation,
            )
        )
    return SpectrumAnalysis(
        classification,
        features,
        corrected_intensity is not None,
        resolution_element_angstrom,
        is_resolution_measured,
        signal_to_noise,
        emission_lines,
        is_emission_source,
        response_corrected_intensity=(
            corrected_intensity.tolist() if corrected_intensity is not None else None
        ),
        extinction_correction=extinction_correction.as_dict() if extinction_correction is not None else None,
        synthetic_b_minus_v=synthetic_colour,
    )
