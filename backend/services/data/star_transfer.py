"""Purpose: Send a star to the app in the shape the app reads.

Description: The libraries describe a star with the approved records (`sky`,
`catalog`, `light_curve`, `variability`, `spectra`; issue #239). The app reads
one record with ``ra``, ``dec``, ``magnitude``, ``photometry`` (the light
curve as parallel lists, and one variability result for each setup) and
``spectroscopy`` (the spectrum arrays, the classification and the table of
tested lines). `star_to_transfer` fills that shape from the approved records
only. The transfer models hold plain numbers, text and lists: astropy values
(positions, times, quantities, spectra, tables) are turned into floats and
lists here. The key names (camelCase) are the app's and the code generator
writes them to ``backendTypes.ts`` under the names the app uses
(``Spectrum``, ``StarPhotometry`` and ``StarSpectroscopy``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# The old plot of a spectrum was in Angstroms. A wavelength list whose
# largest value is under this number was given in nanometers (10 A each).
_NANOMETER_LIMIT = 2000
_ANGSTROMS_PER_NANOMETER = 10

# A light-curve time column is on the BJD_TDB basis when its scale is TDB.
_BARYCENTRIC_TIME_SCALE = "tdb"


class _CamelCaseTransfer(BaseModel):
    """Base of the transfer records with camelCase key names."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)


class StarSpectralFeatureTransfer(_CamelCaseTransfer):
    """One line the classifier tested in a spectrum, as the app reads it.

    A value that was not measured is `None`. The verdict is ``detected``,
    ``possible``, ``not_seen`` or ``not_measurable``, or ``nebula_light`` for
    a line the sky bands show too, so it is not the star's own.
    """

    name: str
    rest_wavelength: float | None = Field(
        default=None, description="Where the line sits at rest, in Angstroms."
    )
    line_type: str = Field(description="absorption (a dip), band (a molecular dip) or emission (a bump).")
    measured_wavelength: float | None = Field(
        default=None, description="Where the dip or bump was found, in Angstroms."
    )
    depth: float | None = Field(
        default=None,
        description="How far a dip falls below the continuum, or a bump rises above it, as a fraction of it.",
    )
    depth_lower: float | None = Field(default=None, description="Lower end of the 68% range of the depth.")
    depth_upper: float | None = Field(default=None, description="Upper end of the 68% range of the depth.")
    equivalent_width: float | None = Field(
        default=None, description="Width of continuum with the same area as the line, in Angstroms."
    )
    equivalent_width_err: float | None = Field(
        default=None, description="The 1-sigma error bar of the equivalent width, in Angstroms."
    )
    significance: float | None = Field(
        default=None, description="The depth divided by its error bar, in sigma."
    )
    p_value: float | None = Field(
        default=None, description="Chance that noise alone gives a feature this strong."
    )
    verdict: str
    blended_with: str | None = Field(
        default=None, description="A nearby line or band that shares the dip, or `None`."
    )
    expected_by_best_fit: bool | None = Field(
        default=None,
        description=(
            "Whether the best-fit reference spectrum shows this feature: `True`, `False`, "
            "or `None` when the star has no type or the reference does not cover it."
        ),
    )


class StarPeriodogramTransfer(_CamelCaseTransfer):
    """The result of searching a star's brightness for repeating cycles."""

    best_period_days: float = 0.0
    power: float = 0.0
    false_alarm_probability: float = 1.0
    verdict: str = ""
    note: str = ""
    cycles_observed: float | None = None
    searched_min_period_days: float | None = None
    searched_max_period_days: float | None = None
    shuffle_count: int | None = None
    null_block_length: int | None = None
    q_value: float | None = Field(
        default=None, description="The false-discovery value of the search among the field's searches."
    )
    searches_in_family: int | None = None
    uncorrected_verdict: str = ""
    verdict_checks: list[dict[str, Any]] = Field(default_factory=list)
    unconfirmed: bool = False


class StarTransitTransfer(_CamelCaseTransfer):
    """A brief, repeating dip in a star's brightness."""

    period_days: float = 0.0
    transit_depth_mag: float = 0.0
    transit_duration_hours: float = 0.0
    epoch_t0: float = 0.0
    transit_snr: float = 0.0
    transit_confidence: float = 0.0
    false_alarm_probability: float = 1.0
    transit_count: int = 0
    points_in_transit: int = 0
    verdict: str = ""
    note: str = ""
    searched_min_period_days: float | None = None
    searched_max_period_days: float | None = None
    shuffle_count: int | None = None
    null_block_length: int | None = None
    q_value: float | None = Field(
        default=None, description="The false-discovery value of the search among the field's searches."
    )
    searches_in_family: int | None = None
    uncorrected_verdict: str = ""
    verdict_checks: list[dict[str, Any]] = Field(default_factory=list)
    unconfirmed: bool = False


class StarSetupVariabilityTransfer(_CamelCaseTransfer):
    """Whether a star's brightness changes, for one setup and filter."""

    configuration_id: str | None = None
    filter: str | None = None
    point_count: int = 0
    time_span_days: float | None = None
    score: float | None = None
    excess_scatter: float | None = None
    reduced_chi_square: float | None = None
    stetson_j: float | None = None
    coefficient_of_variation: float | None = None
    p_value: float | None = Field(
        default=None, description="Chance that a constant star scatters this much by noise alone."
    )
    p_value_method: str | None = None
    q_value: float | None = Field(
        default=None, description="The false-discovery value of the test among the field's stars."
    )
    q_family: int | None = Field(
        default=None, description="How many stars the false-discovery correction ran over."
    )
    between_session_amplitude_mag: float | None = None
    between_session_significance: float | None = None
    periodogram: StarPeriodogramTransfer | None = None
    transit_candidate: StarTransitTransfer | None = None
    reason: str | None = Field(default=None, description="Why the variability was not judged, or `None`.")
    brightness_changes: bool | None = Field(
        default=None,
        description=(
            "The library's answer: whether the brightness changes by more than the noise, "
            "or `None` when it was not judged."
        ),
    )
    notes: list[str] = Field(default_factory=list)


class StarSessionTransfer(_CamelCaseTransfer):
    """What one observing session contributed to a merged light curve."""

    session_id: str
    point_count: int = 0
    median_normalized_flux: float | None = None
    normalized_flux_scatter: float | None = None
    comparison_star_count: int | None = None
    ensemble_median_flux: float | None = None
    comparison_star_ids: list[str] = Field(default_factory=list)
    comparison_scatter_mag: float | None = None
    comparison_rejected_count: int | None = None
    tie_status: str | None = None
    tie_factor: float | None = None
    tie_uncertainty: float | None = None


class StarPhotometryTransfer(BaseModel):
    """The star's brightness over time, as the app reads it.

    The lists hold one entry per light-curve point, in time order. The
    single numbers and the ``periodogram`` and ``transitCandidate`` are those
    of the setup with the most points; ``setups`` holds the result of every
    setup.
    """

    model_config = ConfigDict(populate_by_name=True)

    timestamps: list[datetime] = Field(default_factory=list, alias="timestamps")
    fluxes: list[float] = Field(default_factory=list, alias="fluxes")
    fluxes_normalized: list[float] = Field(default_factory=list, alias="fluxesNormalized")
    fluxes_detrended: list[float] = Field(default_factory=list, alias="fluxesDetrended")
    airmasses: list[float] = Field(default_factory=list, alias="airmasses")
    magnitudes: list[float] = Field(default_factory=list, alias="magnitudes")
    is_saturated: list[bool] = Field(default_factory=list, alias="isSaturated")
    light_curve_withheld_reason: str | None = Field(default=None, alias="lightCurveWithheldReason")
    not_judged_reason: str | None = Field(default=None, alias="notJudgedReason")
    flux_errors: list[float] = Field(default_factory=list, alias="fluxErrors")
    fluxes_normalized_errors: list[float] = Field(default_factory=list, alias="fluxesNormalizedErrors")
    fluxes_detrended_errors: list[float] = Field(default_factory=list, alias="fluxesDetrendedErrors")
    errors_assume_unit_gain: bool | None = Field(default=None, alias="errorsAssumeUnitGain")
    errors_assume_zero_read_noise: bool | None = Field(default=None, alias="errorsAssumeZeroReadNoise")
    time_bjd_tdb: list[float] = Field(default_factory=list, alias="timeBjdTdb")
    time_basis: str | None = Field(default=None, alias="timeBasis")
    nearest_neighbor_distance_px: float | None = Field(default=None, alias="nearestNeighborDistancePx")
    nearest_neighbor_flux_ratio: float | None = Field(default=None, alias="nearestNeighborFluxRatio")
    masked_sky_fraction: float | None = Field(default=None, alias="maskedSkyFraction")
    crowded: bool | None = Field(default=None, alias="crowded")
    periodogram: StarPeriodogramTransfer | None = Field(default=None, alias="periodogram")
    transit_candidate: StarTransitTransfer | None = Field(default=None, alias="transitCandidate")
    mean_flux: float | None = Field(default=None, alias="meanFlux")
    coefficient_of_variation: float | None = Field(default=None, alias="coefficientOfVariation")
    generated_by_job_id: str | None = Field(default=None, alias="generatedByJobId")
    session_summaries: list[StarSessionTransfer] = Field(default_factory=list, alias="sessionSummaries")
    setups: list[StarSetupVariabilityTransfer] = Field(default_factory=list, alias="setups")
    between_session_amplitude_mag: float | None = Field(default=None, alias="betweenSessionAmplitudeMag")
    between_session_significance: float | None = Field(default=None, alias="betweenSessionSignificance")
    excess_scatter: float | None = Field(default=None, alias="excessScatter")
    reduced_chi_square: float | None = Field(default=None, alias="reducedChiSquare")
    stetson_j: float | None = Field(default=None, alias="stetsonJ")
    variability_score: float | None = Field(default=None, alias="variabilityScore")
    false_alarm_probability: float | None = Field(default=None, alias="falseAlarmProbability")
    false_discovery_q_value: float | None = Field(default=None, alias="falseDiscoveryQValue")


class StarReferenceSpectrumTransfer(_CamelCaseTransfer):
    """A reference spectrum to draw over the star's spectrum.

    It lies on the same brightness scale as ``intensities``, at the observed
    wavelengths the classifier compared.
    """

    role: str = Field(description="best_match (the reference the classifier picked) or catalog.")
    reference_type: str = Field(alias="type", description="The reference's label, such as F6V.")
    wavelengths_angstrom: list[float] = Field(default_factory=list)
    flux: list[float] = Field(default_factory=list)


class StarSpectroscopyTransfer(BaseModel):
    """The star's spectrum and what it suggests, as the app reads it.

    Arrays are plain lists. ``features`` holds the lines the classifier
    tested, one entry per row of the spectrum's features table.
    """

    model_config = ConfigDict(populate_by_name=True)

    wavelengths_angstrom: list[float] = Field(default_factory=list, alias="wavelengthsAngstrom")
    intensities: list[float] = Field(default_factory=list, alias="intensities")
    intensity_errors: list[float] | None = Field(default=None, alias="intensityErrors")
    response_corrected_intensities: list[float] | None = Field(
        default=None,
        alias="responseCorrectedIntensities",
    )
    response_corrected_intensity_errors: list[float] | None = Field(
        default=None,
        alias="responseCorrectedIntensityErrors",
    )
    self_determined_spectral_type: str = Field(default="", alias="selfDeterminedSpectralType")
    spectral_type_range: list[str] | None = Field(
        default=None,
        alias="spectralTypeRange",
        description="The two types that bound the 68% range of the type, earlier type first.",
    )
    class_probability: float | None = Field(
        default=None,
        alias="classProbability",
        description="How likely it is, from 0 to 1, that the spectral class (the letter) is right.",
    )
    self_determined_spectral_type_note: str = Field(default="", alias="selfDeterminedSpectralTypeNote")
    reddening_ebv: float | None = Field(default=None, alias="reddeningEbv")
    reddening_ebv_lower: float | None = Field(default=None, alias="reddeningEbvLower")
    reddening_ebv_upper: float | None = Field(default=None, alias="reddeningEbvUpper")
    redshift: float | None = Field(default=None, alias="redshift")
    redshift_err: float | None = Field(default=None, alias="redshiftErr")
    features: list[StarSpectralFeatureTransfer] = Field(default_factory=list, alias="features")
    reference_spectra: list[StarReferenceSpectrumTransfer] = Field(
        default_factory=list,
        alias="referenceSpectra",
        description="Up to two reference spectra to draw over the spectrum: best match and catalog.",
    )
    p_value_method: str | None = Field(
        default=None,
        alias="pValueMethod",
        description="How the p-values of the absorption tests were made.",
    )
    detection_label_limits: dict[str, Any] | None = Field(default=None, alias="detectionLabelLimits")
    is_emission_line_source: bool = Field(default=False, alias="isEmissionLineSource")
    star_position_px: list[float] | None = Field(default=None, alias="starPositionPx")
    requested_wavelength_range_angstrom: list[float] | None = Field(
        default=None,
        alias="requestedWavelengthRangeAngstrom",
    )
    valid_fraction: float | None = Field(default=None, alias="validFraction")
    rectangle: Any | None = Field(default=None, alias="rectangle")
    detected_angle: float | None = Field(default=None, alias="detectedAngle")
    dispersion_angle: float | None = Field(default=None, alias="dispersionAngle")
    trail_centerline_px: list[float] | None = Field(default=None, alias="trailCenterlinePx")
    trail_width_px: list[float] | None = Field(default=None, alias="trailWidthPx")
    second_order_blue_to_red_ratio: list[float] | None = Field(
        default=None,
        alias="secondOrderBlueToRedRatio",
    )
    resolution_element_angstrom: float | None = Field(default=None, alias="resolutionElementAngstrom")
    measured_line_spread: dict[str, Any] | None = Field(default=None, alias="measuredLineSpread")
    extraction_radius: int | None = Field(default=None, alias="extractionRadius")
    neighbor_wing_fraction: list[float] | None = Field(default=None, alias="neighborWingFraction")
    neighbor_wing_status: str | None = Field(default=None, alias="neighborWingStatus")
    neighbor_share_estimate: float | None = Field(default=None, alias="neighborShareEstimate")
    neighbor_overlap_count: int = Field(default=0, alias="neighborOverlapCount")
    possible_neighbor_contamination: list[dict[str, float | None]] | None = Field(
        default=None,
        alias="possibleNeighborContamination",
    )
    counts_per_second_factor: float | None = Field(default=None, alias="countsPerSecondFactor")
    catalog_comparison: dict[str, Any] | None = Field(default=None, alias="catalogComparison")
    wavelength_zero_point: dict[str, Any] | None = Field(default=None, alias="wavelengthZeroPoint")
    extraction_diagnostics: dict[str, Any] | None = Field(default=None, alias="extractionDiagnostics")
    extinction_correction: dict[str, Any] | None = Field(default=None, alias="extinctionCorrection")
    differential_refraction: dict[str, Any] | None = Field(default=None, alias="differentialRefraction")
    gaia_xp_comparison: dict[str, Any] | None = Field(default=None, alias="gaiaXpComparison")
    generated_by_job_id: str | None = Field(default=None, alias="generatedByJobId")


class StarTransfer(BaseModel):
    """The main record for an individual star found in an image.

    The shape the app has always read, filled from the approved star
    records by `star_to_transfer`. The fields after ``catalogMatchQuality``
    were computed fields of the old record; they are plain fields here.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default="", alias="id")
    name: str = Field(default="", alias="name")
    aliases: list[str] = Field(default_factory=list, alias="aliases")
    right_ascension: Any = Field(default=None, alias="ra")
    declination: Any = Field(default=None, alias="dec")
    flux: Any = Field(default=None, alias="flux")
    magnitude: Any = Field(default=None, alias="magnitude")
    b_minus_v: Any = Field(default=None, alias="bMinusV")
    spectral_type: str = Field(default="", alias="spectralType")
    photometry: StarPhotometryTransfer | None = Field(
        default_factory=StarPhotometryTransfer,
        alias="photometry",
    )
    star_data: Any = Field(default_factory=dict, alias="starData")
    radius_px: float | None = Field(default=None, alias="radiusPx")
    spectroscopy: StarSpectroscopyTransfer | None = Field(
        default_factory=StarSpectroscopyTransfer,
        alias="spectroscopy",
    )
    stellar_spectral_type: str = Field(default="", alias="stellarSpectralType")
    target_ids: list[str] = Field(default_factory=list, alias="targetIds")
    is_catalog_identified: bool = Field(default=False, alias="isCatalogIdentified")
    simbad_object_types: str = Field(default="", alias="simbadObjectTypes")
    gaia_variable_flag: str = Field(default="", alias="gaiaVariableFlag")
    gaia_dr3_source_id: int | None = Field(default=None, alias="gaiaDr3SourceId")
    vsx_variability_type: str = Field(default="", alias="vsxVariabilityType")
    vsx_bright_magnitude: float | None = Field(default=None, alias="vsxBrightMagnitude")
    vsx_faint_magnitude: float | None = Field(default=None, alias="vsxFaintMagnitude")
    vsx_amplitude_mag: float | None = Field(default=None, alias="vsxAmplitudeMag")
    vsx_period_days: float | None = Field(default=None, alias="vsxPeriodDays")
    vsx_magnitude_band: str = Field(default="", alias="vsxMagnitudeBand")
    vsx_range_checked: bool = Field(default=False, alias="vsxRangeChecked")
    catalog_match_quality: dict[str, Any] | None = Field(default=None, alias="catalogMatchQuality")
    catalog_source: str = Field(
        default="",
        alias="catalogSource",
        description="The catalogs behind the catalog values, such as 'SIMBAD' or 'IAU WGSN + Skiff B/mk'.",
    )
    catalog_reddening_ebv: float | None = Field(
        default=None,
        alias="catalogReddeningEbv",
        description=(
            "Gaia's reddening E(B-V) for the star, in magnitudes. A catalog value, shown only to compare"
            " with the reddening measured from the star's own spectrum."
        ),
    )
    variability_score: float | None = Field(
        default=None,
        alias="variabilityScore",
        description="How much this star's brightness jumps around, on a display scale.",
    )
    has_spectra: bool = Field(
        default=False,
        alias="hasSpectra",
        description="Check if this star's light spectrum has been measured.",
    )
    has_catalog_magnitude: bool = Field(
        default=False,
        alias="hasCatalogMagnitude",
        description="Check if the star's magnitude is a real catalog magnitude.",
    )
    can_run_period_search: bool = Field(
        default=False,
        alias="canRunPeriodSearch",
        description="Check if the light curve has enough points for the cycle search.",
    )
    can_run_transit_search: bool = Field(
        default=False,
        alias="canRunTransitSearch",
        description="Check if the light curve has enough points for the dip search.",
    )
    has_photometry: bool = Field(
        default=False,
        alias="hasPhotometry",
        description="Check if this star's brightness has been tracked over time.",
    )
    plot_data: dict[str, list[float]] = Field(
        default_factory=dict,
        alias="plotData",
        description="The star's spectrum, formatted so it's easy to draw on a graph.",
    )

    def serialize(self) -> dict[str, Any]:
        """Package the star into a dictionary with the app's camelCase keys.

        Returns
        -------
        data : `dict`
            The star's fields by their app names.
        """
        return self.model_dump(mode="python", by_alias=True)


# Fewest light-curve points for which the period search (Lomb-Scargle) and the
# dip search (box least squares) give an answer. They are the library's
# ``models.minimum_points_for_period_search`` (5) and
# ``models.minimum_points_for_transit_search`` (8); the library exposes no
# public name for them, so the app's "can run" flags use the same numbers.
_MINIMUM_POINTS_FOR_PERIOD_SEARCH = 5
_MINIMUM_POINTS_FOR_TRANSIT_SEARCH = 8


def _camel_case(name: str) -> str:
    """Turn a snake_case name into the camelCase name the app uses.

    Parameters
    ----------
    name : `str`
        The field name, such as ``"best_period_days"``.

    Returns
    -------
    camel : `str`
        The same name in camelCase, such as ``"bestPeriodDays"``.
    """
    first, *rest = name.split("_")
    return first + "".join(word.capitalize() for word in rest)


def _camel_keys(values: dict[str, Any]) -> dict[str, Any]:
    """Rename the top-level keys of a dictionary to camelCase.

    Parameters
    ----------
    values : `dict`
        A record dumped with snake_case keys.

    Returns
    -------
    renamed : `dict`
        The same values under camelCase keys. Nested values are not changed.
    """
    return {_camel_case(key): value for key, value in values.items()}


def _dump(record: Any) -> dict[str, Any] | None:
    """Dump a library record that already has the app's key names.

    Parameters
    ----------
    record : `pydantic.BaseModel` or `None`
        A record such as a zero-point record or a quality check.

    Returns
    -------
    values : `dict` or `None`
        The record with its aliases and plain values, `None` for `None`.
    """
    return None if record is None else record.model_dump(by_alias=True, mode="json")


def _plain_number(quantity: Any) -> float | None:
    """Give the number inside an astropy quantity.

    Parameters
    ----------
    quantity : `astropy.units.Quantity` or `None`
        The quantity.

    Returns
    -------
    value : `float` or `None`
        The value in the quantity's own unit, `None` for `None`.
    """
    return None if quantity is None else float(quantity.value)


def _degrees(position: Any) -> tuple[float | None, float | None]:
    """Read a sky position as right ascension and declination in degrees.

    Parameters
    ----------
    position : `astropy.coordinates.SkyCoord` or `None`
        The position.

    Returns
    -------
    degrees : `tuple` [`float` or `None`, `float` or `None`]
        ``(right ascension, declination)``; both `None` for no position.
    """
    if position is None:
        return None, None
    return float(position.ra.deg), float(position.dec.deg)


def star_position_degrees(star: Any) -> tuple[float | None, float | None]:
    """Give the position the app shows for a star.

    The position is the one we measured (``star.sky``). A catalog position
    is a separate value and is not sent as the star's RA and Dec.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    degrees : `tuple` [`float` or `None`, `float` or `None`]
        ``(right ascension, declination)``; both `None` when the star has none.
    """
    return _degrees(star.sky)


def star_spectral_type_text(star: Any) -> str:
    """Give the catalog spectral type the app shows for a star.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    spectral_type : `str`
        The catalog's type; ``"Unknown"`` when a catalog named the star but
        gave no type; empty when no catalog named it.
    """
    if star.catalog is None:
        return ""
    return star.catalog.spectral_type or "Unknown"


def star_has_catalog_magnitude(star: Any) -> bool:
    """Say whether a catalog gave the star a magnitude.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    has_magnitude : `bool`
        `True` when the star's catalog record holds a magnitude.
    """
    return star.catalog is not None and star.catalog.mag is not None


def _column_values(light_curve: Any, name: str) -> list[float]:
    """Read one numeric light-curve column as a list.

    Parameters
    ----------
    light_curve : `astropy.timeseries.TimeSeries`
        The light curve.
    name : `str`
        The column.

    Returns
    -------
    values : `list` [`float`]
        The values, with NaN where one is missing. Empty when the column holds
        no value at all, which is how the app reads "not recorded".
    """
    column = light_curve[name]
    values = np.ma.filled(np.ma.asarray(getattr(column, "value", column), dtype=float), np.nan)
    return [] if np.isnan(values).all() else values.tolist()


def _light_curve_lists(light_curve: Any) -> dict[str, Any]:
    """Turn a light curve into the parallel lists the app reads.

    Parameters
    ----------
    light_curve : `astropy.timeseries.TimeSeries`
        The star's light curve, one row per frame.

    Returns
    -------
    fields : `dict`
        The `StarPhotometryTransfer` fields the light curve fills. The times
        are BJD_TDB when the table says so; the timestamps are the same
        moments in UTC.
    """
    times = light_curve.time
    fields: dict[str, Any] = {
        "timestamps": list(times.utc.to_datetime(timezone=UTC)),
        "time_basis": light_curve.meta.get("time_basis"),
        "fluxes": _column_values(light_curve, "flux"),
        "flux_errors": _column_values(light_curve, "flux_err"),
        "fluxes_normalized": _column_values(light_curve, "normalized_flux"),
        "fluxes_normalized_errors": _column_values(light_curve, "normalized_flux_err"),
        "fluxes_detrended": _column_values(light_curve, "detrended_flux"),
        "fluxes_detrended_errors": _column_values(light_curve, "detrended_flux_err"),
        "magnitudes": _column_values(light_curve, "mag"),
        "airmasses": _column_values(light_curve, "airmass"),
        "is_saturated": np.asarray(light_curve["saturated"]).astype(bool).tolist(),
    }
    if times.scale == _BARYCENTRIC_TIME_SCALE:
        fields["time_bjd_tdb"] = times.jd.tolist()
    return fields


def _search_values(result: Any, transfer_model: type[BaseModel]) -> Any:
    """Write a period-search or dip-search result with the app's key names.

    Parameters
    ----------
    result : `Periodogram` or `TransitCandidate`
        The result.
    transfer_model : `type` [`BaseModel`]
        `StarPeriodogramTransfer` or `StarTransitTransfer`.

    Returns
    -------
    values : `pydantic.BaseModel`
        The result; ``note`` is the one text made of the result's ``notes``.
    """
    values = result.model_dump(mode="json", exclude={"notes", "verdict_checks"})
    values["note"] = " ".join(result.notes)
    values["verdict_checks"] = [_camel_keys(check.model_dump(mode="json")) for check in result.verdict_checks]
    return transfer_model(**values)


def _setup_values(variability: Any) -> StarSetupVariabilityTransfer:
    """Write the variability result of one setup and filter for the app.

    Parameters
    ----------
    variability : `Variability`
        The record of one setup and filter.

    Returns
    -------
    setup : `StarSetupVariabilityTransfer`
        The record, with its period search and dip search.
    """
    values = variability.model_dump(mode="json", exclude={"periodogram", "transit_candidate"})
    periodogram = variability.periodogram
    transit = variability.transit_candidate
    return StarSetupVariabilityTransfer(
        **values,
        periodogram=None if periodogram is None else _search_values(periodogram, StarPeriodogramTransfer),
        transit_candidate=None if transit is None else _search_values(transit, StarTransitTransfer),
    )


def _variability_fields(variability: Any, setup: StarSetupVariabilityTransfer) -> dict[str, Any]:
    """Read the variability numbers of the main setup into photometry fields.

    Parameters
    ----------
    variability : `Variability`
        The record of the star's main setup and filter.
    setup : `StarSetupVariabilityTransfer`
        The same record, written for the app.

    Returns
    -------
    fields : `dict`
        The `StarPhotometryTransfer` fields the record fills.
    """
    return {
        "variability_score": variability.score,
        "excess_scatter": variability.excess_scatter,
        "reduced_chi_square": variability.reduced_chi_square,
        "stetson_j": variability.stetson_j,
        "coefficient_of_variation": variability.coefficient_of_variation,
        "false_alarm_probability": variability.p_value,
        "false_discovery_q_value": variability.q_value,
        "between_session_amplitude_mag": variability.between_session_amplitude_mag,
        "between_session_significance": variability.between_session_significance,
        "not_judged_reason": variability.reason,
        "periodogram": setup.periodogram,
        "transit_candidate": setup.transit_candidate,
    }


def _session_values(session: Any) -> StarSessionTransfer:
    """Write one session's photometry summary with the app's key names.

    Parameters
    ----------
    session : `SessionPhotometry`
        The session's summary.

    Returns
    -------
    values : `StarSessionTransfer`
        The summary; ``tie_err`` is ``tie_uncertainty``.
    """
    values = session.model_dump(mode="json", exclude={"ensemble_median_flux", "tie_err"})
    return StarSessionTransfer(
        **values,
        ensemble_median_flux=_plain_number(session.ensemble_median_flux),
        tie_uncertainty=session.tie_err,
    )


def _summary_fields(summary: Any) -> dict[str, Any]:
    """Read the photometry summary into photometry fields.

    Parameters
    ----------
    summary : `PhotometrySummary`
        The star's summary (sessions, crowding, mean flux).

    Returns
    -------
    fields : `dict`
        The `StarPhotometryTransfer` fields the summary fills.
    """
    fields: dict[str, Any] = {
        "session_summaries": [_session_values(session) for session in summary.sessions],
        "mean_flux": _plain_number(summary.mean_flux),
        "light_curve_withheld_reason": summary.reason,
        "generated_by_job_id": summary.job_id or None,
    }
    crowding = summary.crowding
    if crowding is not None:
        fields.update({
            "nearest_neighbor_distance_px": _plain_number(crowding.nearest_neighbor_distance),
            "nearest_neighbor_flux_ratio": crowding.nearest_neighbor_flux_ratio,
            "masked_sky_fraction": crowding.masked_sky_fraction,
            "crowded": crowding.crowded,
        })
    return fields


def _photometry_transfer(star: Any) -> StarPhotometryTransfer:
    """Build the photometry record the app reads from a star's records.

    Parameters
    ----------
    star : `StellarObject`
        The star, with its light curve, variability and photometry summary.

    Returns
    -------
    photometry : `StarPhotometryTransfer`
        The record. It is empty for a star with no photometry.
    """
    fields: dict[str, Any] = {}
    light_curve = star.light_curve
    if light_curve is not None and len(light_curve) > 0:
        fields.update(_light_curve_lists(light_curve))
    if star.variability:
        setups = [_setup_values(record) for record in star.variability]
        fields["setups"] = setups
        # The single numbers are those of the setup with the most points.
        main = max(range(len(setups)), key=lambda index: setups[index].point_count)
        fields.update(_variability_fields(star.variability[main], setups[main]))
    summary = star.photometry
    if summary is not None:
        fields.update(_summary_fields(summary))
    return StarPhotometryTransfer(**fields)


def _number(value: Any) -> float | None:
    """Give a table value as a plain number.

    Parameters
    ----------
    value : `astropy.units.Quantity`, `float` or `None`
        A cell of a features-table column.

    Returns
    -------
    number : `float` or `None`
        The number in the cell's own unit, `None` for a missing value (NaN).
    """
    number = float(getattr(value, "value", value))
    return None if np.isnan(number) else number


# The flag in a features row's private ``_flags`` column that marks nebula
# light: a line the sky bands show too, so it is not the star's own.
_NEBULA_LIGHT_FLAG = "nebula_light"


def _feature_rows(features: Any) -> list[StarSpectralFeatureTransfer]:
    """Write the rows of a spectrum's features table for the app.

    Parameters
    ----------
    features : `astropy.table.QTable`
        The spectrum's table of tested lines.

    Returns
    -------
    rows : `list` [`StarSpectralFeatureTransfer`]
        One entry per row. A line the library marked as not seen because the
        sky bands show it too gets the verdict ``nebula_light``.
    """
    rows = []
    has_flags = "_flags" in features.colnames
    for row in features:
        blended_with = str(row["blended_with"]) or None
        # Spectra saved before the column existed have none: unknown.
        expected_text = (
            str(row["expected_by_best_fit"]) if "expected_by_best_fit" in features.colnames else ""
        )
        verdict = str(row["verdict"])
        if verdict == "not_seen" and has_flags and _NEBULA_LIGHT_FLAG in str(row["_flags"]).split(","):
            verdict = "nebula_light"
        rows.append(
            StarSpectralFeatureTransfer(
                name=str(row["name"]),
                rest_wavelength=_number(row["rest_wavelength"]),
                line_type=str(row["line_type"]),
                measured_wavelength=_number(row["measured_wavelength"]),
                depth=_number(row["depth"]),
                depth_lower=_number(row["depth_lower"]),
                depth_upper=_number(row["depth_upper"]),
                equivalent_width=_number(row["equivalent_width"]),
                equivalent_width_err=_number(row["equivalent_width_err"]),
                significance=_number(row["significance"]),
                p_value=_number(row["p_value"]),
                verdict=verdict,
                blended_with=blended_with,
                expected_by_best_fit={"yes": True, "no": False}.get(expected_text),
            )
        )
    return rows


def _spectrum_arrays(spectrum: Any) -> dict[str, Any]:
    """Turn a spectrum's data into the lists the app reads.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The star's spectrum.

    Returns
    -------
    fields : `dict`
        The wavelengths in Angstroms, the brightness and its 1-sigma error.
        The brightness is the response-corrected one when the spectrum was
        corrected, and ``responseCorrectedIntensities`` repeats it.
    """
    data = spectrum.data
    flux = np.asarray(data.flux.value, dtype=float).tolist()
    errors = None if data.uncertainty is None else np.asarray(data.uncertainty.array, dtype=float).tolist()
    fields: dict[str, Any] = {
        "wavelengths_angstrom": np.asarray(data.spectral_axis.to_value("AA"), dtype=float).tolist(),
        "intensities": flux,
        "intensity_errors": errors,
    }
    if data.meta.get("is_response_corrected"):
        fields["response_corrected_intensities"] = flux
        fields["response_corrected_intensity_errors"] = errors
    return fields


def _spectrum_records(spectrum: Any) -> dict[str, Any]:
    """Turn a spectrum's classification and record groups into app fields.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The star's spectrum.

    Returns
    -------
    fields : `dict`
        The type, the line-test limits, the extraction, calibration and
        quality records, under the app's field names.
    """
    classification = spectrum.classification
    extraction = spectrum.extraction
    calibration = spectrum.calibration
    return {
        "self_determined_spectral_type": classification.spectral_type or "",
        "spectral_type_range": (
            None if classification.spectral_type_range is None else list(classification.spectral_type_range)
        ),
        "class_probability": classification.class_probability,
        "self_determined_spectral_type_note": classification.reason or "",
        "reddening_ebv": classification.reddening_ebv,
        "reddening_ebv_lower": classification.reddening_ebv_lower,
        "reddening_ebv_upper": classification.reddening_ebv_upper,
        "redshift": classification.redshift,
        "redshift_err": classification.redshift_err,
        "is_emission_line_source": classification.is_emission_source,
        "features": _feature_rows(spectrum.features),
        "reference_spectra": [
            {
                "role": curve.role,
                "type": curve.reference_type,
                "wavelengths_angstrom": curve.wavelengths_angstrom,
                "flux": curve.flux,
            }
            for curve in spectrum.reference_spectra
        ],
        "p_value_method": spectrum.features.meta.get("p_value_method"),
        "detection_label_limits": spectrum.features.meta.get("detection_label_limits"),
        "star_position_px": extraction.star_position_px,
        "requested_wavelength_range_angstrom": extraction.requested_wavelength_range_angstrom,
        "valid_fraction": extraction.valid_fraction,
        "rectangle": extraction.rectangle,
        "detected_angle": extraction.detected_angle_deg,
        "dispersion_angle": extraction.dispersion_angle_deg,
        "resolution_element_angstrom": extraction.resolution_element_angstrom,
        "measured_line_spread": _dump(extraction.measured_line_spread),
        "extraction_radius": extraction.extraction_radius_px,
        "neighbor_wing_status": extraction.neighbor_wing_status,
        "neighbor_share_estimate": extraction.neighbor_share_estimate,
        "neighbor_overlap_count": extraction.neighbor_overlap_count,
        "possible_neighbor_contamination": extraction.possible_neighbor_contamination,
        "counts_per_second_factor": extraction.counts_per_second_factor,
        "extraction_diagnostics": _dump(extraction.extraction_diagnostics),
        "wavelength_zero_point": _dump(calibration.wavelength_zero_point),
        "extinction_correction": _dump(calibration.extinction_correction),
        "differential_refraction": _dump(calibration.differential_refraction),
        "catalog_comparison": _dump(spectrum.quality.catalog_comparison),
        "gaia_xp_comparison": _dump(spectrum.quality.gaia_xp_comparison),
        "generated_by_job_id": spectrum.job_id or None,
    }


def _spectroscopy_transfer(star: Any) -> StarSpectroscopyTransfer:
    """Build the spectroscopy record the app reads from a star's spectrum.

    Parameters
    ----------
    star : `StellarObject`
        The star. Its best spectrum (the highest signal-to-noise ratio) is
        the one sent.

    Returns
    -------
    spectroscopy : `StarSpectroscopyTransfer`
        The record. It is empty for a star with no spectrum.
    """
    spectrum = star.spectrum
    if spectrum is None:
        return StarSpectroscopyTransfer()
    fields = _spectrum_arrays(spectrum)
    fields.update(_spectrum_records(spectrum))
    return StarSpectroscopyTransfer(**fields)


def _plot_data(spectroscopy: StarSpectroscopyTransfer) -> dict[str, list[float]]:
    """Format a spectrum for the app's graph.

    Parameters
    ----------
    spectroscopy : `StarSpectroscopyTransfer`
        The spectroscopy record.

    Returns
    -------
    plot_data : `dict`
        ``"wavelengths"`` (x axis, Angstroms) and ``"intensities"`` (y axis).
        A wavelength list that ends under 2000 was in nanometers and is
        converted. Both lists are empty when there is no spectrum.
    """
    wavelengths = spectroscopy.wavelengths_angstrom
    intensities = spectroscopy.intensities
    if not wavelengths or not intensities:
        return {"wavelengths": [], "intensities": []}
    if max(wavelengths) < _NANOMETER_LIMIT:
        wavelengths = [wavelength * _ANGSTROMS_PER_NANOMETER for wavelength in wavelengths]
    return {"wavelengths": [float(w) for w in wavelengths], "intensities": [float(f) for f in intensities]}


def _catalog_fields(star: Any) -> dict[str, Any]:
    """Read a star's catalog record into the app's catalog fields.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    fields : `dict`
        The `StarTransfer` fields the catalog record fills; just the empty
        defaults for a star no catalog named.
    """
    catalog = star.catalog
    if catalog is None:
        return {}
    variability = catalog.variability
    vsx = None if variability is None else variability.vsx
    match = catalog.quality
    fields: dict[str, Any] = {
        "aliases": list(catalog.aliases),
        "magnitude": catalog.mag,
        "b_minus_v": catalog.b_minus_v,
        "spectral_type": star_spectral_type_text(star),
        "stellar_spectral_type": star_spectral_type_text(star),
        "is_catalog_identified": True,
        "simbad_object_types": "|".join(catalog.object_types),
        "gaia_dr3_source_id": catalog.gaia_source_id,
        "gaia_variable_flag": "" if variability is None else variability.gaia_flag or "",
        "catalog_source": catalog.source,
        "catalog_reddening_ebv": catalog.reddening_ebv,
        "catalog_match_quality": (
            None
            if match is None
            else {
                "matchedVia": match.matched_via,
                "separationArcsec": float(match.separation.arcsec),
                "isAmbiguous": match.is_ambiguous,
                "generatedByJobId": catalog.job_id or None,
            }
        ),
    }
    if vsx is not None:
        fields.update({
            "vsx_variability_type": vsx.type,
            "vsx_bright_magnitude": vsx.bright_mag,
            "vsx_faint_magnitude": vsx.faint_mag,
            "vsx_amplitude_mag": vsx.amplitude_mag,
            "vsx_period_days": vsx.period_days,
            "vsx_magnitude_band": vsx.band,
            "vsx_range_checked": vsx.range_checked,
        })
    return fields


def star_to_transfer(star: Any, detection: dict[str, Any] | None = None) -> StarTransfer:
    """Fill the star record the app reads from the approved star records.

    Parameters
    ----------
    star : `StellarObject`
        The star. Its light curve and spectra load on first use.
    detection : `dict`, optional
        The star's row in the detections of a stack (``xcentroid``,
        ``ycentroid``, ``flux`` and ``fwhm`` as plain numbers), if one is
        known. It fills ``starData`` and ``flux``.

    Returns
    -------
    transfer : `StarTransfer`
        The record, ready to send. ``radiusPx`` stays empty: the records hold
        the star's width (``fwhm``) but no radius.
    """
    right_ascension, declination = star_position_degrees(star)
    photometry = _photometry_transfer(star)
    spectroscopy = _spectroscopy_transfer(star)
    light_curve_length = 0 if star.light_curve is None else len(star.light_curve)
    coefficient = photometry.coefficient_of_variation
    return StarTransfer(
        id=star.id,
        name=star.name,
        right_ascension=right_ascension,
        declination=declination,
        flux=None if detection is None else detection.get("flux"),
        star_data={} if detection is None else dict(detection),
        photometry=photometry,
        spectroscopy=spectroscopy,
        target_ids=list(star.target_ids),
        variability_score=None if coefficient is None else coefficient * 100.0,
        has_spectra=bool(star.spectra),
        has_catalog_magnitude=star_has_catalog_magnitude(star),
        can_run_period_search=light_curve_length >= _MINIMUM_POINTS_FOR_PERIOD_SEARCH,
        can_run_transit_search=light_curve_length >= _MINIMUM_POINTS_FOR_TRANSIT_SEARCH,
        has_photometry=star.light_curve is not None,
        plot_data=_plot_data(spectroscopy),
        **_catalog_fields(star),
    )
