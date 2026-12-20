"""Data structures for stars, light curves, and spectroscopy.

This module defines the pure data classes used to track individual stars,
measure how their brightness changes over time, and analyze their light
spectrums.
"""

import math
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, computed_field

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.astropy_fields import AngleField, SkyCoordField, TimeSeriesField, values_equal
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.light_curve import PhotometrySummary, Variability
from astrometricslib.models.spectrum_records import (
    ExtinctionCorrectionRecord,
    SpectralExtractionDiagnostics,
)
from astrometricslib.models.stellar_spectrum import StellarSpectrum
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.iso_text import SettingNumber

# Declares this module's own public surface. Without it, sphinx-automodapi
# documents every imported name too, which is what produced the
# "stub file not found" warnings for re-exports and typing helpers.
__all__ = [
    "DIFFERS_FROM_CATALOG_LETTER_STEPS",
    "AnalysisResult",
    "ExtinctionCorrectionRecord",
    "FileItem",
    "GroupedFrameStat",
    "PlotData",
    "SpectralExtractionDiagnostics",
    "StackChoice",
    "StackConfigurationRef",
    "StellarObject",
    "TargetFilesResponse",
    "VariableCandidate",
    "class_letter_steps_between",
    "has_catalog_magnitude",
    "is_rms_gap_ambiguous",
    "ladder_position",
    "ladder_steps_between",
    "rms_gap_to_next_class",
    "rms_gap_to_second_best",
    "types_differ_on_ladder",
]

_LAZY_PARTS = frozenset({"light_curve", "spectra"})
"""The record parts a star read from storage loads on first use."""

_RECORD_PARTS = (
    "sky",
    "sky_err",
    "sky_job_id",
    "catalog",
    "light_curve",
    "photometry",
    "variability",
    "spectra",
)
"""The record parts two stars are compared by (see `StellarObject.__eq__`)."""

BRIGHTEST_CATALOG_MAGNITUDE = -2.0
"""The brightest value a real catalog magnitude can have. Real apparent
magnitudes stop near -1.5 (Sirius). Photometry stores instrumental magnitudes
(about -10 to -17) in the same field, and those say nothing about how bright
a star looks. Must match BRIGHTEST_CATALOG_MAGNITUDE in
ui/planetariumDisplay/layers/StarOverlay.ts."""


MINIMUM_POINTS_FOR_PERIOD_SEARCH = TunedParameter(
    name="models.minimum_points_for_period_search",
    default=5,
    unit="points",
    description="Fewest light-curve points for which a period search is offered.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D30",
)
"""Fewest brightness measurements the smooth-cycle (Lomb-Scargle) search
accepts. A star with fewer gives no result, so it is not worth searching."""

MINIMUM_POINTS_FOR_TRANSIT_SEARCH = TunedParameter(
    name="models.minimum_points_for_transit_search",
    default=8,
    unit="points",
    description="Fewest light-curve points for which a transit search is offered.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-D30",
)
"""Fewest brightness measurements the repeating-dip (box least squares)
search accepts."""

FIT_RMS_FLOOR = TunedParameter(
    name="models.fit_rms_floor",
    default=0.06,
    unit="relative RMS",
    description="Mismatch between a spectrum and its best reference that remains when noise is negligible.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-45",
    status=EvidenceStatus.MEASURED,
    measured_on=("122 stored spectra with noise under 3%, 15 ZWO fields, 2026-12-19",),
    allowed_range=(0.02, 0.2),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)
"""Systematic-mismatch floor. Unit: relative RMS (the root-mean-square
difference as a fraction of the spectrum's average brightness). Even a spectrum
with no noise does not match its best reference exactly: the references and
the instrument response are not exact. For the bright stars, where noise is
small, this mismatch is all that is left, so it sets how close a fit can be
expected to get. It is the median of sqrt(rms**2 - noise**2) over 122 stored
spectra whose noise was under 3%, with the noise the classifier measures. The
16th to 84th percentile range was 0.038 to 0.101. `poor_fit_limit` combines
it with the spectrum's noise."""

POOR_FIT_FACTOR = TunedParameter(
    name="models.poor_fit_factor",
    default=2.0,
    unit="ratio",
    description="How many times the expected RMS the best match may be before it counts as a poor match.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-46",
    status=EvidenceStatus.MEASURED,
    measured_on=("736 typed spectra, 15 ZWO fields, 2026-12-19",),
    allowed_range=(1.2, 4.0),
    # A sample is a stored star spectrum.
    minimum_sample=50,
)
"""Poor-match factor. Unit: ratio of the best reference's relative RMS to the
expected RMS (`FIT_RMS_FLOOR` and the spectrum's noise added in quadrature).
A spectrum is a poor match ("no good match") when its closest reference is
more than this many times the expected RMS away. On 736 typed spectra the
median ratio was 1.28, the 84th percentile 1.92 and the 95th 2.85, so 2.0 flags
14% of them: a fit four times worse, in chi-square terms, than noise and floor
explain. Survey pipelines set such a cut from their own data in the same way.
Noise dominates the mismatch of a faint star and the systematic floor
dominates a bright one, so one fixed RMS would flag every faint star or pass
every bright misfit; the limit follows the noise instead."""

UNRELIABLE_MATCH_RMS = TunedParameter(
    name="models.unreliable_match_rms",
    default=0.45,
    unit="RMS",
    description="Spectrum fit RMS above which the best match is called unreliable.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-17",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("55 stars from one night's run",),
    allowed_range=(0.2, 1.0),
    # A sample is a stored star spectrum.
    minimum_sample=20,
)
"""No-match limit. Unit: relative RMS, as for `FIT_RMS_FLOOR`. When even
the closest reference is further away than this, the classifier names no type
at all, because the least-bad reference would only invent one. Of 55 stars
classified on 2026-09-24, 19 scored above 0.45, and 18 of those had no catalog
type (they were matched to the wrong part of the sky)."""

AMBIGUOUS_RMS_GAP = TunedParameter(
    name="models.ambiguous_rms_gap",
    default=0.02,
    unit="RMS",
    description="RMS gap between the best and second-best matches below which the match is ambiguous.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-18",
    status=EvidenceStatus.MEASURED,
    measured_on=("bundled reference spectra",),
    allowed_range=(0.005, 0.1),
    # A sample is a neighbouring pair of bundled references.
    minimum_sample=10,
)
"""Ambiguity limit. Unit: relative RMS (a difference between two RMS values,
not a probability). The best match is ambiguous when the second-best
reference is closer to the best one than this, that is, when
`rms_gap_to_second_best` is below this value. 0.02 is the smallest RMS
distance between two neighbouring rungs of the reference ladder (A0V and A2V
are 0.019 apart; the median neighbouring pair is 0.043 apart and the 10th
percentile is 0.024, at resolutions from 25 to 70 Angstroms). A gap below it
means the spectrum cannot prefer one rung over its neighbour even by the
margin that a perfect match to the closest-spaced rung would show. The same
limit is applied to two gaps: `rms_gap_to_second_best` (the subtype level)
and `rms_gap_to_next_class` (the best reference of another spectral class
letter). The run gate fails only on the class-level one."""

DIFFERS_FROM_CATALOG_LETTER_STEPS = TunedParameter(
    name="models.differs_from_catalog_letter_steps",
    default=0.0,
    unit="subtypes",
    description="Class-letter distance beyond which a star differs from its catalog entry.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-19",
    status=EvidenceStatus.MEASURED,
    measured_on=(
        "172 typed spectra with a well-graded SIMBAD type, step 8 of #239, measured 2026-12-16: "
        "same class 59% (Wilson 51-66%), best reference within 1 subtype 19% (14-26%), within 2 "
        "35% (29-43%); Gaia XP not compared (no cached XP spectra)",
        "Albireo",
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
)
"""Catalog-disagreement limit for the run gate. Unit: subtype steps on the
O-to-M ladder, counted by class letter only (ten steps to a letter class).
The limit is 0, so the measured type and the catalog type must have the same
class letter (decision 2026-11-29). The measured type has no subtype to
compare (see `reported_spectral_type`), so one letter apart, such as B to A,
is already a disagreement.

Register entry SPE-19 also records how often the measured type agrees with
the catalog. Measured on 2026-12-16 (issue #239, step 8) on every typed
spectrum from the stacks of the Star Analyzer targets: 581 typed spectra, of
which 172 on 10 targets have a well-graded SIMBAD type (Albireo 23, Deneb 11,
M 13 15, M 27 38, M 57 7, Mirach 16, Mirfak 1, Navi 27, Schedar 20, Vega
14). "Same class" compares the reported class letter; "within 1" and "within
2" compare the best reference subtype with the SIMBAD subtype. The best
reference is the one closest to the spectrum, and no value was tuned on these
stars to pick it, so each target is already held out of its own result (the
only value fitted on them, `TYPE_PROBABILITY_TEMPERATURE`, sets the range and
the probability, not the type). Rates with Wilson 95% intervals (a range for
a rate that stays sensible for small samples), by signal-to-noise ratio
(S/N):

====== === =========== =========== =========== ==============
S/N    n   within 1    within 2    same class  median offset
====== === =========== =========== =========== ==============
< 30     3  0% (0-56)   0% (0-56)  67% (21-94) +6 subtypes
30-60   45  9% (4-21)  20% (11-34) 38% (25-52) +3
60-120  57 21% (12-33) 42% (30-55) 67% (54-78) +2
>= 120  67 25% (16-37) 42% (31-54) 66% (54-76) +2
all    172 19% (14-26) 35% (29-43) 59% (51-66) +2.5
====== === =========== =========== =========== ==============

A positive offset means the measured type is later (cooler) than SIMBAD's.
The 68% type range held the SIMBAD type's nearest reference in 70% (63-77%)
of the spectra. Gaia XP: not compared. No Gaia XP spectra were cached for
these stars (every run logged 0 stars compared), so the agreement with
Gaia XP is not measured."""

LADDER_ORDER = "OBAFGKM"
"""Spectral classes from hottest to coolest."""


def ladder_position(spectral_type: str | None) -> float | None:
    """Place a spectral type on the O-to-M ladder, ten steps to a class.

    Parameters
    ----------
    spectral_type : `str`, optional
        A type such as ``"A3V"``, ``"B9.5V"`` or ``"A5V+M3-4V"``. Only the
        first letter and subtype number are read.

    Returns
    -------
    position : `float` or `None`
        Steps from the start of O (B0 is 10 and M0 is 60), for example 23.0
        for ``"A3V"``. A type with no subtype number counts as subtype 5,
        the middle of its class. `None` for a type that is not on the ladder
        (such as a carbon star).
    """
    trimmed = (spectral_type or "").strip().upper()
    if not trimmed or trimmed[0] not in LADDER_ORDER:
        return None
    digits = ""
    for character in trimmed[1:]:
        if character.isdigit() or (character == "." and digits and "." not in digits):
            digits += character
        else:
            break
    subtype = float(digits.rstrip(".")) if digits else 5.0
    return LADDER_ORDER.index(trimmed[0]) * 10.0 + subtype


def ladder_steps_between(first_type: str | None, second_type: str | None) -> float | None:
    """Measure how far apart two spectral types are on the O-to-M ladder.

    Parameters
    ----------
    first_type, second_type : `str`, optional
        Spectral types such as ``"A3V"`` or ``"K5"`` (see `ladder_position`).

    Returns
    -------
    steps : `float` or `None`
        The signed distance, second position minus first position, in
        subtype steps (ten per letter class). Negative means the second type
        is hotter. `None` when either type is missing or not on the ladder.
    """
    first_position, second_position = ladder_position(first_type), ladder_position(second_type)
    if first_position is None or second_position is None:
        return None
    return second_position - first_position


def class_letter_steps_between(first_type: str | None, second_type: str | None) -> float | None:
    """Measure how far apart two spectral types are by class letter alone.

    The measured type is only a class letter (see `reported_spectral_type`),
    so a subtype it does not give must not count as a difference.

    Parameters
    ----------
    first_type, second_type : `str`, optional
        Spectral types such as ``"A3V"``, ``"B"`` or ``"Be"``.

    Returns
    -------
    steps : `float` or `None`
        Ten steps for each letter class between the two letters, always zero
        or more. `None` when either type is missing or not on the ladder.
    """
    first_letter, second_letter = (
        (spectral_type or "").strip().upper()[:1] for spectral_type in (first_type, second_type)
    )
    if (
        not first_letter
        or not second_letter
        or first_letter not in LADDER_ORDER
        or second_letter not in LADDER_ORDER
    ):
        return None
    return 10.0 * abs(LADDER_ORDER.index(second_letter) - LADDER_ORDER.index(first_letter))


def types_differ_on_ladder(own_type: str | None, catalog_type: str | None) -> bool | None:
    """Say whether two spectral types are further apart than the limit.

    This is the one place that applies `DIFFERS_FROM_CATALOG_LETTER_STEPS`.
    Only the class letters are compared (see `class_letter_steps_between`).

    Parameters
    ----------
    own_type : `str`, optional
        The type measured from the spectrum.
    catalog_type : `str`, optional
        The type the catalog gives.

    Returns
    -------
    differ : `bool` or `None`
        `True` when the types are more than
        `DIFFERS_FROM_CATALOG_LETTER_STEPS` steps apart (so any class
        letter difference). `None` when either type is missing or not on the
        ladder, so there is nothing to compare.
    """
    steps = class_letter_steps_between(own_type, catalog_type)
    return None if steps is None else steps > resolve(DIFFERS_FROM_CATALOG_LETTER_STEPS).value


def rms_gap_to_second_best(rms_values: Iterable[float]) -> float | None:
    """Measure how much better the best reference fits than the runner-up.

    Parameters
    ----------
    rms_values : `Iterable` [`float`]
        The relative RMS of each reference that was compared. Lower is a
        closer match.

    Returns
    -------
    gap : `float` or `None`
        The second-smallest RMS minus the smallest, in relative RMS units.
        This is a difference between two RMS values, not a probability. It
        is 0.0 for a tie. `None` when fewer than two references were
        compared.
    """
    ordered = sorted(float(value) for value in rms_values)
    if len(ordered) < 2:
        return None
    return ordered[1] - ordered[0]


def rms_gap_to_next_class(scores: Iterable[tuple[str, float]]) -> float | None:
    """Measure how much better the best reference fits than the next class.

    The next class is the closest reference whose spectral class letter (the
    O, B, A, F, G, K or M at the start of its label) differs from the best
    reference's letter.

    Parameters
    ----------
    scores : `Iterable` [`tuple` [`str`, `float`]]
        Each compared reference's label (such as ``"G0V"``) and its relative
        RMS. Lower is a closer match.

    Returns
    -------
    gap : `float` or `None`
        The smallest RMS among references of another class, minus the best
        reference's RMS, in relative RMS units. This is a difference between
        two RMS values, not a probability. `None` when no reference of
        another class was compared.
    """
    ordered = sorted((float(rms), label.strip().upper()[:1]) for label, rms in scores)
    if not ordered:
        return None
    best_rms, best_letter = ordered[0]
    other_rms = [rms for rms, letter in ordered[1:] if letter != best_letter]
    return min(other_rms) - best_rms if other_rms else None


def is_rms_gap_ambiguous(gap: float | None) -> bool | None:
    """Say whether an RMS gap is too small to prefer the best reference.

    This is the one place that applies `AMBIGUOUS_RMS_GAP`.

    Parameters
    ----------
    gap : `float`, optional
        The result of `rms_gap_to_second_best`, in relative RMS units.

    Returns
    -------
    is_below_limit : `bool` or `None`
        `True` when the gap is below `AMBIGUOUS_RMS_GAP`. `None` when there
        is no gap (fewer than two references), which is not the same as
        "clearly separated".
    """
    return None if gap is None else gap < resolve(AMBIGUOUS_RMS_GAP).value


def poor_fit_limit(noise_rms: float | None) -> float | None:
    """Give the relative RMS above which a best match counts as a poor match.

    This is the one place that applies `FIT_RMS_FLOOR` and `POOR_FIT_FACTOR`.
    The expected RMS is the floor and the noise added in quadrature.

    Parameters
    ----------
    noise_rms : `float`, optional
        The spectrum's noise as a fraction of its average brightness, over the
        samples the best reference was compared on (relative RMS), or `None`
        when the spectrum has no usable flux errors.

    Returns
    -------
    limit : `float` or `None`
        `POOR_FIT_FACTOR` times the expected RMS. `None` when there is no
        noise value: no fixed number stands in for it.
    """
    if noise_rms is None or not math.isfinite(noise_rms) or noise_rms < 0:
        return None
    expected_rms = math.hypot(resolve(FIT_RMS_FLOOR).value, noise_rms)
    return resolve(POOR_FIT_FACTOR).value * expected_rms


def has_catalog_magnitude(magnitude: object) -> bool:
    """Tell whether a star's magnitude is a real catalog magnitude.

    Parameters
    ----------
    magnitude : `object`
        The star's raw magnitude field. It may be a number, `None`, or an
        empty string.

    Returns
    -------
    bool
        `True` for a finite number at or above `BRIGHTEST_CATALOG_MAGNITUDE`
        that is not exactly zero. `False` for a missing value (`None`,
        ``""``), an instrumental (very negative) value, or zero. Zero is what
        is saved for a star whose catalog gave no magnitude, so it means
        "unknown", not "very bright".
    """
    return bool(
        isinstance(magnitude, int | float)
        and not isinstance(magnitude, bool)
        and math.isfinite(magnitude)
        and magnitude >= BRIGHTEST_CATALOG_MAGNITUDE
        and magnitude != 0
    )


class StellarObject(BaseModel):
    """The record of one star we detected in our images.

    A star record exists only for a star we detected. It holds what we
    measured (where the star is, its light curve, its variability, its
    spectra) and, apart from that, what a catalog says about the star
    (`catalog`). The parts are stored by the library (`StarStore`) in their
    own tables. A star read with `StellarCatalog.get` fills every part;
    `StellarCatalog.query` gives short `StarSummary` rows instead. A part that
    is `None` (or an empty list) has nothing stored.
    """

    model_config = ConfigDict(populate_by_name=True, validate_assignment=True, extra="forbid")

    id: str = Field(default="", alias="id")
    name: str = Field(default="", alias="name")
    target_ids: list[str] = Field(default_factory=list, alias="targetIds")
    # The parts below are kept out of `model_dump`: the backend builds its own
    # transfer shape from them, and astropy tables do not dump to plain values.
    #
    # Where we measured the star, through our plate solution, with the time of
    # the measurement as its ``obstime``. A star record exists only for a star
    # we detected, so a stored star always has it.
    sky: SkyCoordField | None = Field(default=None, exclude=True)
    # The 1-sigma error of `sky`. `None` when it was not recorded.
    sky_err: AngleField | None = Field(default=None, exclude=True)
    # The job that measured `sky`. Empty when it was not recorded.
    sky_job_id: str = Field(default="", exclude=True)
    # What the catalog (SIMBAD or Gaia DR3) says about the star. `None` when
    # no catalog named it.
    catalog: CatalogValues | None = Field(default=None, exclude=True)
    # The star's light curve, one row per frame. `None` when none is stored.
    # A star read from storage loads it on first use.
    light_curve: TimeSeriesField | None = Field(default=None, exclude=True)
    # What was measured around the light curve (sessions, crowding, mean
    # flux, notes).
    photometry: PhotometrySummary | None = Field(default=None, exclude=True)
    # The variability results, one per setup and filter.
    variability: list[Variability] = Field(default_factory=list, exclude=True)
    # The star's spectra, one per Star Analyzer stack. Empty when none is
    # stored; a star read from storage loads them on first use.
    spectra: list[StellarSpectrum] = Field(default_factory=list, exclude=True)
    # Reads `light_curve` and `spectra` the first time one is asked for.
    # Set by the library when it reads the star; `None` otherwise.
    _parts_loader: Any = PrivateAttr(default=None)
    # What the library holds for a star whose parts are not loaded yet:
    # ``{"light_curve": bool, "spectra": bool}``, so the library can tell
    # which stars hold a measurement without loading them. `None` for a star
    # not read from storage.
    _stored_parts: dict[str, bool] | None = PrivateAttr(default=None)
    # The stack keys of the spectra this star was read with, so a save can
    # remove a stored spectrum the star no longer lists.
    _read_spectrum_stacks: frozenset[int] = PrivateAttr(default=frozenset())

    def __eq__(self, other: object) -> bool:
        """Compare two stars by their record parts.

        Two stars are equal when they have the same id, name and targets and
        each record part (``sky``, ``sky_err``, ``sky_job_id``, ``catalog``,
        ``light_curve``, ``photometry``, ``variability`` and ``spectra``) is
        equal by value (tables compared by their columns, units and values). A
        star read from storage loads its light curve and spectra to be
        compared.

        Parameters
        ----------
        other : `object`
            The other value.

        Returns
        -------
        is_equal : `bool`
            `True` when both are stars with the same record parts.
        """
        if not isinstance(other, StellarObject):
            return NotImplemented
        if (self.id, self.name, list(self.target_ids)) != (other.id, other.name, list(other.target_ids)):
            return False
        return all(values_equal(getattr(self, part), getattr(other, part)) for part in _RECORD_PARTS)

    __hash__ = None  # type: ignore[assignment]

    if not TYPE_CHECKING:

        def __getattr__(self, name: str) -> Any:
            """Load the light curve or the spectra the first time one is read.

            Only a star the library read from storage has a loader, and its
            ``light_curve`` and ``spectra`` are then missing from the record
            until here. Any other missing name is handled as usual.

            Parameters
            ----------
            name : `str`
                The attribute asked for.

            Returns
            -------
            value : `Any`
                The attribute's value.
            """
            if name in _LAZY_PARTS:
                private = getattr(self, "__pydantic_private__", None) or {}
                loader = private.get("_parts_loader")
                if loader is not None:
                    private["_parts_loader"] = None
                    parts = loader()
                    private["_read_spectrum_stacks"] = parts.pop("spectrum_stacks", frozenset())
                    self.__dict__.update(parts)
                    return self.__dict__[name]
            return super().__getattr__(name)

    @property
    def spectrum(self) -> StellarSpectrum | None:
        """Give the star's spectrum with the highest signal-to-noise ratio.

        Returns
        -------
        spectrum : `StellarSpectrum` or `None`
            The best of `spectra` by its headline signal-to-noise ratio. A
            spectrum with no ratio ranks after every spectrum with one, and
            the first of equals wins. `None` when the star has no spectrum.
        """
        best: StellarSpectrum | None = None
        best_ratio = -math.inf
        for candidate in self.spectra:
            headline = candidate.quality.headline
            ratio = headline.value if headline is not None else None
            if ratio is None or not math.isfinite(ratio):
                ratio = -math.inf
            if best is None or ratio > best_ratio:
                best, best_ratio = candidate, ratio
        return best

    def serialize(self) -> dict[str, Any]:
        """Package the star's plain fields into a dictionary.

        Returns
        -------
        data : `dict`
            The star's ``id``, ``name`` and ``targetIds``. The record parts
            (``sky``, ``catalog``, ``light_curve``, ``variability``,
            ``spectra`` and the others) are stored by the library in their
            own tables and are not part of this dictionary.
        """
        return self.model_dump(mode="python", by_alias=True)

    def _holds_part(self, part: str) -> bool:
        """Say whether the star holds rows of a lazily loaded part.

        Parameters
        ----------
        part : `str`
            ``"light_curve"`` or ``"spectra"``.

        Returns
        -------
        holds : `bool`
            For a part that is loaded or was set: whether it has rows. For a
            part not loaded yet: what the library says it stores.
        """
        if part in self.__dict__:
            value = self.__dict__[part]
            return value is not None and len(value) > 0
        return bool(self._stored_parts and self._stored_parts.get(part))


class VariableCandidate(BaseModel):
    """A star that might be changing brightness over time."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="id")
    mean_flux: float = Field(..., alias="meanFlux", ge=0.0)
    # How spread out this star's brightness measurements are relative to
    # their average. A higher number is one sign the star might really
    # be variable. The single stored source of truth here too -- see
    # Variability.coefficient_of_variation.
    coefficient_of_variation: float = Field(..., alias="coefficientOfVariation", ge=0.0)
    ra: float = Field(..., ge=0.0, le=360.0, alias="ra")
    dec: float = Field(..., ge=-90.0, le=90.0, alias="dec")
    # Whether the catalogs already list this star as variable (SIMBAD, Gaia
    # DR3 and VSX, whichever have been asked): a `KnownVariability` value.
    # "unknown" means no catalog has been asked, which is not the same as
    # "not listed". A candidate listed as variable is not a discovery.
    known_variability: str = Field(default="unknown", alias="knownVariability")
    # One sentence saying what that answer rests on, naming the catalogs.
    known_variability_note: str = Field(default="", alias="knownVariabilityNote")
    # The indices the candidate rule used (see the same-named fields of
    # `Variability`). `None` when the field had no noise model and the
    # star was flagged by its CV alone.
    excess_scatter: float | None = Field(default=None, alias="excessScatter")
    reduced_chi_square: float | None = Field(default=None, alias="reducedChiSquare")
    stetson_j: float | None = Field(default=None, alias="stetsonJ")
    variability_score: float | None = Field(default=None, alias="variabilityScore")
    false_alarm_probability: float | None = Field(default=None, alias="falseAlarmProbability")
    false_discovery_q_value: float | None = Field(default=None, alias="falseDiscoveryQValue")

    @computed_field(alias="score")
    @property
    def score(self) -> float:
        """How confident the code is that this star is truly variable.

        Returns
        -------
        score : `float`
            `coefficient_of_variation`, capped at 1.0 so it reads as a
            0 (not confident) to 1 (very confident) score.
        """
        return min(1.0, self.coefficient_of_variation)


class AnalysisResult(BaseModel):
    """A summary of what happened when a processing job was run."""

    model_config = ConfigDict(populate_by_name=True)

    status: str = Field(..., pattern="^(started|running|completed|failed|pruned)$")
    target_id: str = Field(..., alias="targetId")
    job_id: str | None = Field(default=None, alias="jobId")
    total_images: int = Field(default=0, alias="totalImages")
    analysis_mode: str = Field(..., alias="analysisMode")
    stars_processed: int = Field(default=0, alias="starsProcessed")
    spectra_extracted: int = Field(default=0, alias="spectraExtracted")
    stars_found: int = Field(default=0, alias="starsFound")
    frames_processed: int = Field(default=0, alias="framesProcessed")
    rejected_count: int = Field(default=0, alias="rejectedCount")
    rejected_files: list[str] = Field(default_factory=list, alias="rejectedFiles")
    variable_candidates: list[VariableCandidate] = Field(default_factory=list, alias="variableCandidates")
    error: str | None = Field(default=None, alias="error")
    message: str | None = Field(default=None, alias="message")


class PlotData(BaseModel):
    """Holds the X and Y coordinates needed to draw a spectrum graph."""

    model_config = ConfigDict(populate_by_name=True)

    wavelengths: list[float] = Field(default_factory=list, alias="wavelengths")
    intensities: list[float] = Field(default_factory=list, alias="intensities")


class FileItem(BaseModel):
    """A single image file ready to be shown in a UI list."""

    model_config = ConfigDict(populate_by_name=True)

    path: str = Field(alias="path")
    name: str = Field(alias="name")
    camera: str = Field(default="Unknown", alias="camera")
    # The gain setting (or ISO), or None when it is not known.
    gain: SettingNumber = Field(default=800, alias="gain")
    exposure_s: float = Field(default=1.0, alias="exposureS")
    filter: str = Field(default="None", alias="filter")
    date: str = Field(default="Unknown", alias="date")
    # The focal length of the optic (lens or telescope) in millimeters, or
    # None when the frame header has none. The frame list uses it to let the
    # user pick one optic, because frames from two optics cannot be stacked.
    focal_length_mm: float | None = Field(default=None, alias="focalLengthMm")


class CalibrationGroupMatch(BaseModel):
    """What the stacker would use of one calibration kind for a light group.

    The numbers come from the same selection the stacking stage runs
    (`CalibrationLibrary.select_dark_frames`, `select_bias_frames` and
    `select_flat_frames`), so a count above zero with no notes means stacking
    finds an exact match.
    """

    model_config = ConfigDict(populate_by_name=True)

    count: int = Field(default=0, ge=0, alias="count")
    # Plain sentences for a mismatch the stacker works around (frames of
    # another gain, offset or temperature were chosen, so the frames are used).
    fallbacks: list[str] = Field(default_factory=list, alias="fallbacks")
    # Why no frame is used, as one sentence such as "no bias at gain 100,
    # offset 10". Empty when frames were found.
    problem: str = Field(default="", alias="problem")


class GroupedFrameStat(BaseModel):
    """A count of how many images share the same filter and exposure time."""

    model_config = ConfigDict(populate_by_name=True)

    filter: str = Field(alias="filter")
    # The gain setting (or ISO), or None when it is not known.
    gain: SettingNumber = Field(alias="gain")
    exposure_s: float = Field(alias="exposureS")
    count: int = Field(..., gt=0, alias="count")
    # Whether matching "dark" calibration frames are available -- these
    # are pictures taken with the lens capped, used to subtract out the
    # camera sensor's own background noise.
    darks: str | None = Field(default=None, alias="darks")
    camera: str | None = Field(default=None, alias="camera")
    # The optic of the group: its focal length in whole millimeters.
    focal_length_mm: int | None = Field(default=None, alias="focalLengthMm")
    # The camera offset and binning of the group, as the stacker matches them.
    offset: SettingNumber = Field(default=None, alias="offset")
    binning: str | None = Field(default=None, alias="binning")
    # What the stacker would use for this group, per calibration kind.
    dark_match: CalibrationGroupMatch | None = Field(default=None, alias="darkMatch")
    flat_match: CalibrationGroupMatch | None = Field(default=None, alias="flatMatch")
    bias_match: CalibrationGroupMatch | None = Field(default=None, alias="biasMatch")


class StackConfigurationRef(BaseModel):
    """The camera and optic of a target's current stack.

    ``label`` is the stack's configuration key, such as
    ``ZWO ASI 533MM Pro@405mm``.
    """

    model_config = ConfigDict(populate_by_name=True)

    camera: str = Field(default="", alias="camera")
    focal_length_mm: int | None = Field(default=None, alias="focalLengthMm")
    label: str = Field(default="", alias="label")


class StackChoice(BaseModel):
    """One stack of a target, made from the frames of one camera and optic.

    A target imaged with two setups has one stack for each. The file list
    names every one whose file is on disk, so a viewer can open any of them
    without changing which stack is the target's main one.
    """

    model_config = ConfigDict(populate_by_name=True)

    configuration_key: str = Field(alias="configurationKey")
    camera: str = Field(default="", alias="camera")
    focal_length_mm: int | None = Field(default=None, alias="focalLengthMm")
    frames_stacked: int = Field(default=0, alias="framesStacked")
    stacked_image: str = Field(alias="stackedImage")
    is_main: bool = Field(default=False, alias="isMain")


class TargetFilesResponse(BaseModel):
    """All the files and summary statistics that belong to a single target."""

    model_config = ConfigDict(populate_by_name=True)

    files: list[FileItem] = Field(default_factory=list, alias="files")
    stacked_image: str | None = Field(None, alias="stackedImage")
    stacked_spectral_target: str | None = Field(None, alias="stackedSpectralTarget")
    total_exposure: float = Field(default=0.0, alias="totalExposure", ge=0.0)
    exposure_counts: dict[str, int] = Field(default_factory=dict, alias="exposureCounts")
    stack_configuration: StackConfigurationRef | None = Field(default=None, alias="stackConfiguration")
    # Every stack of the target by camera and optic, the main one first.
    stacks: list[StackChoice] = Field(default_factory=list, alias="stacks")
