"""Purpose: Send a star to the app in the shape the app reads today.

Description: The libraries describe a star with the approved records (`sky`,
`catalog`, `light_curve`, `variability`, `spectra`; issue #239). The screens
still read the older shape: one record with ``ra``, ``dec``, ``magnitude``,
``photometry`` (the light curve as parallel lists) and ``spectroscopy`` (the
spectrum arrays and its lines). `star_to_transfer` fills that shape from the
approved records, so the screens keep working until they read the new records
(the app screens step of #239). The transfer models hold plain numbers, text
and lists: astropy values (positions, times, quantities, spectra, tables) are
turned into floats and lists here. The key names (camelCase) are the app's
and the code generator writes them to ``backendTypes.ts`` under the names the
app uses (``Spectrum``, ``PhotometryResult`` and ``SpectroscopyResult``).

A few items have no home in the approved records yet. They are filled from
the star's older fields, in one place (`_older_spectroscopy_fields`), or left
empty; each is listed in the comments there.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

# The old plot of a spectrum was in Angstroms. A wavelength list whose
# largest value is under this number was given in nanometers (10 A each).
_NANOMETER_LIMIT = 2000
_ANGSTROMS_PER_NANOMETER = 10

# A light-curve time column is on the BJD_TDB basis when its scale is TDB.
_BARYCENTRIC_TIME_SCALE = "tdb"


class StarPhotometryTransfer(BaseModel):
    """The star's brightness over time, as the app reads it.

    The lists hold one entry per light-curve point, in time order. Records
    the app does not read keep their names and stay empty when the approved
    records hold no value for them.
    """

    model_config = ConfigDict(populate_by_name=True)

    timestamps: list[datetime] = Field(default_factory=list, alias="timestamps")
    fluxes: list[float] = Field(default_factory=list, alias="fluxes")
    fluxes_normalized: list[float] = Field(default_factory=list, alias="fluxesNormalized")
    fluxes_detrended: list[float] = Field(default_factory=list, alias="fluxesDetrended")
    airmasses: list[float] = Field(default_factory=list, alias="airmasses")
    magnitudes: list[float] = Field(default_factory=list, alias="magnitudes")
    is_saturated: list[bool] = Field(default_factory=list, alias="isSaturated")
    saturated_points_removed: int = Field(default=0, alias="saturatedPointsRemoved")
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
    periodogram: dict[str, Any] | None = Field(default=None, alias="periodogram")
    transit_candidate: dict[str, Any] | None = Field(default=None, alias="transitCandidate")
    mean_flux: float | None = Field(default=None, alias="meanFlux")
    coefficient_of_variation: float | None = Field(default=None, alias="coefficientOfVariation")
    input_quality: dict[str, Any] | None = Field(default=None, alias="inputQuality")
    output_quality: dict[str, Any] | None = Field(default=None, alias="outputQuality")
    generated_by_job_id: str | None = Field(default=None, alias="generatedByJobId")
    session_summaries: list[dict[str, Any]] = Field(default_factory=list, alias="sessionSummaries")
    between_session_amplitude_mag: float | None = Field(default=None, alias="betweenSessionAmplitudeMag")
    between_session_significance: float | None = Field(default=None, alias="betweenSessionSignificance")
    instrumental_mag: float | None = Field(default=None, alias="instrumentalMag")
    rms_mag: float | None = Field(default=None, alias="rmsMag")
    excess_scatter: float | None = Field(default=None, alias="excessScatter")
    reduced_chi_square: float | None = Field(default=None, alias="reducedChiSquare")
    stetson_j: float | None = Field(default=None, alias="stetsonJ")
    variability_score: float | None = Field(default=None, alias="variabilityScore")
    false_alarm_probability: float | None = Field(default=None, alias="falseAlarmProbability")
    false_discovery_q_value: float | None = Field(default=None, alias="falseDiscoveryQValue")


class StarSpectroscopyTransfer(BaseModel):
    """The star's spectrum and what it suggests, as the app reads it.

    Arrays are plain lists. Records the app does not read keep their names
    and stay empty when the approved records hold no value for them.
    """

    model_config = ConfigDict(populate_by_name=True)

    wavelengths_angstrom: list[float] = Field(default_factory=list, alias="wavelengthsAngstrom")
    intensities: list[float] = Field(default_factory=list, alias="intensities")
    intensity_errors: list[float] | None = Field(default=None, alias="intensityErrors")
    quantum_efficiency_corrected_intensities: list[float] | None = Field(
        default=None,
        alias="quantumEfficiencyCorrectedIntensities",
    )
    response_corrected_intensities: list[float] | None = Field(
        default=None,
        alias="responseCorrectedIntensities",
    )
    response_corrected_intensity_errors: list[float] | None = Field(
        default=None,
        alias="responseCorrectedIntensityErrors",
    )
    intensity_noise_model: dict[str, Any] | None = Field(default=None, alias="intensityNoiseModel")
    self_determined_spectral_type: str = Field(default="", alias="selfDeterminedSpectralType")
    self_determined_spectral_type_rms: float | None = Field(
        default=None,
        alias="selfDeterminedSpectralTypeRms",
    )
    self_determined_spectral_type_note: str = Field(default="", alias="selfDeterminedSpectralTypeNote")
    self_determined_spectral_type_candidates: list[dict[str, Any]] = Field(
        default_factory=list,
        alias="selfDeterminedSpectralTypeCandidates",
    )
    probable_spectral_features: list[dict[str, Any]] = Field(
        default_factory=list,
        alias="probableSpectralFeatures",
    )
    emission_lines: list[dict[str, Any]] = Field(default_factory=list, alias="emissionLines")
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
    input_quality: dict[str, Any] | None = Field(default=None, alias="inputQuality")
    stage_quality: list[dict[str, Any]] = Field(default_factory=list, alias="stageQuality")
    wavelength_zero_point: dict[str, Any] | None = Field(default=None, alias="wavelengthZeroPoint")
    reddening: dict[str, Any] | None = Field(default=None, alias="reddening")
    line_index_classification: dict[str, Any] | None = Field(default=None, alias="lineIndexClassification")
    extraction_diagnostics: dict[str, Any] | None = Field(default=None, alias="extractionDiagnostics")
    extinction_correction: dict[str, Any] | None = Field(default=None, alias="extinctionCorrection")
    differential_refraction: dict[str, Any] | None = Field(default=None, alias="differentialRefraction")
    gaia_xp_comparison: dict[str, Any] | None = Field(default=None, alias="gaiaXpComparison")
    generated_by_job_id: str | None = Field(default=None, alias="generatedByJobId")
    rms_gap_to_second_best: float | None = Field(
        default=None,
        alias="rmsGapToSecondBest",
        description="Measure how much closer the best reference is than the runner-up.",
    )
    rms_gap_to_next_class: float | None = Field(
        default=None,
        alias="rmsGapToNextClass",
        description="Measure how much closer the best reference is than the next class.",
    )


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
    session_matches: list[dict[str, Any]] = Field(default_factory=list, alias="sessionMatches")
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

    A star a catalog named is shown where the catalog puts it, as the app
    always has; any other star at the position we measured.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    degrees : `tuple` [`float` or `None`, `float` or `None`]
        ``(right ascension, declination)``; both `None` when the star has none.
    """
    return _degrees(star.catalog.sky if star.catalog is not None else star.sky)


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


def own_spectral_type_score(star: Any) -> float | None:
    """Give how closely a star's spectrum matched its best reference type.

    The approved classification holds no match score, so this reads the older
    ``spectroscopy`` result (see `_older_spectroscopy_fields`).

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    score : `float` or `None`
        The relative RMS of the best match (lower is closer); `None` for a
        star with no spectrum or no match yet.
    """
    if star.spectrum is None or star.spectroscopy is None:
        return None
    return star.spectroscopy.self_determined_spectral_type_rms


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


def _periodogram_values(periodogram: Any) -> dict[str, Any]:
    """Write a period-search result with the app's key names.

    Parameters
    ----------
    periodogram : `Periodogram`
        The result.

    Returns
    -------
    values : `dict`
        The result with camelCase keys; ``notes`` is the one ``note`` text.
    """
    values = periodogram.model_dump(mode="json", exclude={"notes", "verdict_checks"})
    values["note"] = " ".join(periodogram.notes)
    values["verdict_checks"] = [_camel_keys(check) for check in _checks(periodogram)]
    return _camel_keys(values)


def _transit_values(candidate: Any) -> dict[str, Any]:
    """Write a dip-search result with the app's key names.

    Parameters
    ----------
    candidate : `TransitCandidate`
        The result.

    Returns
    -------
    values : `dict`
        The result with camelCase keys; ``notes`` is the one ``note`` text.
    """
    return _periodogram_values(candidate)


def _checks(record: Any) -> list[dict[str, Any]]:
    """Dump the verdict checks of a search result.

    Parameters
    ----------
    record : `Periodogram` or `TransitCandidate`
        The result.

    Returns
    -------
    checks : `list` [`dict`]
        One dictionary per check, with snake_case keys.
    """
    return [check.model_dump(mode="json") for check in record.verdict_checks]


def _variability_fields(variability: Any) -> dict[str, Any]:
    """Read the variability numbers of a star into photometry fields.

    Parameters
    ----------
    variability : `Variability`
        The record of the star's main setup and filter.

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
        "periodogram": None
        if variability.periodogram is None
        else _periodogram_values(variability.periodogram),
        "transit_candidate": (
            None if variability.transit_candidate is None else _transit_values(variability.transit_candidate)
        ),
    }


def _session_values(session: Any) -> dict[str, Any]:
    """Write one session's photometry summary with the app's key names.

    Parameters
    ----------
    session : `SessionPhotometry`
        The session's summary.

    Returns
    -------
    values : `dict`
        The summary with camelCase keys; ``tie_err`` is ``tieUncertainty``.
    """
    return {
        "sessionId": session.session_id,
        "pointCount": session.point_count,
        "medianNormalizedFlux": session.median_normalized_flux,
        "normalizedFluxScatter": session.normalized_flux_scatter,
        "comparisonStarCount": session.comparison_star_count,
        "ensembleMedianFlux": _plain_number(session.ensemble_median_flux),
        "comparisonStarIds": list(session.comparison_star_ids),
        "comparisonScatterMag": session.comparison_scatter_mag,
        "comparisonRejectedCount": session.comparison_rejected_count,
        "tieStatus": session.tie_status,
        "tieFactor": session.tie_factor,
        "tieUncertainty": session.tie_err,
    }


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
        # The app shows one set of numbers per star: the setup that has
        # the most points.
        main = max(star.variability, key=lambda record: record.point_count)
        fields.update(_variability_fields(main))
    # The library's private accessor, until step 3h makes it public.
    summary = star._photometry_summary()
    if summary is not None:
        fields.update(_summary_fields(summary))
    return StarPhotometryTransfer(**fields)


def _older_spectroscopy_fields(star: Any) -> dict[str, Any]:
    """Read the spectrum items the approved records do not hold yet.

    The screens read these from the star's older ``spectroscopy`` result: the
    absorption and emission line lists in their older dictionary shape, the
    spectral type candidates with their match scores (``rms``) and the stage
    checks. The new ``features`` table holds fewer values per line and the
    new classification holds no candidates, so they cannot be rebuilt. Step
    3h cannot remove the older result until the screens read the new records
    or the library keeps these values.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    fields : `dict`
        The `StarSpectroscopyTransfer` fields they fill; empty when the star
        has no older result.
    """
    older = star.spectroscopy
    if older is None:
        return {}
    return {
        "self_determined_spectral_type_rms": older.self_determined_spectral_type_rms,
        "self_determined_spectral_type_candidates": older.self_determined_spectral_type_candidates,
        "probable_spectral_features": older.probable_spectral_features,
        "emission_lines": older.emission_lines,
        "stage_quality": [_dump(checkpoint) for checkpoint in older.stage_quality],
        "rms_gap_to_second_best": older.rms_gap_to_second_best,
        "rms_gap_to_next_class": older.rms_gap_to_next_class,
    }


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
        "self_determined_spectral_type_note": classification.reason or "",
        "is_emission_line_source": classification.is_emission_source,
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
    fields.update(_older_spectroscopy_fields(star))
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
