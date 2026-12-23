"""Data structures for judging one star's spectrum, not the whole pipeline run.

`quality_summary.py` records how a whole processing run went (how many
stars were found, how many frames were skipped). This module is about a
single star's own spectrum instead: how good the raw data behind it was,
what it looks like next to the star's catalog entry, and how much the
resulting classification should be trusted. These are attached directly
to `StellarSpectrum` on `StellarObject`, one set per spectrum, so a reader
can judge a single result without re-deriving any of this themselves.

The module also holds the common record for the pipeline's quality
checkpoints (`StageQualityCheckpoint`). The pipeline measures quality at four
points: the raw frame, the calibrated spectrum, the processing result and the
final result. Every checkpoint is a list of `StageQualityMetric` records, so
all four read the same way. `metric` builds one record and decides whether it
passed, which makes adding a metric to a checkpoint a one-line call.
"""

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# The four places the spectroscopy pipeline measures its own quality, in the
# order a spectrum passes through them: the raw frame (checkpoint 0), the
# calibrated spectrum after pre-processing (1), the result of core processing
# (2) and the final result after post-processing (3).
StageName = Literal["raw_frame", "pre_processing", "processing", "post_processing"]


class StageQualityMetric(BaseModel):
    """One measured number at a quality checkpoint, with its limit and verdict.

    Every checkpoint reports its numbers in this one shape. A reader can
    compare a metric with its limit without knowing which stage made it. Build
    one with `metric`, which fills in `passed`.
    """

    model_config = ConfigDict(populate_by_name=True)

    # A short snake_case name that is unique within its checkpoint, for
    # example "zero_order_saturated_fraction".
    name: str = Field(alias="name")
    # The measured value. `None` when it could not be measured for this
    # spectrum. A yes/no check is stored as 1.0 (yes) or 0.0 (no).
    value: float | None = Field(default=None, alias="value")
    # What `value` is measured in, for example "fraction", "angstrom" or
    # "relative RMS". Empty for a plain count.
    unit: str = Field(default="", alias="unit")
    # The value the metric is judged against. `None` for a metric that is
    # reported but has no limit yet.
    limit: float | None = Field(default=None, alias="limit")
    # `True` when the value is on the good side of the limit, `False` when it
    # is on the bad side. `None` when there is no limit or no value to judge.
    passed: bool | None = Field(default=None, alias="passed")
    # One sentence of context, such as where the limit came from. Empty when
    # there is nothing to add.
    note: str = Field(default="", alias="note")


class StageQualityCheckpoint(BaseModel):
    """All the quality numbers measured at one point of the pipeline.

    A spectrum passes four checkpoints, in order: ``raw_frame``,
    ``pre_processing``, ``processing`` and ``post_processing``. The
    checkpoints let a reader see where in the pipeline quality was lost.
    """

    model_config = ConfigDict(populate_by_name=True)

    stage: StageName = Field(alias="stage")
    metrics: list[StageQualityMetric] = Field(default_factory=list, alias="metrics")
    # Short snake_case labels for conditions worth a reader's attention at
    # this checkpoint, for example "zero_order_saturated". Empty when none
    # applies.
    flags: list[str] = Field(default_factory=list, alias="flags")

    @property
    def has_failed_metric(self) -> bool:
        """Say whether any metric at this checkpoint failed its limit.

        Returns
        -------
        has_failed_metric : `bool`
            `True` when at least one metric has ``passed`` equal to `False`.
            A metric with no limit or no value never counts.
        """
        return any(entry.passed is False for entry in self.metrics)


def metric(
    name: str,
    value: float | None,
    unit: str,
    limit: float | None = None,
    higher_is_better: bool = True,
    note: str = "",
    *,
    limit_is_a_pass: bool = True,
) -> StageQualityMetric:
    """Build one checkpoint metric and decide whether it passed.

    This is the one call that adds a number to a checkpoint. It casts the
    value and limit to plain `float` (so a NumPy value never reaches the
    model), turns a NaN or infinite value into `None`, and sets ``passed``.

    Parameters
    ----------
    name : `str`
        The metric's name, unique within its checkpoint.
    value : `float` or `None`
        The measured value, or `None` when it could not be measured.
    unit : `str`
        What the value is measured in.
    limit : `float`, optional
        The value to judge against. Leave out for a metric that has no limit.
    higher_is_better : `bool`, optional
        `True` when a value above the limit is good (a signal-to-noise
        ratio), `False` when a value below it is good (a saturated fraction).
    note : `str`, optional
        One sentence of context, such as where the limit came from.
    limit_is_a_pass : `bool`, optional
        Whether a value exactly equal to the limit passes. `True` by default.
        Pass `False` for a limit that is a trigger, for example a saturated
        fraction that is flagged once it reaches the limit.

    Returns
    -------
    metric : `StageQualityMetric`
        The record. ``passed`` is `None` when there is no limit or no value.
    """
    clean_value = _plain_float(value)
    clean_limit = _plain_float(limit)
    passed: bool | None = None
    if clean_value is not None and clean_limit is not None:
        if clean_value == clean_limit:
            passed = limit_is_a_pass
        elif higher_is_better:
            passed = clean_value > clean_limit
        else:
            passed = clean_value < clean_limit
    return StageQualityMetric(
        name=name, value=clean_value, unit=unit, limit=clean_limit, passed=passed, note=note
    )


def _plain_float(number: float | None) -> float | None:
    """Turn a number into a plain `float`, or `None` if it is unusable.

    Parameters
    ----------
    number : `float` or `None`
        A Python or NumPy number, or `None`.

    Returns
    -------
    plain : `float` or `None`
        The number as a Python `float`. `None` for `None`, NaN and infinity.
    """
    if number is None:
        return None
    converted = float(number)
    return converted if math.isfinite(converted) else None


class CatalogComparison(BaseModel):
    """How a star's self-determined spectrum compares with its catalog entry.

    The catalog (SIMBAD/Gaia) already has a spectral type and a B-V colour
    for most stars, measured a different way. This is not used to help the
    classification along -- it is a check done afterward, to catch a
    spectrum that probably is not this star's at all (a bright neighbour's
    light, glare from a nearby bright star, or a name given to the wrong
    object).
    """

    model_config = ConfigDict(populate_by_name=True)

    # Why the self-determined type is more than
    # `DIFFERS_FROM_CATALOG_LETTER_STEPS` steps from the catalog type, or an
    # empty string when it is not. The number of steps is the checkpoint 3
    # metric `catalog_type_steps_apart`.
    spectral_type_note: str = Field(default="", alias="spectralTypeNote")
    # True when the catalog calls this star a giant or supergiant. The
    # classifier only ever compares against main-sequence (dwarf)
    # references, so a giant's self-determined type is always "the dwarf
    # that looks most alike", not a contradiction to be flagged.
    is_luminosity_class_uncertain: bool = Field(default=False, alias="isLuminosityClassUncertain")
    # Explains the dwarf-vs-giant mismatch above, or an empty string when
    # `is_luminosity_class_uncertain` is `False`.
    luminosity_class_note: str = Field(default="", alias="luminosityClassNote")
    # The giant or supergiant reference that looks closest to this
    # spectrum, named alongside the ordinary (dwarf) self-determined type
    # when the catalog calls the star a giant. `None` when not looked up.
    closest_giant_type: str | None = Field(default=None, alias="closestGiantType")
    closest_giant_rms: float | None = Field(default=None, alias="closestGiantRms")
    # The spectrum's own B-V minus the catalog's B-V, in magnitudes. The
    # sign is spectrum minus catalog: positive means the spectrum is redder
    # than the catalog says, negative means bluer. `None` when either
    # colour is missing or not finite, or when the catalog colour is
    # redder than the range the colour map is calibrated for. Old stored
    # rows lack this field and load with `None`.
    b_minus_v_difference_mag: float | None = Field(default=None, alias="bMinusVDifferenceMag")
    # Why the colour is more than `COLOUR_DISAGREEMENT_MAGNITUDES` from the
    # catalog colour, or an empty string otherwise.
    colour_note: str = Field(default="", alias="colourNote")

    def joined_note(self) -> str:
        """Join this comparison's notes into one line of text.

        Kept for callers that only want a short summary rather than the
        structured fields above -- for example a UI showing one line
        under a star's classification. The order (colour, then type, then
        luminosity class) matches how the note used to be built before
        this class existed, so it reads the same way it always has.

        Returns
        -------
        note : `str`
            The non-empty notes among colour, type and luminosity class,
            joined with "; ", or an empty string when none fired.
        """
        return "; ".join(
            note for note in (self.colour_note, self.spectral_type_note, self.luminosity_class_note) if note
        )


class AbsorptionFeatureLimits(BaseModel):
    """The limits behind every absorption-feature label in one spectrum.

    Each feature entry carries a label (detected, possible, inconclusive,
    not detected, not covered) and its statistic (p-value, depth). The limits
    that turned the statistic into the label are the same for every feature
    in the spectrum, so they are stored here once instead of on each entry.
    """

    model_config = ConfigDict(populate_by_name=True)

    # A feature is "detected" at or below this p-value.
    detected_p_value: float = Field(alias="detectedPValue")
    # A feature is "possible" at or below this p-value.
    possible_p_value: float = Field(alias="possiblePValue")
    # A feature that is neither is "inconclusive" at or below this p-value...
    inconclusive_p_value: float = Field(alias="inconclusivePValue")
    # ...and at least this deep, as a fraction of the continuum.
    inconclusive_minimum_depth: float = Field(alias="inconclusiveMinimumDepth")
    # A dip shallower than this fraction of the continuum is never reported.
    minimum_reported_depth: float = Field(alias="minimumReportedDepth")
    # A depth uncertainty above this caps the label at "inconclusive".
    maximum_depth_uncertainty_for_label: float = Field(alias="maximumDepthUncertaintyForLabel")
    # An identifier of the evidence record, kept for compatibility.
    register_entry: str = Field(alias="registerEntry")


class EmissionLineLimits(BaseModel):
    """The limits behind every emission-line label in one spectrum.

    Each line entry carries a label (detected, possible, not seen, not
    covered) and its significance. The limits are the same for every line in
    the spectrum, so they are stored here once.
    """

    model_config = ConfigDict(populate_by_name=True)

    # A line is "detected" at or above this many error bars above zero.
    detected_significance: float = Field(alias="detectedSignificance")
    # A line is "possible" at or above this many error bars, below the above.
    possible_significance: float = Field(alias="possibleSignificance")
    # A line is "covered" only when this fraction of its box was fitted.
    minimum_covered_fraction: float = Field(alias="minimumCoveredFraction")
    # The spectrum is an emission-line source at this many detected lines.
    minimum_detected_for_emission_source: int = Field(alias="minimumDetectedForEmissionSource")
    # An identifier of the evidence record, kept for compatibility.
    register_entry: str = Field(alias="registerEntry")


class DetectionLabelLimits(BaseModel):
    """The limits behind one spectrum's labels.

    Spectral feature and emission-line entries keep only their statistics and
    labels. This record, stored once per spectrum, says which limits turned
    those statistics into labels. Old
    stored rows lack it and load with `None` where it is used.
    """

    model_config = ConfigDict(populate_by_name=True)

    absorption_features: AbsorptionFeatureLimits = Field(alias="absorptionFeatures")
    emission_lines: EmissionLineLimits = Field(alias="emissionLines")
