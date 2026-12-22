"""Finds the bundled reference spectrum a star's spectrum most resembles.

A slitless grating can't resolve spectral lines finely enough to derive a
star's physical properties from first principles, and it can't tell you
a catalog name either. What it can do is compare the overall shape of an
observed spectrum -- continuum slope, Balmer line strength -- against a
library of reference stars and report which one it most resembles.

That comparison only means something after the instrument's own tilt has
been removed (see `instrument_response`). Without it, every reference
correlates 0.95 or better with every star and the "best" match is an
accident of that tilt: a spectrum of Vega (A0V) matched F6V. So this
module expects a spectrum that has already been corrected, compares it
with the references blurred to the instrument's resolution, and scores
each by how far the observation is from the reference once the reference
has been scaled to the same overall brightness (the best-fit scale). It is
a match score (a relative RMS, lower is closer), not a probability that the
star has that type.

`type_range_and_class_probability` turns the scores into a likely range of
types and a chance that the class letter is right. Each reference gets a
weight that falls off as its score rises above the best one; the weights are
scaled so they add up to 1 and are read as probabilities. The fall-off was
fitted so that the range holds the catalog type about 68% of the time on real
spectra (see `TYPE_PROBABILITY_TEMPERATURE`).

The scale is a best fit, not a divide-by-the-median. An earlier version
divided both spectra by their own median and compared them. The median of
a spectrum that falls toward the red sits at one particular wavelength, and
that wavelength moves whenever samples are left out (a different upper
wavelength limit, or the atmospheric mask), so the score, and sometimes the
type, changed for reasons that had nothing to do with the star. On the
Vega-field A stars, leaving out the atmospheric bands moved the median from
6130 A to 5940 A and flipped the best type from A0V to B9V. A best-fit scale
does not depend on any one wavelength.

What the match leaves out
-------------------------
The score is a plain comparison of shapes, so anything the references do not
contain counts against the star, or is absorbed by a wrong type:

* Reddening. The references are not reddened, and dust between us and the
  star tilts the spectrum toward the red. A hot star can then match a cooler
  type, and this is why an O/B/A star's self-determined type commonly comes
  out about one reference step too cool against its catalog type (the
  reference list skips some subtypes, so one step can be two subtypes, as for
  the A stars), even for bright,
  high-signal spectra (Vega included). Three different fixes were tried and
  all failed the same way, which is the real reason reddening is NOT
  modelled rather than an oversight:
  1. (2026-09-26) Fitting a reddening term per reference (Cardelli law,
     R_V = 3.1, E(B-V) from 0 to 1.5). It moved gamma Cas (Navi) and Deneb
     to hot types, but with E(B-V) of 0.36 and 0.42 against about 0.1 from
     the catalog colour, and for Deneb the type was still wrong. The fit
     was trading dust against a missing template.
  2. (2026-09-27) A Gaussian-prior-regularized joint fit of type and a
     shared E(B-V) across all candidates, tried both per-candidate and
     with one E(B-V) shared across the whole ladder. Every prior weight
     tried (0 to 0.4) either let a wrong candidate warp itself toward its
     neighbor's shape (self-match regressions failed) or barely moved
     anything.
  3. (2026-09-27) Coarsening `REFERENCE_SPECTRAL_TYPES` so neighboring
     rungs are far enough apart, in root-mean-square terms, that a
     realistic reddening shift cannot bridge them. Measured directly: the
     median gap between adjacent rungs (about 0.043-0.087, depending on
     resolution) is the same size as the shift a typical E(B-V) of 0.065
     produces (about 0.060), and this barely changes between 25 and 70 A
     resolution, so no safety threshold both prunes enough to matter and
     preserves every named rung a test or a catalog lookup expects.
  All three attempts hit the same wall: at this instrument's resolution, in
  this reference library, interstellar reddening and the difference between
  two neighboring spectral types are the same size and shape of effect, so
  nothing this module can fit or threshold tells them apart. Treat a
  self-determined O/B/A type as reading about one reference step cool of the
  truth, rather than expecting it to be corrected here. The pipeline does not
  correct it from outside either: the reported type always comes from the
  spectrum as observed. When a catalog gives the star's E(B-V), a copy with
  that reddening removed is classified afterward, for comparison only (see
  `post_processing.compare_to_catalog`).
* Airmass. The pipeline removes the atmosphere's dimming, which grows with
  airmass, before it calls this module (`apply_extinction_correction` in
  `pre_processing/atmospheric_extinction.py`). Airmass also could not explain
  the tilts: on the 2026-09-25 spectra it ran from 1.01 to 1.46 (Mirfak),
  too small a range, and in the wrong direction.
* Luminosity class. The ladder is main-sequence only (see
  `GIANT_REFERENCE_SPECTRAL_TYPES`). Deneb (catalog A2Ia) matches A2I best
  at rms 0.036, against 0.063 for its stored A5V, so the class does matter
  for a supergiant; ranking all the classes together mislabelled ordinary
  stars as giants, and it is not done. Against the dwarf ladder a G or K
  giant reads about 3 to 8 subtypes late and an early F giant 2 to 5 early
  (measured on the giant templates; stars only suggest the same).
* Line depth. Observed Balmer lines are shallower than the references' (see
  the limits in `spectrum_extractor`), so a star with strong Balmer lines
  can look like a type with weaker ones.
* Emission. Emission lines are left out of the comparison when the feature
  test finds them at H-alpha or H-beta, but a star with a disc (a Be star
  such as gamma Cas) also has extra light in the continuum, which no
  reference has. Its stored type stayed A3V against a catalog B0IVe.

Read a type here as "the reference this spectrum most resembles at this
resolution", not as a classification of the star.
"""

import csv
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import (
    UNRELIABLE_MATCH_RMS,
    is_rms_gap_ambiguous,
    rms_gap_to_next_class,
    rms_gap_to_second_best,
)
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_mask import atmospheric_band_mask
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    ResolutionProfile,
    blur_sigma_in_samples,
    blur_to_resolution_profile,
)

_TEMPLATE_DIR = Path(__file__).parent.parent / "data"

# The reference spectral types this classifier ships with, drawn from the
# Pickles (1998) stellar flux library (Pickles, A.J. 1998, PASP, 110, 863).
# Each covers 3000-10000 A at 5 A sampling, normalized to 1.0 at 5556 A --
# enough range to capture the Balmer lines and the overall continuum slope
# a low-resolution slitless grating can actually resolve. This is the full
# non-metallicity-variant main-sequence ladder the library offers (every
# single- or double-subtype rung from O5V to M6V), not just a coarse
# sample -- a denser ladder means a star between two rungs has a closer
# template to land on, instead of being forced into a near-tie between
# two rungs five subtypes apart.
REFERENCE_SPECTRAL_TYPES: tuple[str, ...] = (
    "O5V",
    "O9V",
    "B0V",
    "B1V",
    "B3V",
    "B8V",
    "B9V",
    "A0V",
    "A2V",
    "A3V",
    "A5V",
    "A7V",
    "F0V",
    "F2V",
    "F5V",
    "F6V",
    "F8V",
    "G0V",
    "G2V",
    "G5V",
    "G8V",
    "K0V",
    "K2V",
    "K3V",
    "K4V",
    "K5V",
    "K7V",
    "M0V",
    "M1V",
    "M2V",
    "M3V",
    "M4V",
    "M5V",
    "M6V",
)

# Giant, bright-giant and supergiant references from the same Pickles library
# (luminosity classes III, II and I; 56 spectra, downloaded 2026-09-24). They
# are NOT ranked against the main-sequence ladder when a spectrum is
# classified: on 2026-09-24 the best giant beat the best dwarf by at most
# 0.015 in relative RMS for every star with a known catalog class (dwarfs
# Vega +0.002, Alcor -0.001, HD 172149 -0.008; giants HD 183753 +0.006,
# Arcturus +0.014, Albireo A +0.015), so a slitless spectrum at this
# resolution cannot tell the classes apart, and ranking them together
# relabelled dwarfs as "A0III" and "G8I". They are used to look up the
# expected feature depths of a catalog giant, and to name the closest giant
# reference in the note on a catalog giant (see
# `post_processing.compare_to_catalog.luminosity_class_note`).
# `REFERENCE_SPECTRAL_TYPES` stays the ladder that the classification, the
# instrument response and the catalog-type lookup for dwarfs use. The library's
# labels are kept as they are: "B12III" is B1-2 III, "K01II" is K0-1 II and
# "K34II" is K3-4 II. M9III and M10III are left out: the source has small
# negative fluxes near 4700-4800 A for both, and no star here is that late.
GIANT_REFERENCE_SPECTRAL_TYPES: tuple[str, ...] = (
    "A0I",
    "A2I",
    "B0I",
    "B1I",
    "B3I",
    "B5I",
    "B8I",
    "F0I",
    "F5I",
    "F8I",
    "G0I",
    "G2I",
    "G5I",
    "G8I",
    "K2I",
    "K3I",
    "K4I",
    "M2I",
    "B2II",
    "B5II",
    "F0II",
    "F2II",
    "G5II",
    "K01II",
    "K34II",
    "M3II",
    "A0III",
    "A3III",
    "A5III",
    "A7III",
    "B12III",
    "B3III",
    "B5III",
    "B9III",
    "F0III",
    "F2III",
    "F5III",
    "G0III",
    "G5III",
    "G8III",
    "K0III",
    "K1III",
    "K2III",
    "K3III",
    "K4III",
    "K5III",
    "M0III",
    "M1III",
    "M2III",
    "M3III",
    "M4III",
    "M5III",
    "M6III",
    "M7III",
    "M8III",
    "O8III",
)

# Below this many overlapping points, a comparison is too noisy to trust.
_MINIMUM_OVERLAP_POINTS = TunedParameter(
    name="spectroscopy.minimum_overlap_points",
    default=20,
    unit="count",
    description="Below this many overlapping points a classification comparison is too noisy to trust.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D47",
    allowed_range=(5, 300),
    # A sample is a well-matched stored star spectrum.
    minimum_sample=10,
)

# The widest range a comparison can use: where the reference spectra exist,
# which is also the camera's wavelength range (3000-10000 A for the ASI533MM
# Pro). The range actually compared is narrower: the instrument response
# marks the samples it does not cover as unusable (4200-8000 A by default,
# see `instrument_response.DEFAULT_RESPONSE_WAVELENGTH_RANGE_ANGSTROM`), and
# only finite samples are compared.
CLASSIFICATION_WAVELENGTH_RANGE_ANGSTROM = TunedParameter(
    name="spectroscopy.classification_wavelength_range_angstrom",
    default=(3000.0, 10000.0),
    unit="Å",
    description="The widest wavelength range a classification comparison can use.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D47",
    allowed_range=(2500.0, 11000.0),
    # A sample is a well-matched stored star spectrum.
    minimum_sample=10,
)

# The comparison stops at this wavelength even where the range above, the
# instrument response and the spectrum all reach further. Above about 7600 A
# second-order light (blue light that shows up at twice its wavelength, see
# `emission_line_detector.MAXIMUM_FITTED_WAVELENGTH_ANGSTROM`) starts to add
# to the spectrum, and the signal there is weak. Measured on 2026-12-17 on
# the stack of HD 5851 (Navi, catalog type F7V): the signal-to-noise per
# resolution element is about 6 above 7600 A, and the stored flux errors are
# 1.5 to 1.9 times too small against the real scatter, so noise spikes in
# 7500-8000 A count too heavily in the match score. Leaving that band out
# lowered the best relative RMS from 0.099 to 0.071, narrowed the type range
# from F0-G0 to F2-F8 and raised the class probability from 0.674 to 0.761;
# the class letter did not change. One star only, so partly measured. The
# range above and the instrument response are not changed: only this
# comparison stops at 7600 A.
MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM = TunedParameter(
    name="spectroscopy.maximum_classification_wavelength_angstrom",
    default=7600.0,
    unit="Å",
    description="The classification comparison uses no light above this wavelength.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D47",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Navi",),
    allowed_range=(6000.0, 10000.0),
    # A sample is a classified spectrum. This value was checked on one star.
    minimum_sample=1,
)

# The observed spectrum must cover at least this much (in Angstroms) to be
# classified at all. Telling hot stars from cool ones depends on the slope
# across the spectrum, so a short piece (for example the trail of a star
# near the image edge, which only reaches 6800 A) cannot separate them.
# Two thirds of the 3800 A default comparison range (4200-8000 A) is
# required.
MINIMUM_CLASSIFICATION_COVERAGE_ANGSTROM = TunedParameter(
    name="spectroscopy.minimum_classification_coverage_angstrom",
    default=2500.0,
    unit="Å",
    description="The observed spectrum must cover at least this much to be classified.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D47",
    allowed_range=(1000.0, 3600.0),
    # A sample is a well-matched stored star spectrum.
    minimum_sample=10,
)

# The limits that the match scores are checked against live in
# `astrometricslib.models.stellar_source` (`FIT_RMS_FLOOR`, `POOR_FIT_FACTOR`,
# `UNRELIABLE_MATCH_RMS` and `AMBIGUOUS_RMS_GAP`), so the checkpoints and the
# gates all read one value. This module imports `UNRELIABLE_MATCH_RMS` and
# defines none of its own.

_reference_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
# Blurred references, kept for each resolution seen so far. The key is the
# resolution rounded to a whole Angstrom: a spectrum's resolution is
# measured from its own trail width, so it differs a little from one
# spectrum to the next, and blurring 34 references again for every one
# would be wasted work. A 0.5 A difference in blur is far below anything
# the comparison can see.
_blurred_cache: dict[int, dict[str, tuple[np.ndarray, np.ndarray]]] = {}
# Blurred references for the latest few resolution profiles, by the exact
# numbers of the profile. One star blurs them to the same profile several
# times (the zero point, the classification, the deepest-dip check and the
# catalog comparison), and the stored profile is the same for every star.
# A profile that differs in any digit gets its own entry, so a kept copy is
# always exactly what blurring again would give.
_profile_blurred_cache: dict[bytes, dict[str, tuple[np.ndarray, np.ndarray]]] = {}
# How many profiles `_profile_blurred_cache` keeps. It only bounds memory
# (each entry is about 1 MB); it never changes a result.
_PROFILE_BLUR_CACHE_SIZE = 8


_SPECTRAL_LETTER_ORDER = "OBAFGKM"


# The luminosity class in a spectral type such as "K3II", "G8III/IV" or
# "B9.5V": a supergiant (I, Ia, Iab, Ib), bright giant (II), giant (III),
# subgiant (IV) or dwarf (V). The first one named is used.
#
# Shared with `post_processing.compare_to_catalog` (imported from here), which
# uses it to write the luminosity-class note; kept here because
# `is_catalog_giant` (below) is a classification concern, not a
# catalog-comparison one.
_LUMINOSITY_CLASS = re.compile(r"[OBAFGKM]\d+(?:\.\d)?(?:-\d)?\s*(Ia\+?|Iab|Ib|III|II|IV|V|I)(?![IVab])")


def luminosity_class(spectral_type_text: str | None) -> str | None:
    """Read the luminosity class of a spectral type.

    Parameters
    ----------
    spectral_type_text : `str`, optional
        A spectral type such as "K3II" or "A0V".

    Returns
    -------
    luminosity_class : `str` or `None`
        "I" (all supergiants), "II", "III", "IV" or "V", or `None` when the
        text names none.
    """
    match = _LUMINOSITY_CLASS.search(str(spectral_type_text or ""))
    if match is None:
        return None
    return (
        "I"
        if match.group(1).startswith("I") and match.group(1) not in ("II", "III", "IV")
        else match.group(1)
    )


def is_catalog_giant(catalog_spectral_type: str | None) -> bool:
    """Tell whether the catalog calls a star a giant or supergiant.

    Parameters
    ----------
    catalog_spectral_type : `str`, optional
        The star's catalog spectral type, such as "K3II".

    Returns
    -------
    is_giant : `bool`
        `True` for luminosity class I, II or III (not IV or V).
    """
    return luminosity_class(catalog_spectral_type) in ("I", "II", "III")


def _template_position(reference_type: str) -> float:
    """Place a reference label on the ladder, ten steps per letter class.

    Parameters
    ----------
    reference_type : `str`
        A label such as "K3V", "B12III" (B1-2) or "K34II" (K3-4).

    Returns
    -------
    position : `float`
        Steps from the start of O. A two-digit subclass is the average of
        its two digits.
    """
    match = re.match(r"([OBAFGKM])(\d+)", reference_type)
    digits = match.group(2)
    subclass = sum(int(digit) for digit in digits) / len(digits) if len(digits) == 2 else float(digits)
    return _SPECTRAL_LETTER_ORDER.index(match.group(1)) * 10 + subclass


def nearest_reference_type(spectral_type_text: str | None) -> str | None:
    """Find the main-sequence reference closest to a catalog spectral type.

    Catalog types come in many forms ("A0Va", "K0", "B7III",
    "A5V+M3-4V"). The letter and first number are read from the start
    (so for a double star the first, brighter component is used), and the
    closest bundled reference on the O to M main-sequence ladder
    (`REFERENCE_SPECTRAL_TYPES`) is returned. The luminosity class is not
    used: a catalog giant (G8III) maps to the dwarf of the same temperature
    (G8V), never to a giant reference. The curve drawn from it is a
    temperature guide, and the label keeps the catalog's own type.

    Parameters
    ----------
    spectral_type_text : `str` or `None`
        A catalog spectral type.

    Returns
    -------
    reference_type : `str` or `None`
        A label from `REFERENCE_SPECTRAL_TYPES`, or `None` when the text has
        no recognizable letter and number.
    """
    if not spectral_type_text:
        return None
    match = re.match(r"^\s*([OBAFGKM])\s*(\d(?:\.\d)?)", spectral_type_text.strip().upper())
    if match is None:
        return None
    position = _SPECTRAL_LETTER_ORDER.index(match.group(1)) * 10 + float(match.group(2))
    return min(REFERENCE_SPECTRAL_TYPES, key=lambda reference: abs(_template_position(reference) - position))


def _load_reference_template(spectral_type: str) -> tuple[np.ndarray, np.ndarray]:
    """Read one bundled reference spectrum from disk.

    Returns
    -------
    wavelength_angstrom, normalized_flux : `tuple` [`np.ndarray`, `np.ndarray`]
        The reference star's wavelength grid and its flux, normalized to
        1.0 at 5556 A per the source library's convention.
    """
    # .txt, not .csv: this repo's .gitattributes routes *.csv through Git
    # LFS, and CI's checkout doesn't fetch LFS content, so these tiny
    # bundled tables need to stay plain blobs.
    path = _TEMPLATE_DIR / f"{spectral_type.lower()}.txt"
    wavelengths = []
    fluxes = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            wavelengths.append(float(row["wavelength_angstrom"]))
            fluxes.append(float(row["normalized_flux"]))
    return np.array(wavelengths), np.array(fluxes)


def _get_reference_templates() -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Load and cache every bundled reference spectrum.

    Returns
    -------
    templates : `dict`
        Spectral type label mapped to its `(wavelength_angstrom,
        normalized_flux)` arrays, for the main-sequence ladder and the
        giant references.
    """
    if not _reference_cache:
        for spectral_type in (*REFERENCE_SPECTRAL_TYPES, *GIANT_REFERENCE_SPECTRAL_TYPES):
            _reference_cache[spectral_type] = _load_reference_template(spectral_type)
    return _reference_cache


def _get_blurred_templates(
    resolution_element_angstrom: float, resolution_profile: ResolutionProfile | None = None
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Give every reference spectrum blurred to a given resolution.

    The references are much sharper than a grating spectrum, so they are
    blurred to the instrument's resolution before being compared.
    Comparing sharp references with a blurred observation would add a
    mismatch that has nothing to do with the star's type.

    Parameters
    ----------
    resolution_element_angstrom : `float`
        The resolution element to blur to, in Angstroms.
    resolution_profile : `ResolutionProfile`, optional
        How the resolution element changes with wavelength. When given, it
        is used instead of the single width. The copies blurred to the
        latest few profiles are kept (see `_profile_blurred_cache`).

    Returns
    -------
    templates : `dict`
        Spectral type label mapped to `(wavelength_angstrom, flux)`, the
        flux blurred with a gaussian as wide as one resolution element.
    """
    if resolution_profile is not None:
        return _get_profile_blurred_templates(resolution_profile)
    cache_key = round(resolution_element_angstrom)
    if cache_key not in _blurred_cache:
        _blurred_cache[cache_key] = {
            spectral_type: (
                wavelength,
                gaussian_filter1d(
                    flux, blur_sigma_in_samples(float(cache_key), float(np.median(np.diff(wavelength))))
                ),
            )
            for spectral_type, (wavelength, flux) in _get_reference_templates().items()
        }
    return _blurred_cache[cache_key]


def _get_profile_blurred_templates(
    resolution_profile: ResolutionProfile,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Give every reference spectrum blurred to a resolution profile.

    The references share one wavelength grid, so they are blurred together,
    one row each (`blur_to_resolution_profile`); each comes out exactly as
    it would alone. The answer is kept for the latest few profiles.

    Parameters
    ----------
    resolution_profile : `ResolutionProfile`
        How the resolution element changes with wavelength.

    Returns
    -------
    templates : `dict`
        Spectral type label mapped to `(wavelength_angstrom, flux)`. The
        arrays are shared and read-only.
    """
    centres = np.asarray(resolution_profile.wavelength_angstrom, dtype=float)
    values = np.asarray(resolution_profile.resolution_element_angstrom, dtype=float)
    cache_key = centres.size.to_bytes(8, "little") + centres.tobytes() + values.tobytes()
    cached = _profile_blurred_cache.get(cache_key)
    if cached is not None:
        return cached
    references = _get_reference_templates()
    blurred: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    by_grid: dict[bytes, list[str]] = {}
    for spectral_type, (wavelength, _flux) in references.items():
        by_grid.setdefault(wavelength.tobytes(), []).append(spectral_type)
    for spectral_types in by_grid.values():
        wavelength = references[spectral_types[0]][0]
        rows = blur_to_resolution_profile(
            wavelength, np.array([references[label][1] for label in spectral_types]), resolution_profile
        )
        rows.setflags(write=False)
        for row, spectral_type in zip(rows, spectral_types, strict=True):
            blurred[spectral_type] = (wavelength, row)
    # Keep the order of the references, which the callers loop over.
    ordered = {spectral_type: blurred[spectral_type] for spectral_type in references}
    if len(_profile_blurred_cache) >= _PROFILE_BLUR_CACHE_SIZE:
        del _profile_blurred_cache[next(iter(_profile_blurred_cache))]
    _profile_blurred_cache[cache_key] = ordered
    return ordered


def blurred_reference_spectrum(
    spectral_type: str,
    resolution_element_angstrom: float | None = None,
    resolution_profile: ResolutionProfile | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Give one bundled reference spectrum, blurred to the resolution.

    This lets other modules measure the references exactly as the classifier
    compares them.

    Parameters
    ----------
    spectral_type : `str`
        A label from `REFERENCE_SPECTRAL_TYPES` or
        `GIANT_REFERENCE_SPECTRAL_TYPES`.
    resolution_element_angstrom : `float`, optional
        The resolution element to blur to, in Angstroms.
    resolution_profile : `ResolutionProfile`, optional
        How the resolution element changes with wavelength. When given, it
        is used instead of the single width.

    Returns
    -------
    wavelength_angstrom, flux : `tuple` [`np.ndarray`, `np.ndarray`]
        The reference's wavelength grid and its blurred flux.
    """
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    if resolution_profile is not None:
        return _get_profile_blurred_templates(resolution_profile)[spectral_type]
    return _get_blurred_templates(resolution_element_angstrom)[spectral_type]


def _rank_by_rms(
    rms_by_type: dict[str, float],
    correlation_by_type: dict[str, float],
    reduced_chi_square_by_type: dict[str, float] | None = None,
) -> list[dict[str, object]]:
    """Sort the compared types from the closest match to the furthest.

    Parameters
    ----------
    rms_by_type : `dict` [`str`, `float`]
        Each compared type's relative RMS.
    correlation_by_type : `dict` [`str`, `float`]
        Each compared type's Pearson correlation.
    reduced_chi_square_by_type : `dict` [`str`, `float`], optional
        Each compared type's reduced chi-square, for the types that have one.

    Returns
    -------
    ranked_types : `list` [`dict`]
        Every compared type, closest first. Each entry has
        ``"spectral_type"``, ``"rms"`` (the relative root-mean-square
        difference; lower is closer), ``"correlation"`` (the Pearson
        coefficient, kept for comparison; it barely separates types) and
        ``"reduced_chi_square"`` (see `classify_spectral_type`; `None` for a
        type without one). The order follows the RMS alone. The scores are
        not probabilities.
    """
    chi_square = reduced_chi_square_by_type or {}
    ranked = [
        {
            "spectral_type": spectral_type,
            "rms": float(rms),
            "correlation": float(correlation_by_type[spectral_type]),
            "reduced_chi_square": chi_square.get(spectral_type),
        }
        for spectral_type, rms in rms_by_type.items()
    ]
    ranked.sort(key=lambda entry: entry["rms"])
    return ranked


def unclassified_result(reason: str) -> dict[str, object]:
    """Build the result for a spectrum that could not be classified.

    Returns
    -------
    result : `dict`
        An ``"Unknown"`` result carrying the `reason` and empty rankings.
    """
    return {
        "spectral_type": "Unknown",
        "classification_rms": None,
        "rms_gap_to_second_best": None,
        "rms_gap_to_next_class": None,
        "reason": reason,
        "correlation_by_type": {},
        "ranked_types": [],
        "excluded_windows_angstrom": [],
        "reduced_chi_square": None,
        "second_best_reduced_chi_square": None,
        "noise_rms": None,
    }


# The class letter and subtype number at the start of a reference label such
# as "A0V" or "B8V".
_CLASS_AND_SUBTYPE = re.compile(r"^([OBAFGKM])(\d+(?:\.\d)?)")


def reported_spectral_type(classification: dict[str, object], has_emission: bool = False) -> str:
    """Name the type the pipeline reports for a classified spectrum.

    The Star Analyser 200 on the Apertura 75Q gives about 11 Angstroms per
    pixel with a line spread of 42 to 148 Angstroms, too coarse to measure a
    subtype, and luminosity class is not measured. So the type is the class
    letter of the best reference (O, B, A, F, G, K or M). The subtype number is
    added only when the best reference stands clear of the second best:
    `rms_gap_to_second_best` is not below `AMBIGUOUS_RMS_GAP` (the same test as
    `is_rms_gap_ambiguous`). An "e" is added when `has_emission` says the
    star shows an emission line, as in "Be".

    Parameters
    ----------
    classification : `dict`
        The result of `classify_spectral_type`.
    has_emission : `bool`, optional
        Whether a detected or possible emission feature was found for the star.

    Returns
    -------
    spectral_type : `str`
        ``"Unknown"`` for a spectrum that was not classified; otherwise the
        class letter, the subtype number when it is decisive, and ``"e"`` for
        emission, for example ``"A"``, ``"A0"`` or ``"Be"``.
    """
    best_type = str(classification["spectral_type"])
    match = _CLASS_AND_SUBTYPE.match(best_type)
    if best_type == "Unknown" or match is None:
        return best_type
    gap = classification.get("rms_gap_to_second_best")
    is_decisive = is_rms_gap_ambiguous(float(gap) if isinstance(gap, int | float) else None) is False
    return f"{match.group(1)}{match.group(2) if is_decisive else ''}{'e' if has_emission else ''}"


# The share of the probability the type range must hold: 68%, the share
# inside one standard deviation of a normal distribution, the usual meaning of
# a 1-sigma range.
TYPE_RANGE_PROBABILITY = TunedParameter(
    name="spectroscopy.type_range_probability",
    default=0.68,
    unit="fraction",
    description="The share of the type probability the reported type range holds.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-44",
)

# How fast a reference's probability falls as its RMS rises above the best
# reference's. Each main-sequence reference i gets the weight
# exp(-(rms_i / rms_best - 1) / T), with T this value, and the weights are
# scaled to add up to 1. A smaller T gives a narrower range.
#
# First measured on 2026-12-16 (issue #239, step 6): 127 classified spectra
# of 13 targets whose SIMBAD type has a subtype. T was fitted so that the 68%
# range holds the SIMBAD type's nearest reference in 68% of the spectra, each
# target held out of its own fit; the held-out fits gave 0.45 to 0.64, median
# 0.54.
#
# Checked again on 2026-12-16 (issue #239, step 8) on new spectra from the
# stacks: 172 typed spectra with a well-graded SIMBAD type on 10 targets. T
# refitted with each target held out came out at 0.539 for 8 targets and
# 0.453 when M 27 or Navi was held out (0.539 on all the data), so 0.54
# holds. With each target held out, the 68% ranges held the SIMBAD type's
# nearest reference in 67% of the spectra (Wilson 95% interval 60-74%); at
# T = 0.54 they held it in 70% (63-77%). The class probability is
# calibrated: predicted 0.35, 0.51, 0.67 and 0.81 in four bins against 0.40,
# 0.45, 0.67 and 0.81 observed, with a Brier score (the mean squared
# difference between the probability and the outcome) of 0.217 against 0.243
# for a constant rate. The types read about 2 to 3 subtypes late on average;
# that offset is not corrected here. Not checked on data it was not tuned on
# beyond the target hold-out.
#
# The values above were fitted with the comparison range 4200-8000 A. On
# 2026-12-17 the comparison was cut at 7600 A
# (`MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM`), which narrows the scores'
# spread, and T was fitted again with
# `scripts/calibrate_type_probability_temperature.py` on the stored spectra of
# the 14 Star Analyzer targets: 180 typed spectra with a well-graded catalog
# type (81 from SIMBAD, 99 from the offline Skiff catalog, because the library
# copy's stars of 11 targets were matched through Gaia only). T = 0.54 now gave
# a 68% range that held the nearest reference to the catalog type in only 59%
# (52-66%) of the spectra. The fit gave T = 0.73 (0.67 to 0.77 with each target
# held out). At T = 0.73 the ranges held it in 68% (61-74%); with each target
# held out, in 67% (60-74%). The class probability is calibrated: predicted
# 0.30, 0.47, 0.61 and 0.79 in four bins against 0.38, 0.51, 0.60 and 0.78
# observed, with a Brier score of 0.222 against 0.246 for a constant rate.
# The same script on the old range, with the same 14 targets, gave T = 0.56,
# 68% (61-74%) at T = 0.54 and 67% (60-74%) held out, matching the
# 2026-12-16 result (172 spectra on 10 targets: 70% at T = 0.54, 67% held out).
TYPE_PROBABILITY_TEMPERATURE = TunedParameter(
    name="spectroscopy.type_probability_temperature",
    default=0.73,
    unit="fraction of the best RMS",
    description="How fast a reference's probability falls as its RMS rises above the best reference's.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-44",
    status=EvidenceStatus.MEASURED,
    measured_on=(
        "180 typed spectra with a well-graded catalog type (comparison range 4200-7600 A), "
        "calibrate_type_probability_temperature.py, measured 2026-12-17: held-out T 0.67-0.77, "
        "range coverage 68% (61-74), held out 67% (60-74), class probability calibrated "
        "(0.30/0.47/0.61/0.79 predicted, 0.38/0.51/0.60/0.78 observed, Brier 0.222 against 0.246)",
        "Albireo",
        "Alcor",
        "Aldebaran",
        "Alhena",
        "Alnath",
        "Deneb",
        "M 13",
        "M 27",
        "M 57",
        "Mirach",
        "Mirfak",
        "Navi",
        "Schedar",
        "Vega",
    ),
    allowed_range=(0.001, 30.0),
    # A sample is a classified spectrum with a catalog subtype. Below about
    # 30 the coverage of a 68% range is known only to about +-17 points.
    minimum_sample=30,
)


def _reference_probabilities(rms_by_type: dict[str, float]) -> np.ndarray | None:
    """Turn the references' RMS scores into probabilities along the ladder.

    Parameters
    ----------
    rms_by_type : `dict` [`str`, `float`]
        The relative RMS of each compared reference.

    Returns
    -------
    probabilities : `numpy.ndarray` or `None`
        One probability per rung of `REFERENCE_SPECTRAL_TYPES`, in ladder
        order, adding up to 1. A rung that was not compared gets 0. `None`
        when no rung has a finite, positive RMS.
    """
    costs = np.array([rms_by_type.get(label, np.inf) for label in REFERENCE_SPECTRAL_TYPES], dtype=float)
    finite = np.isfinite(costs)
    if not finite.any() or costs[finite].min() <= 0:
        return None
    # The cost is how much worse each reference fits than the best one, as a
    # fraction of the best RMS, so the fall-off does not depend on how bright
    # or how noisy the spectrum is.
    relative = costs / costs[finite].min() - 1.0
    weights = np.zeros_like(relative)
    weights[finite] = np.exp(
        -(relative[finite] - relative[finite].min()) / resolve(TYPE_PROBABILITY_TEMPERATURE).value
    )
    return weights / weights.sum()


def _smallest_run(probabilities: np.ndarray, level: float) -> tuple[int, int]:
    """Find the shortest run of neighboring rungs holding a share of the total.

    Parameters
    ----------
    probabilities : `numpy.ndarray`
        One probability per rung, in ladder order.
    level : `float`
        The share the run must hold, from 0 to 1.

    Returns
    -------
    first, last : `tuple` [`int`, `int`]
        The first and last rung of the run. Of several shortest runs, the
        one holding the most probability is taken, and of runs that hold the
        same, the earliest.
    """
    count = len(probabilities)
    cumulative = np.concatenate([[0.0], np.cumsum(probabilities)])
    # A rounding allowance, so a run that holds the level exactly is not
    # rejected by the last bit of a floating-point sum.
    tolerance = 1e-12
    for width in range(1, count + 1):
        best: tuple[int, int, float] | None = None
        for start in range(count - width + 1):
            mass = float(cumulative[start + width] - cumulative[start])
            if mass >= level - tolerance and (best is None or mass > best[2]):
                best = (start, start + width - 1, mass)
        if best is not None:
            return best[0], best[1]
    return 0, count - 1


def _class_and_subtype(label: str) -> str:
    """Give a reference label without its luminosity class.

    Parameters
    ----------
    label : `str`
        A reference label such as ``"A0V"``.

    Returns
    -------
    spectral_type : `str`
        The class letter and subtype number, such as ``"A0"``.
    """
    match = _CLASS_AND_SUBTYPE.match(label)
    return label if match is None else f"{match.group(1)}{match.group(2)}"


def type_range_and_class_probability(
    ranked_types: Iterable[dict[str, object]],
) -> tuple[tuple[str, str] | None, float | None]:
    """Give the likely range of types and the chance the class letter is right.

    Each main-sequence reference gets a probability from how much worse it
    fits than the best one (see `TYPE_PROBABILITY_TEMPERATURE`). The range is
    the shortest run of neighboring references on the O-to-M ladder that
    holds at least `TYPE_RANGE_PROBABILITY` (68%) of the probability. The
    class probability is the sum of the probability over the references
    that share the best reference's class letter.

    Both read the observed spectrum's scores only; no catalog value enters.

    Parameters
    ----------
    ranked_types : `~collections.abc.Iterable` [`dict`]
        The ``"ranked_types"`` of a `classify_spectral_type` result. Entries
        that are not on the main-sequence ladder are ignored.

    Returns
    -------
    type_range : `tuple` [`str`, `str`] or `None`
        The earliest and latest type of the range, as class letter and
        subtype (such as ``("A0", "A5")``), earlier type first. `None` when
        no reference was compared.
    class_probability : `float` or `None`
        The chance, from 0 to 1, that the class letter of the best reference
        is right. `None` when no reference was compared.
    """
    rms_by_type: dict[str, float] = {}
    for entry in ranked_types:
        rms = entry.get("rms")
        if isinstance(rms, int | float):
            rms_by_type[str(entry.get("spectral_type", ""))] = float(rms)
    probabilities = _reference_probabilities(rms_by_type)
    if probabilities is None:
        return None, None
    first, last = _smallest_run(probabilities, resolve(TYPE_RANGE_PROBABILITY).value)
    best_letter = REFERENCE_SPECTRAL_TYPES[int(np.argmax(probabilities))][0]
    class_probability = float(
        sum(
            probability
            for probability, label in zip(probabilities, REFERENCE_SPECTRAL_TYPES, strict=True)
            if label[0] == best_letter
        )
    )
    type_range = (
        _class_and_subtype(REFERENCE_SPECTRAL_TYPES[first]),
        _class_and_subtype(REFERENCE_SPECTRAL_TYPES[last]),
    )
    return type_range, class_probability


# The most neighboring references a 68% type range may hold before a spectrum
# whose class gap is too small (`is_rms_gap_ambiguous`) and whose best match
# is at either end of the range is left without a type.
# A range of more than three references (O5 to B1 is four) means the scores
# barely tell the hot end of the ladder from the cool end, so a best match at
# the end of it is not a finding. The 2026-12-18 review of 27 spectra
# self-typed O found all 27 failed the class gap (0.001 to 0.018) with ranges
# from O5 to A2, B8 or B1. Of 931 typed spectra, the rule removes the type of
# 26. The limit is a design estimate and was not tuned on data.
MAXIMUM_DECIDED_RANGE_REFERENCES = TunedParameter(
    name="spectroscopy.maximum_decided_range_references",
    default=3,
    unit="references",
    description=("The most references the type range may hold before a best match at its end is dropped."),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D63",
)


# The share of a spectrum's light that one neighbor star may supply before
# the spectrum is left without a type. The share is the pipeline's estimate of
# the neighbors' part of the reading box's light (`neighbor_share_estimate`).
# At half or more, the spectrum is mostly the neighbor's, so a type read from
# it would describe the wrong star. The spectrum and its signal-to-noise are
# kept. Decided by the user on 2026-12-18 as a design estimate; not tuned on
# data. On the library that day it left 102 of 914 typed spectra without one.
NEIGHBOR_DOMINATED_SHARE = TunedParameter(
    name="spectroscopy.neighbor_dominated_share",
    default=0.5,
    unit="fraction",
    description="The neighbor share of a spectrum's light at or above which it stores no type.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D65",
)

# How close another star's zero order may come, as a plain distance in
# pixels, before the two spectra count as a blend and the spectrum is left
# without a type. Stars that close are not separated by this camera, so their
# light is mixed. A neighbor whose trail only partly overlaps is not a blend
# here; the neighbor share (`NEIGHBOR_DOMINATED_SHARE`) covers it. Decided by
# the user on 2026-12-18 as a design estimate; not tuned on data.
BLEND_SEPARATION_PX = TunedParameter(
    name="spectroscopy.blend_separation_px",
    default=3.0,
    unit="px",
    description="The distance between zero orders below which two stars make a blend.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D66",
)


def type_range_reference_count(type_range: tuple[str, str]) -> int:
    """Count the neighboring references a type range holds.

    Parameters
    ----------
    type_range : `tuple` [`str`, `str`]
        The range from `type_range_and_class_probability`, as class letter
        and subtype, earlier type first.

    Returns
    -------
    count : `int`
        The number of rungs of `REFERENCE_SPECTRAL_TYPES` from the first type
        to the last, both included. 1 when a label is not on the ladder.
    """
    labels = [_class_and_subtype(label) for label in REFERENCE_SPECTRAL_TYPES]
    if type_range[0] not in labels or type_range[1] not in labels:
        return 1
    return labels.index(type_range[1]) - labels.index(type_range[0]) + 1


# The spectral classes from hottest to coolest.
_CLASS_LETTERS = "OBAFGKM"


def emission_line_star_type_range(type_range: tuple[str, str]) -> tuple[str, str]:
    """Widen the type range of a star that shows its own emission lines.

    A star with hydrogen emission, such as a Be star, has a disc of gas
    around it. The disc adds red light, so the continuum looks cooler than
    the star is: gamma Cas (catalog B0.5IVe) reads B8 here. The range
    therefore reaches back to the first reference of the next hotter class
    (for a range that starts in B, the first O reference), so it holds a
    star up to about one class hotter than it looks. The cool end stays,
    because the disc does not make a star look hotter. This is a rule of
    thumb checked on gamma Cas only, not a fitted range.

    Parameters
    ----------
    type_range : `tuple` [`str`, `str`]
        The 68% range from `type_range_and_class_probability`, as class
        letter and subtype, earlier type first.

    Returns
    -------
    type_range : `tuple` [`str`, `str`]
        The widened range, earlier type first. A range that starts in class O
        starts at the first O reference.
    """
    early_letter = type_range[0][0]
    letter_index = _CLASS_LETTERS.find(early_letter)
    hotter_letter = _CLASS_LETTERS[max(letter_index - 1, 0)] if letter_index >= 0 else early_letter
    first_of_class = next(
        (label for label in REFERENCE_SPECTRAL_TYPES if label.startswith(hotter_letter)),
        REFERENCE_SPECTRAL_TYPES[0],
    )
    return _class_and_subtype(first_of_class), type_range[1]


def _reduced_chi_square(
    observed_wavelength: np.ndarray,
    observed: np.ndarray,
    observed_errors: np.ndarray,
    template_wavelength: np.ndarray,
    template_flux: np.ndarray,
    scale: float,
    low: float,
    high: float,
    excluded_windows: Sequence[tuple[float, float]],
    exclude_atmospheric_bands: bool,
) -> float | None:
    """Score one scaled reference against the observation with the errors.

    The sum runs over the observed samples (not the reference's finer
    grid), because the sample errors are independent per sample. It uses the
    samples the RMS comparison uses: inside the overlap, outside the
    atmospheric bands and outside the excluded windows. The reference is
    scaled by the scale the RMS found, so this is the chi-square of the same
    residuals, not the smallest chi-square any scale could give.

    Parameters
    ----------
    observed_wavelength : `numpy.ndarray`
        The observed wavelengths, in Angstroms.
    observed : `numpy.ndarray`
        The observed brightness.
    observed_errors : `numpy.ndarray`
        The 1-sigma error of each observed brightness. NaN or zero marks a
        sample without a usable error.
    template_wavelength : `numpy.ndarray`
        The reference's wavelengths, in Angstroms.
    template_flux : `numpy.ndarray`
        The reference's blurred brightness.
    scale : `float`
        The factor that brings the reference to the observation's brightness.
    low, high : `float`
        The comparison range, in Angstroms.
    excluded_windows : `Sequence` [`tuple` [`float`, `float`]]
        Windows to leave out, as (low, high) pairs.
    exclude_atmospheric_bands : `bool`
        Whether to leave out the atmospheric bands.

    Returns
    -------
    reduced_chi_square : `float` or `None`
        The chi-square divided by its degrees of freedom (the sample count
        minus 1 for the fitted scale), or `None` when fewer than
        `_MINIMUM_OVERLAP_POINTS` samples have a usable error.
    """
    keep = (
        (observed_wavelength >= max(low, template_wavelength.min()))
        & (observed_wavelength <= min(high, template_wavelength.max()))
        & np.isfinite(observed_errors)
        & (observed_errors > 0)
    )
    if exclude_atmospheric_bands:
        keep &= ~atmospheric_band_mask(observed_wavelength)
    for window_low, window_high in excluded_windows:
        keep &= (observed_wavelength < window_low) | (observed_wavelength > window_high)
    if keep.sum() < resolve(_MINIMUM_OVERLAP_POINTS).value:
        return None
    template_on_observed = np.interp(observed_wavelength[keep], template_wavelength, template_flux)
    residual = (observed[keep] - scale * template_on_observed) / observed_errors[keep]
    return float(np.sum(residual**2)) / float(keep.sum() - 1)


def _relative_noise_rms(
    comparison_wavelength: np.ndarray,
    observed_wavelength: np.ndarray,
    observed_errors: np.ndarray,
    observed_average: float,
) -> float | None:
    """Measure the spectrum's noise on the samples the RMS comparison used.

    The RMS is taken over a comparison grid, where the observed brightness is
    read by interpolation and then divided by its average. The errors are read
    onto the same grid and divided by the same average, so the noise and the
    RMS are in the same units and cover the same samples.

    Parameters
    ----------
    comparison_wavelength : `numpy.ndarray`
        The wavelengths of the comparison grid, in Angstroms.
    observed_wavelength : `numpy.ndarray`
        The observed wavelengths, in Angstroms, in increasing order.
    observed_errors : `numpy.ndarray`
        The 1-sigma error of each observed brightness. NaN or zero marks a
        sample without a usable error.
    observed_average : `float`
        The average observed brightness on the comparison grid, which the RMS
        is divided by.

    Returns
    -------
    noise_rms : `float` or `None`
        The root-mean-square error divided by `observed_average`, over the
        grid points with a usable error. `None` when fewer than
        `_MINIMUM_OVERLAP_POINTS` of them have one.
    """
    errors_on_grid = np.interp(comparison_wavelength, observed_wavelength, observed_errors)
    usable = np.isfinite(errors_on_grid) & (errors_on_grid > 0)
    if usable.sum() < resolve(_MINIMUM_OVERLAP_POINTS).value:
        return None
    return float(np.sqrt(np.mean(errors_on_grid[usable] ** 2))) / observed_average


def _comparison_grid(
    observed_wavelength: np.ndarray,
    template_wavelength: np.ndarray,
    low: float,
    high: float,
    exclude_atmospheric_bands: bool,
    excluded_windows: Sequence[tuple[float, float]],
) -> np.ndarray | None:
    """Pick the wavelengths where one reference is compared.

    Parameters
    ----------
    observed_wavelength : `np.ndarray`
        The observed wavelengths, in Angstroms.
    template_wavelength : `np.ndarray`
        The reference's wavelengths, in Angstroms.
    low, high : `float`
        The comparison range, in Angstroms.
    exclude_atmospheric_bands : `bool`
        Leave out the wavelengths where Earth's air absorbs light.
    excluded_windows : `Sequence`
        Further (low, high) windows to leave out, in Angstroms.

    Returns
    -------
    common_grid : `np.ndarray` or `None`
        The reference's own wavelengths inside the shared range, with the
        left-out wavelengths removed. `None` when the shared range is
        narrower than `MINIMUM_CLASSIFICATION_COVERAGE_ANGSTROM` or holds
        too few samples to compare.
    """
    overlap_min = max(observed_wavelength.min(), template_wavelength.min(), low)
    overlap_max = min(observed_wavelength.max(), template_wavelength.max(), high)
    if overlap_max - overlap_min < resolve(MINIMUM_CLASSIFICATION_COVERAGE_ANGSTROM).value:
        return None
    common_grid = template_wavelength[
        (template_wavelength >= overlap_min) & (template_wavelength <= overlap_max)
    ]
    if exclude_atmospheric_bands:
        common_grid = common_grid[~atmospheric_band_mask(common_grid)]
    for window_low, window_high in excluded_windows:
        common_grid = common_grid[(common_grid < window_low) | (common_grid > window_high)]
    if len(common_grid) < resolve(_MINIMUM_OVERLAP_POINTS).value:
        return None
    return common_grid


def _best_fit_scale(observed_on_grid: np.ndarray, template_on_grid: np.ndarray) -> float:
    """Find the scale that brings a reference closest to the observation.

    This is the least-squares scale. Unlike dividing each spectrum by its
    median, it does not depend on any one wavelength.

    Parameters
    ----------
    observed_on_grid, template_on_grid : `np.ndarray`
        The observation and the reference, sampled at the same wavelengths.

    Returns
    -------
    scale : `float`
        The number to multiply the reference by.
    """
    return float(np.dot(observed_on_grid, template_on_grid)) / float(
        np.dot(template_on_grid, template_on_grid)
    )


def classify_spectral_type(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    resolution_element_angstrom: float | None = None,
    exclude_atmospheric_bands: bool = True,
    reference_types: Iterable[str] | None = None,
    excluded_windows_angstrom: Sequence[tuple[float, float]] | None = None,
    resolution_profile: ResolutionProfile | None = None,
    intensity_errors: np.ndarray | None = None,
) -> dict[str, object]:
    """Find the bundled reference spectrum a star's spectrum most resembles.

    The observed spectrum must already have had the instrument's response
    removed (see `instrument_response`); this function does not do that,
    and a spectrum that still carries the instrument's tilt gives a
    meaningless answer.

    Each reference, blurred to the instrument's resolution, is compared
    with the observation over `CLASSIFICATION_WAVELENGTH_RANGE_ANGSTROM`, but
    never above `MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM` (7600 A).
    The reference is first scaled to the observation's overall brightness
    with the best-fit (least-squares) scale, so only shape matters. The
    score is the root-mean-square difference between the observation and
    the scaled reference, as a fraction of the observation's average
    brightness: 0.05 means a typical sample is off by 5% of the average.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        The observed spectrum's wavelength grid, in Angstroms.
    intensity : `np.ndarray`
        The observed spectrum's brightness at each wavelength, already
        corrected for the instrument. Arbitrary units are fine; only the
        shape is used.
    resolution_element_angstrom : `float`, optional
        How much the instrument blurs this spectrum, in Angstroms; the
        references are blurred to this width. Defaults to
        `FALLBACK_RESOLUTION_ELEMENT_ANGSTROM`; pass the spectrum's own
        measured value when there is one (see `spectral_resolution`).
    exclude_atmospheric_bands : `bool`, optional
        Leave the wavelengths where Earth's air absorbs light out of the
        comparison (see `atmospheric_mask`), so a dip that comes from the
        air is not counted as a difference between the star and the
        reference. Defaults to `True`.
    reference_types : `Iterable` [`str`], optional
        The references to compare with. Defaults to the main-sequence
        ladder, `REFERENCE_SPECTRAL_TYPES`; pass
        `GIANT_REFERENCE_SPECTRAL_TYPES` to find the closest giant.
    excluded_windows_angstrom : `Sequence`, optional
        Wavelength windows, each a (low, high) pair in Angstroms, to leave
        out of the comparison. Emission lines belong here: the references hold
        absorption, so a star whose Balmer lines are filled with emission
        looks like a different type unless those lines are set aside. The
        windows used are returned in ``"excluded_windows_angstrom"``.
    resolution_profile : `ResolutionProfile`, optional
        How the blur changes along this spectrum. When given, each
        reference is blurred by the resolution element at each wavelength
        instead of by `resolution_element_angstrom` everywhere.
    intensity_errors : `np.ndarray`, optional
        The 1-sigma error of each `intensity` value, in the same units and
        order (see `intensity_variance`). When given, each reference also gets
        a reduced chi-square, stored next to its RMS. The errors never change
        the ranking, the decision or any threshold: those use the RMS alone.

    Returns
    -------
    result : `dict`
        ``"spectral_type"``: the best-matching reference label, or
        ``"Unknown"`` when there was not enough of the spectrum to compare
        (then ``"reason"`` says why).
        ``"classification_rms"``: the best reference's relative
        root-mean-square difference, or `None` when unknown. Lower is
        closer. It is a match score, not a probability.
        ``"rms_gap_to_second_best"``: the second-best reference's RMS minus
        the best one's, in the same RMS units, or `None` when fewer than two
        references were compared. It is a difference in RMS, not a
        probability.
        ``"rms_gap_to_next_class"``: the RMS of the best reference whose
        spectral class letter differs from the best one's, minus the best
        RMS, in the same units, or `None` when no other class was compared.
        ``"correlation_by_type"``: every reference's Pearson correlation.
        ``"ranked_types"``: every compared type, closest first, scored by
        RMS (see `_rank_by_rms`). Each entry also has ``"reduced_chi_square"``,
        or `None` without `intensity_errors`.
        ``"reduced_chi_square"`` and ``"second_best_reduced_chi_square"``: the
        reduced chi-square of the best and of the second-best reference by
        RMS (not the two smallest chi-squares), or `None`. A reduced
        chi-square near 1 means the reference fits within the noise. A value
        far above 1 means the mismatch is larger than the noise, which for a
        bright star is the usual case: the references and the instrument
        response are not exact.
        ``"excluded_windows_angstrom"``: the windows left out of the
        comparison, as (low, high) pairs (empty when there were none).
        ``"noise_rms"``: the spectrum's flux errors as a fraction of its
        average brightness, over the samples of the best reference's RMS
        (`_relative_noise_rms`), or `None` when the spectrum came with no
        usable errors. `poor_fit_limit` turns it into the poor-match limit.
    """
    minimum_overlap_points = resolve(_MINIMUM_OVERLAP_POINTS).value
    minimum_classification_coverage_angstrom = resolve(MINIMUM_CLASSIFICATION_COVERAGE_ANGSTROM).value
    if resolution_element_angstrom is None:
        resolution_element_angstrom = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    intensity = np.asarray(intensity, dtype=float)
    sample_errors = (
        np.full(intensity.shape, np.nan)
        if intensity_errors is None
        else np.asarray(intensity_errors, dtype=float)
    )
    valid = np.isfinite(wavelength_angstrom) & np.isfinite(intensity) & (intensity > 0)
    wavelength_angstrom = wavelength_angstrom[valid]
    intensity = intensity[valid]
    sample_errors = sample_errors[valid]

    low, high = resolve(CLASSIFICATION_WAVELENGTH_RANGE_ANGSTROM).value
    high = min(high, resolve(MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM).value)
    in_range = (wavelength_angstrom >= low) & (wavelength_angstrom <= high)
    if in_range.sum() < minimum_overlap_points:
        return unclassified_result("too few samples inside the comparison range")
    order = np.argsort(wavelength_angstrom)
    wavelength_angstrom = wavelength_angstrom[order]
    intensity = intensity[order]
    sample_errors = sample_errors[order]

    coverage = min(wavelength_angstrom.max(), high) - max(wavelength_angstrom.min(), low)
    if coverage < minimum_classification_coverage_angstrom:
        return unclassified_result(
            f"the spectrum covers only {max(coverage, 0.0):.0f} A, and at least "
            f"{minimum_classification_coverage_angstrom:.0f} A is needed"
        )

    excluded_windows = [
        (float(low_edge), float(high_edge)) for low_edge, high_edge in excluded_windows_angstrom or []
    ]
    rms_by_type: dict[str, float] = {}
    correlation_by_type: dict[str, float] = {}
    reduced_chi_square_by_type: dict[str, float] = {}
    noise_rms_by_type: dict[str, float] = {}
    allowed_types = set(REFERENCE_SPECTRAL_TYPES if reference_types is None else reference_types)
    for spectral_type, (template_wavelength, template_flux) in _get_blurred_templates(
        resolution_element_angstrom, resolution_profile
    ).items():
        if spectral_type not in allowed_types:
            continue
        common_grid = _comparison_grid(
            wavelength_angstrom,
            template_wavelength,
            low,
            high,
            exclude_atmospheric_bands,
            excluded_windows,
        )
        if common_grid is None:
            continue

        observed_on_grid = np.interp(common_grid, wavelength_angstrom, intensity)
        template_on_grid = np.interp(common_grid, template_wavelength, template_flux)
        if np.std(observed_on_grid) == 0 or np.std(template_on_grid) == 0:
            continue
        observed_average = float(np.mean(observed_on_grid))
        if observed_average <= 0 or np.dot(template_on_grid, template_on_grid) <= 0:
            continue

        best_fit_scale = _best_fit_scale(observed_on_grid, template_on_grid)
        difference = observed_on_grid - best_fit_scale * template_on_grid
        rms_by_type[spectral_type] = float(np.sqrt(np.mean(difference**2))) / observed_average
        correlation_by_type[spectral_type] = float(np.corrcoef(observed_on_grid, template_on_grid)[0, 1])
        if intensity_errors is not None:
            noise_rms = _relative_noise_rms(common_grid, wavelength_angstrom, sample_errors, observed_average)
            if noise_rms is not None:
                noise_rms_by_type[spectral_type] = noise_rms
            reduced_chi_square = _reduced_chi_square(
                wavelength_angstrom,
                intensity,
                sample_errors,
                template_wavelength,
                template_flux,
                best_fit_scale,
                low,
                high,
                excluded_windows,
                exclude_atmospheric_bands,
            )
            if reduced_chi_square is not None:
                reduced_chi_square_by_type[spectral_type] = reduced_chi_square

    if not rms_by_type:
        return unclassified_result("no reference overlaps the spectrum enough to compare")

    best_type = min(rms_by_type, key=rms_by_type.get)
    best_rms = rms_by_type[best_type]
    if best_rms > resolve(UNRELIABLE_MATCH_RMS).value:
        return unclassified_result(
            f"no reference matches this spectrum: even the closest ({best_type}) is off by "
            f"{best_rms:.0%} of its brightness, and more than {resolve(UNRELIABLE_MATCH_RMS).value:.0%} "
            "is too far to call a match"
        )
    rms_gap = rms_gap_to_second_best(rms_by_type.values())
    class_gap = rms_gap_to_next_class(rms_by_type.items())
    ranked_types = _rank_by_rms(rms_by_type, correlation_by_type, reduced_chi_square_by_type)
    return {
        "spectral_type": best_type,
        "classification_rms": best_rms,
        "rms_gap_to_second_best": rms_gap,
        "rms_gap_to_next_class": class_gap,
        "reason": None,
        "correlation_by_type": correlation_by_type,
        "ranked_types": ranked_types,
        "excluded_windows_angstrom": excluded_windows,
        "reduced_chi_square": ranked_types[0]["reduced_chi_square"],
        "second_best_reduced_chi_square": ranked_types[1]["reduced_chi_square"]
        if len(ranked_types) > 1
        else None,
        "noise_rms": noise_rms_by_type.get(best_type),
    }


def reference_curve(
    reference_type: str,
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    resolution_element_angstrom: float,
    excluded_windows_angstrom: Sequence[tuple[float, float]] | None = None,
    resolution_profile: ResolutionProfile | None = None,
    exclude_atmospheric_bands: bool = True,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Draw one reference spectrum the way the classifier compared it.

    The reference is blurred to the spectrum's resolution and scaled with the
    same best-fit scale `classify_spectral_type` uses (fitted only where the
    classifier compares: inside its range, without the air's absorption bands
    and the excluded windows). It is then read out at the observed
    wavelengths, so it lies on the observed brightness scale.

    Parameters
    ----------
    reference_type : `str`
        A bundled reference label, such as "F6V" or "K3III".
    wavelength_angstrom, intensity : `np.ndarray`
        The observed spectrum, as given to `classify_spectral_type`.
    resolution_element_angstrom : `float`
        The blur of the observed spectrum, in Angstroms.
    excluded_windows_angstrom : `Sequence`, optional
        The windows `classify_spectral_type` left out of the comparison
        (``"excluded_windows_angstrom"`` of its result).
    resolution_profile : `ResolutionProfile`, optional
        The profile given to `classify_spectral_type`.
    exclude_atmospheric_bands : `bool`, optional
        As in `classify_spectral_type`.

    Returns
    -------
    curve : `tuple` [`np.ndarray`, `np.ndarray`] or `None`
        The observed wavelengths inside the compared range, and the scaled
        reference at them. `None` when the reference is unknown or does not
        overlap the spectrum enough to be compared.
    """
    wavelength_angstrom = np.asarray(wavelength_angstrom, dtype=float)
    intensity = np.asarray(intensity, dtype=float)
    valid = np.isfinite(wavelength_angstrom) & np.isfinite(intensity) & (intensity > 0)
    wavelength_angstrom = wavelength_angstrom[valid]
    intensity = intensity[valid]
    if wavelength_angstrom.size == 0:
        return None
    order = np.argsort(wavelength_angstrom)
    wavelength_angstrom = wavelength_angstrom[order]
    intensity = intensity[order]

    low, high = resolve(CLASSIFICATION_WAVELENGTH_RANGE_ANGSTROM).value
    high = min(high, resolve(MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM).value)
    blurred = _get_blurred_templates(resolution_element_angstrom, resolution_profile)
    if reference_type not in blurred:
        return None
    template_wavelength, template_flux = blurred[reference_type]
    common_grid = _comparison_grid(
        wavelength_angstrom,
        template_wavelength,
        low,
        high,
        exclude_atmospheric_bands,
        [
            (float(window_low), float(window_high))
            for window_low, window_high in excluded_windows_angstrom or []
        ],
    )
    if common_grid is None:
        return None
    observed_on_grid = np.interp(common_grid, wavelength_angstrom, intensity)
    template_on_grid = np.interp(common_grid, template_wavelength, template_flux)
    if np.std(template_on_grid) == 0 or np.dot(template_on_grid, template_on_grid) <= 0:
        return None
    scale = _best_fit_scale(observed_on_grid, template_on_grid)
    overlap_min = max(wavelength_angstrom.min(), template_wavelength.min(), low)
    overlap_max = min(wavelength_angstrom.max(), template_wavelength.max(), high)
    shown = (wavelength_angstrom >= overlap_min) & (wavelength_angstrom <= overlap_max)
    return wavelength_angstrom[shown], scale * np.interp(
        wavelength_angstrom[shown], template_wavelength, template_flux
    )
