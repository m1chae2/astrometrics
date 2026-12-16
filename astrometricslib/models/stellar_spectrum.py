"""Purpose: The approved record of one star's spectrum (issue #239, step 3f).

Description: `StellarSpectrum` is a holder record. It holds a specutils
`Spectrum` in `data` (it does not subclass it) next to everything else a
reader needs to judge that spectrum: which star and stack it came from, what
the classifier made of it, the lines it found, how the wavelengths and the
brightness were calibrated, how the light was read off the image, and how far
to trust it.

The record sits beside today's `SpectroscopyResult` on `StellarObject`.
Nothing old is removed yet. `_from_legacy` builds the new record from today's
result, so the transition can fill the new field from the old data. The arrays
of the spectrum live in a sidecar FITS file today, so the caller reads them
and passes them in (see `LegacySpectrumContext`).

The module holds no calculation beyond reshaping: it maps today's names and
verdicts to the approved ones and writes the line list as a table.
"""

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import astropy.units as u
import numpy as np
from astropy.nddata import StdDevUncertainty
from astropy.table import QTable
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.astropy_fields import AstropyRecord, QTableField, SpectrumField
from astrometricslib.models.measured_line_spread import MeasuredLineSpread
from astrometricslib.models.quality.gaia_xp_comparison import GaiaXpComparison
from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.product_quality import SpectrumQuality
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.quality.spectroscopy_quality import CatalogComparison
from astrometricslib.models.spectrum_records import (
    DifferentialRefractionRecord,
    ExtinctionCorrectionRecord,
    SpectralExtractionDiagnostics,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord

if TYPE_CHECKING:
    from specutils import Spectrum

    from astrometricslib.models.stellar_source import SpectroscopyResult

# The names of the spectrum arrays in the sidecar FITS file, as
# `read_spectrum_file` returns them (the stored key of each array).
_WAVELENGTH_KEY = "wavelengthsAngstrom"
_RAW_FLUX_KEY = "intensities"
_RAW_FLUX_ERROR_KEY = "intensityErrors"
_RESPONSE_FLUX_KEY = "responseCorrectedIntensities"
_RESPONSE_FLUX_ERROR_KEY = "responseCorrectedIntensityErrors"

LineType = Literal["absorption", "band", "emission"]
"""What kind of feature a line row is."""

LineVerdict = Literal["detected", "possible", "not_seen", "not_measurable"]
"""What the test concluded about a line."""

# Today's verdict words mapped to the approved four. The absorption test
# (spectral_feature_detector) and the emission test (emission_line_detector)
# each have their own words:
# - detected, possible, not_measurable keep their meaning;
# - not_detected (absorption) and not_seen (emission) both mean "tested, and
#   nothing was there", which is `not_seen`;
# - inconclusive (absorption) was a weak dip below "possible", with too little
#   depth to say either way, so it reads as `not_seen`;
# - unclear (emission) sits between detected and not seen, as `possible` does;
# - nebula_light (emission) is a line the sky bands show too, so it is not the
#   star's own, which is `not_seen` (the row's `blended_with` says "sky");
# - not_covered (either) means the spectrum does not reach the line: the row
#   is left out, because a line that was never tested has no verdict.
_VERDICT_MAP: dict[str, LineVerdict | None] = {
    "detected": "detected",
    "possible": "possible",
    "inconclusive": "not_seen",
    "not_detected": "not_seen",
    "not_measurable": "not_measurable",
    "unclear": "possible",
    "not_seen": "not_seen",
    "nebula_light": "not_seen",
    "not_covered": None,
}

# How far from an emission line the continuum level is read, in Angstroms.
# The emission test fits each line's own local continuum over a region of
# about this size, so the same scale stands for "the light around the line".
_CONTINUUM_WINDOW_ANGSTROM = 300.0

# The name of the sky that blocks a nebula-light line, written in
# `blended_with` for such a row.
_SKY_BLEND_NAME = "sky bands (nebula light)"

# How the p-value of the absorption test was made, as spectral_feature_detector
# states it (`P_VALUE_METHOD`): calibrated on the spectrum's own control
# positions. The emission test has no p-value, so its rows hold NaN.
_P_VALUE_METHOD = "control_windows"


class SpectrumClassification(BaseModel):
    """What the classifier concluded about a star's spectrum.

    A value that is `None` was not measured; `reason` says why when that is
    worth saying.

    Attributes
    ----------
    spectral_type : `str` or `None`
        The spectral type found from this star's own spectrum, such as
        ``"K2"``. It is not the catalog's type.
    spectral_type_range : `tuple` [`str`, `str`] or `None`
        The two types that bound the 68% range of the type (best guess
        within one standard deviation), earlier type first.
    class_probability : `float` or `None`
        How likely it is, from 0 to 1, that the spectral class (the letter)
        is right.
    reddening_ebv : `float` or `None`
        How much interstellar dust reddened the star, as E(B-V) in
        magnitudes, found from this spectrum. Set only after the
        across-all-stars check passes.
    reddening_ebv_lower, reddening_ebv_upper : `float` or `None`
        The 68% range of `reddening_ebv`. Reddening cannot be below zero, so
        the range is not symmetric.
    redshift : `float` or `None`
        How far the spectral lines are shifted to longer wavelengths (the
        speed of the source along the line of sight divided by the speed of
        light). Measured for emission-line objects only.
    redshift_err : `float` or `None`
        The 1-sigma error bar of `redshift`.
    is_emission_source : `bool`
        True when at least two emission lines were found, so the spectrum
        looks like glowing gas and not like a star.
    reason : `str` or `None`
        Why no type was found, or `None` when one was.
    """

    model_config = ConfigDict(frozen=True)

    spectral_type: str | None = None
    spectral_type_range: tuple[str, str] | None = None
    class_probability: float | None = None
    reddening_ebv: float | None = None
    reddening_ebv_lower: float | None = None
    reddening_ebv_upper: float | None = None
    redshift: float | None = None
    redshift_err: float | None = None
    is_emission_source: bool = False
    reason: str | None = None


class InstrumentResponseRecord(BaseModel):
    """Which instrument response was divided out of a spectrum.

    The response is the smooth tilt that the grating, the optics, the air and
    the sensor put on every spectrum. It was found once from a star of known
    type. A field that today's records do not hold is `None`.

    Attributes
    ----------
    is_applied : `bool`
        True when the spectrum's brightness was corrected with a response.
    camera_name : `str` or `None`
        The camera the response was derived for.
    standard_star : `str` or `None`
        The reference star, or its type, the response was derived against.
    reference_source : `str` or `None`
        Where the reference spectrum came from, in a few words.
    reference_airmass : `float` or `None`
        The airmass (how much air the light crossed, 1.0 straight overhead)
        of the standard star's observation. The response includes the air's
        dimming at this airmass.
    """

    model_config = ConfigDict(frozen=True)

    is_applied: bool = False
    camera_name: str | None = None
    standard_star: str | None = None
    reference_source: str | None = None
    reference_airmass: float | None = None


class SpectrumCalibration(BaseModel):
    """How a spectrum's wavelengths and brightness were calibrated.

    Attributes
    ----------
    wavelength_zero_point : `WavelengthZeroPointRecord` or `None`
        The shift of the wavelength scale measured from known lines, and
        whether it was removed.
    extinction_correction : `ExtinctionCorrectionRecord` or `None`
        Whether the airmass correction was applied, and with which airmasses.
    differential_refraction : `DifferentialRefractionRecord` or `None`
        What the correction for the air bending blue light more than red
        light did to the wavelengths.
    instrument_response : `InstrumentResponseRecord` or `None`
        The response that was divided out of the brightness.
    """

    model_config = ConfigDict(frozen=True)

    wavelength_zero_point: WavelengthZeroPointRecord | None = None
    extinction_correction: ExtinctionCorrectionRecord | None = None
    differential_refraction: DifferentialRefractionRecord | None = None
    instrument_response: InstrumentResponseRecord | None = None


class SpectrumExtraction(BaseModel):
    """How the star's light was read off the image.

    Plain numbers carry a short unit suffix (`_px`, `_deg`, `_angstrom`).
    Arrays along the trail (its centerline and width, the second-order ratio
    and the neighbor-wing fraction) are not kept here; they stay in the
    spectrum's FITS file.

    Attributes
    ----------
    star_position_px : `list` [`float`] or `None`
        Where the zero-order image of the star sits, as ``[x, y]`` in the
        spectroscopy image.
    rectangle : `Any` or `None`
        The pixel box around the spectrum trail, kept to redraw it.
    detected_angle_deg : `float` or `None`
        The tilt of the trail as first measured, before any cleanup.
    dispersion_angle_deg : `float` or `None`
        The tilt of the trail that was used.
    extraction_radius_px : `int` or `None`
        How many pixels out from the center the light was gathered.
    extraction_diagnostics : `SpectralExtractionDiagnostics` or `None`
        How the sky beside the trail was read and how wide the box was.
    measured_line_spread : `MeasuredLineSpread` or `None`
        How much the instrument blurred the spectrum at each wavelength.
    resolution_element_angstrom : `float` or `None`
        How much the instrument blurred the spectrum, in Angstroms. `None`
        when the trail width was not available and a fixed fallback was used.
    neighbor_wing_status : `str` or `None`
        What the neighbor-wing correction did, in words.
    neighbor_share_estimate : `float` or `None`
        A rough share of the box light that came from neighbor stars.
    neighbor_overlap_count : `int`
        How many neighbors have a trail alongside this one.
    possible_neighbor_contamination : `list` [`dict`] or `None`
        Wavelength windows where another star's position falls inside the
        reading box.
    valid_fraction : `float` or `None`
        The share, from 0 to 1, of the requested samples that were on the
        image and inside the camera's range.
    requested_wavelength_range_angstrom : `list` [`float`] or `None`
        The wavelength range asked for, ``[lowest, highest]``, before any
        samples were dropped.
    counts_per_second_factor : `float` or `None`
        Multiply the stored brightness by this to get detector counts per
        second. `None` when the image did not say enough.
    """

    model_config = ConfigDict(frozen=True)

    star_position_px: list[float] | None = None
    rectangle: Any | None = None
    detected_angle_deg: float | None = None
    dispersion_angle_deg: float | None = None
    extraction_radius_px: int | None = None
    extraction_diagnostics: SpectralExtractionDiagnostics | None = None
    measured_line_spread: MeasuredLineSpread | None = None
    resolution_element_angstrom: float | None = None
    neighbor_wing_status: str | None = None
    neighbor_share_estimate: float | None = None
    neighbor_overlap_count: int = 0
    possible_neighbor_contamination: list[dict[str, float | None]] | None = None
    valid_fraction: float | None = None
    requested_wavelength_range_angstrom: list[float] | None = None
    counts_per_second_factor: float | None = None


class StellarSpectrumQuality(SpectrumQuality):
    """How far to trust one spectrum.

    The fields are the registered quality metrics of a spectrum (the input
    and stage checks among them), each a `QualityEntry`; the headline is the
    signal-to-noise ratio from the propagated uncertainty. Two comparisons
    sit beside them. The limits that turned line statistics into verdicts are
    in the ``features`` table's metadata (``detection_label_limits``).
    Holds judgements of trust only, never measurements of the star.

    Attributes
    ----------
    catalog_comparison : `CatalogComparison` or `None`
        Our spectral type and reddening next to the catalog's.
    gaia_xp_comparison : `GaiaXpComparison` or `None`
        The comparison with the star's Gaia XP spectrum (a low-resolution
        spectrum measured by the Gaia satellite).
    """

    catalog_comparison: CatalogComparison | None = None
    gaia_xp_comparison: GaiaXpComparison | None = None


class StellarSpectrum(AstropyRecord):
    """One star's spectrum from one Star Analyzer stack, with what it shows.

    A holder record: `data` is a specutils `Spectrum`, and the other fields
    say where it came from, what it shows and how far to trust it.

    Attributes
    ----------
    data : `specutils.Spectrum`
        The spectrum. ``data.spectral_axis`` holds the wavelengths in air, in
        Angstroms (read them with ``.wavelength``). ``data.flux`` is
        relative brightness, corrected for the camera's response and the
        airmass, with no unit. ``data.uncertainty`` is the 1-sigma error bar
        (`StdDevUncertainty`) of each sample. Neighboring samples share image
        columns, so their errors are correlated. ``data.mask`` is `True`
        where a sample is not to be used.
    target_id : `str`
        The target whose stack the spectrum came from.
    configuration_id : `str`
        The telescope and camera setup that took the frames.
    filter : `str`
        The filter in the light path, or an empty string for none.
    job_id : `str`
        The job that made this spectrum.
    classification : `SpectrumClassification`
        What the classifier concluded.
    features : `astropy.table.QTable`
        The named lines tested in the spectrum, one row per line (columns
        below). ``features.meta["p_value_method"]`` says how the p-values
        were made. A private column ``_flags`` holds today's per-line
        warnings as comma-separated text.
    calibration : `SpectrumCalibration`
        How the wavelengths and the brightness were calibrated.
    extraction : `SpectrumExtraction`
        How the light was read off the image.
    quality : `StellarSpectrumQuality`
        How far to trust the spectrum.
    """

    table_columns: ClassVar[dict[str, tuple[tuple[str, str, str], ...]]] = {
        "features": (
            ("name", "", "The line's name, such as 'Hydrogen Balmer series (H-alpha)'."),
            ("rest_wavelength", "Angstrom", "Where the line sits in a source at rest."),
            ("line_type", "", "absorption (a dip), band (a molecular dip) or emission (a bump)."),
            ("measured_wavelength", "Angstrom", "Where the dip or bump was found. NaN when not measured."),
            (
                "depth",
                "",
                "How far a dip falls below the continuum, as a fraction of it. NaN if not measured.",
            ),
            ("depth_lower", "", "Lower end of the 68% range of the depth, not below 0."),
            ("depth_upper", "", "Upper end of the 68% range of the depth, not above 1."),
            ("equivalent_width", "Angstrom", "Width of continuum with the same area as the line."),
            ("equivalent_width_err", "Angstrom", "The 1-sigma error bar of the equivalent width."),
            ("significance", "", "The depth divided by its error bar, in sigma."),
            ("p_value", "", "Chance that noise alone gives a feature this strong."),
            ("verdict", "", "detected, possible, not_seen or not_measurable."),
            ("blended_with", "", "A nearby line or band that shares the dip, or empty."),
        ),
    }

    data: SpectrumField
    target_id: str
    configuration_id: str
    filter: str = ""
    job_id: str
    classification: SpectrumClassification = Field(default_factory=SpectrumClassification)
    features: QTableField = Field(default_factory=lambda: _empty_features())
    calibration: SpectrumCalibration = Field(default_factory=SpectrumCalibration)
    extraction: SpectrumExtraction = Field(default_factory=SpectrumExtraction)
    quality: StellarSpectrumQuality = Field(default_factory=StellarSpectrumQuality)


@dataclass
class LegacySpectrumContext:
    """What `_from_legacy` needs besides today's `SpectroscopyResult`.

    Attributes
    ----------
    target_id : `str`
        The target the stack belongs to.
    configuration_id : `str`
        The setup that took the frames.
    filter : `str`
        The filter name, or an empty string.
    job_id : `str`
        The job that made the spectrum (today's ``generated_by_job_id`` when
        it is set).
    arrays : `dict` [`str`, `list` [`float`]]
        The spectrum arrays already read from the sidecar FITS file, by their
        stored key (`read_spectrum_file` gives this). Used for an array that
        the result itself holds empty.
    instrument_camera_name : `str` or `None`
        The camera the response was derived for, if the caller knows it.
    instrument_standard_star : `str` or `None`
        The reference star of the response, if the caller knows it.
    instrument_reference_source : `str` or `None`
        Where the reference spectrum came from, if the caller knows it.
    """

    target_id: str
    configuration_id: str
    filter: str = ""
    job_id: str = ""
    arrays: dict[str, list[float]] = field(default_factory=dict)
    instrument_camera_name: str | None = None
    instrument_standard_star: str | None = None
    instrument_reference_source: str | None = None


def _empty_features() -> QTable:
    """Build the features table with no rows.

    Returns
    -------
    table : `astropy.table.QTable`
        A table with every feature column, its unit and no rows.
    """
    return _features_table([], p_value_method=_P_VALUE_METHOD)


def _quantity_column(rows: list[dict[str, Any]], key: str, unit: u.UnitBase) -> u.Quantity:
    """Give one numeric column of the features table.

    Parameters
    ----------
    rows : `list` [`dict`]
        The line rows.
    key : `str`
        The column's name.
    unit : `astropy.units.UnitBase`
        The column's unit.

    Returns
    -------
    column : `astropy.units.Quantity`
        The values with the unit; NaN where a row has no value.
    """
    return u.Quantity([float("nan") if row[key] is None else row[key] for row in rows], unit, dtype=float)


def _features_table(rows: list[dict[str, Any]], p_value_method: str) -> QTable:
    """Write the line rows as the features table.

    Parameters
    ----------
    rows : `list` [`dict`]
        One dict per line with the column names of
        `StellarSpectrum.table_columns` (and ``flags`` as a list of text).
    p_value_method : `str`
        How the p-values were made, stored in the table's metadata.

    Returns
    -------
    table : `astropy.table.QTable`
        The table, with units on its numeric columns.
    """
    angstrom = u.AA
    none = u.dimensionless_unscaled

    table = QTable({
        "name": np.array([row["name"] for row in rows], dtype=str),
        "rest_wavelength": _quantity_column(rows, "rest_wavelength", angstrom),
        "line_type": np.array([row["line_type"] for row in rows], dtype=str),
        "measured_wavelength": _quantity_column(rows, "measured_wavelength", angstrom),
        "depth": _quantity_column(rows, "depth", none),
        "depth_lower": _quantity_column(rows, "depth_lower", none),
        "depth_upper": _quantity_column(rows, "depth_upper", none),
        "equivalent_width": _quantity_column(rows, "equivalent_width", angstrom),
        "equivalent_width_err": _quantity_column(rows, "equivalent_width_err", angstrom),
        "significance": _quantity_column(rows, "significance", none),
        "p_value": _quantity_column(rows, "p_value", none),
        "verdict": np.array([row["verdict"] for row in rows], dtype=str),
        "blended_with": np.array([row["blended_with"] or "" for row in rows], dtype=str),
        "_flags": np.array([",".join(row["flags"]) for row in rows], dtype=str),
    })
    table.meta["p_value_method"] = p_value_method
    return table


def _number_or_none(value: Any) -> float | None:
    """Turn a stored value into a float, or `None` when it is not a number.

    Parameters
    ----------
    value : `Any`
        A number, `None` or anything else.

    Returns
    -------
    number : `float` or `None`
        The value as a float; `None` for `None`, text or a bool.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _absorption_row(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Map one entry of the absorption-feature test to a features row.

    Parameters
    ----------
    entry : `dict`
        An entry of `detect_named_features`.

    Returns
    -------
    row : `dict` or `None`
        The row, or `None` for a feature the spectrum does not reach.
    """
    verdict = _VERDICT_MAP.get(str(entry.get("verdict")))
    if verdict is None:
        return None
    depth = _number_or_none(entry.get("depth"))
    depth_error = _number_or_none(entry.get("depth_uncertainty"))
    # The depth is a fraction of the continuum, so its 68% range (depth plus
    # or minus its 1-sigma error) is kept inside 0 to 1.
    depth_lower = depth_upper = None
    if depth is not None and depth_error is not None:
        depth_lower = min(max(depth - depth_error, 0.0), 1.0)
        depth_upper = min(max(depth + depth_error, 0.0), 1.0)
    return {
        "name": str(entry.get("feature", "")),
        "rest_wavelength": _number_or_none(entry.get("wavelength_angstrom")),
        "line_type": str(entry.get("kind") or "absorption"),
        "measured_wavelength": _number_or_none(entry.get("measured_wavelength_angstrom")),
        "depth": depth,
        "depth_lower": depth_lower,
        "depth_upper": depth_upper,
        "equivalent_width": _number_or_none(entry.get("equivalent_width_angstrom")),
        "equivalent_width_err": _number_or_none(entry.get("equivalent_width_error_angstrom")),
        "significance": _number_or_none(entry.get("significance")),
        "p_value": _number_or_none(entry.get("p_value")),
        "verdict": verdict,
        "blended_with": entry.get("blended_with"),
        "flags": [str(flag) for flag in entry.get("flags") or []],
    }


def _local_continuum(spectrum: Spectrum | None, wavelength: float | None) -> float | None:
    """Estimate the continuum level beside a line.

    The level is the median brightness of the valid samples within
    ``_CONTINUUM_WINDOW_ANGSTROM`` of the line, or of the whole spectrum when
    none is that close. A narrow line barely moves a median, so the median
    stands for the level of the light around it.

    Parameters
    ----------
    spectrum : `specutils.Spectrum` or `None`
        The spectrum, or `None` when it is not at hand.
    wavelength : `float` or `None`
        The line's rest wavelength in Angstroms.

    Returns
    -------
    level : `float` or `None`
        A positive brightness, or `None` when it cannot be found.
    """
    if spectrum is None or wavelength is None:
        return None
    axis = np.asarray(spectrum.spectral_axis.to_value(u.AA), dtype=float)
    flux = np.asarray(spectrum.flux.value, dtype=float)
    valid = np.isfinite(axis) & np.isfinite(flux)
    if spectrum.mask is not None:
        valid &= ~np.asarray(spectrum.mask, dtype=bool)
    near = valid & (np.abs(axis - wavelength) <= _CONTINUUM_WINDOW_ANGSTROM)
    chosen = near if near.any() else valid
    if not chosen.any():
        return None
    level = float(np.median(flux[chosen]))
    return level if level > 0 else None


def _emission_row(entry: dict[str, Any], spectrum: Spectrum | None = None) -> dict[str, Any] | None:
    """Map one entry of the emission-line test to a features row.

    The emission test gives an amplitude (height above the continuum, in the
    spectrum's own units). Divided by the local continuum level it becomes
    ``depth``, the height as a fraction of the continuum, with its 68% range
    from the amplitude's error. The test gives no p-value, equivalent width
    or measured wavelength, so those columns are NaN. A blend of several
    lines uses the mean of their rest wavelengths.

    Parameters
    ----------
    entry : `dict`
        An entry of `detect_emission_lines`.
    spectrum : `specutils.Spectrum`, optional
        The spectrum, for the continuum level. Without it ``depth`` is NaN.

    Returns
    -------
    row : `dict` or `None`
        The row, or `None` for a line the spectrum does not reach.
    """
    raw_verdict = str(entry.get("verdict"))
    verdict = _VERDICT_MAP.get(raw_verdict)
    if verdict is None:
        return None
    rest_wavelengths = [float(value) for value in entry.get("rest_wavelengths_angstrom") or []]
    members = [str(member) for member in entry.get("members") or []]
    blended_with: str | None = None
    if raw_verdict == "nebula_light":
        blended_with = _SKY_BLEND_NAME
    elif entry.get("is_blend"):
        blended_with = ", ".join(members)
    rest_wavelength = float(np.mean(rest_wavelengths)) if rest_wavelengths else None
    continuum = _local_continuum(spectrum, rest_wavelength)
    amplitude = _number_or_none(entry.get("amplitude"))
    amplitude_error = _number_or_none(entry.get("amplitude_uncertainty"))
    depth = depth_lower = depth_upper = None
    if continuum is not None and amplitude is not None:
        depth = amplitude / continuum
        if amplitude_error is not None:
            depth_lower = max(depth - amplitude_error / continuum, 0.0)
            depth_upper = max(depth + amplitude_error / continuum, 0.0)
    return {
        "name": str(entry.get("line", "")),
        "rest_wavelength": rest_wavelength,
        "line_type": "emission",
        "measured_wavelength": None,
        "depth": depth,
        "depth_lower": depth_lower,
        "depth_upper": depth_upper,
        "equivalent_width": None,
        "equivalent_width_err": None,
        "significance": _number_or_none(entry.get("significance")),
        "p_value": None,
        "verdict": verdict,
        "blended_with": blended_with,
        "flags": [],
    }


def _features_from_legacy(spectroscopy: SpectroscopyResult, spectrum: Spectrum | None = None) -> QTable:
    """Build the features table from today's two line lists.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result, with `probable_spectral_features` (absorption test)
        and `emission_lines` (emission test).
    spectrum : `specutils.Spectrum`, optional
        The spectrum the lines were found in. It gives the continuum level
        that turns an emission line's height into a fraction (``depth``).

    Returns
    -------
    table : `astropy.table.QTable`
        The absorption and band rows, then the emission rows, each in the
        order the test gave them (most convincing first). The limits that
        made the verdicts are in ``meta["detection_label_limits"]``.
    """
    rows = [_absorption_row(entry) for entry in spectroscopy.probable_spectral_features]
    rows += [_emission_row(entry, spectrum) for entry in spectroscopy.emission_lines]
    table = _features_table([row for row in rows if row is not None], p_value_method=_P_VALUE_METHOD)
    limits = spectroscopy.detection_label_limits
    if limits is not None:
        table.meta["detection_label_limits"] = limits.model_dump(mode="json", by_alias=True)
    return table


def _array_from(
    spectroscopy: SpectroscopyResult, field_name: str, key: str, context: LegacySpectrumContext
) -> np.ndarray | None:
    """Find one spectrum array on the result or in the sidecar arrays.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result.
    field_name : `str`
        The field on the result that may hold the array.
    key : `str`
        The array's stored key in the sidecar arrays.
    context : `LegacySpectrumContext`
        Holds the arrays already read from the sidecar file.

    Returns
    -------
    values : `numpy.ndarray` or `None`
        The array as floats, or `None` when neither place has a non-empty one.
    """
    values = getattr(spectroscopy, field_name, None) or context.arrays.get(key)
    return None if not values else np.asarray(values, dtype=float)


def _spectrum_from_legacy(spectroscopy: SpectroscopyResult, context: LegacySpectrumContext) -> Spectrum:
    """Build the specutils spectrum from today's arrays.

    The brightness is the response-corrected one when it exists. Without a
    response, the raw extracted brightness is used and the spectrum's
    ``meta["is_response_corrected"]`` is `False`. A sample whose brightness
    or wavelength is not finite is masked.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result.
    context : `LegacySpectrumContext`
        Holds the arrays already read from the sidecar file.

    Returns
    -------
    spectrum : `specutils.Spectrum`
        The spectrum, with air wavelengths in Angstroms.

    Raises
    ------
    ValueError
        If the result and the sidecar arrays hold no wavelengths, or no
        brightness the same length as the wavelengths.
    """
    from specutils import Spectrum as SpectrumClass  # lazy: slow to import

    wavelengths = _array_from(spectroscopy, "wavelengths_angstrom", _WAVELENGTH_KEY, context)
    if wavelengths is None:
        message = "The spectrum has no wavelengths, so no spectrum can be built."
        raise ValueError(message)
    flux = _array_from(spectroscopy, "response_corrected_intensities", _RESPONSE_FLUX_KEY, context)
    errors = _array_from(
        spectroscopy, "response_corrected_intensity_errors", _RESPONSE_FLUX_ERROR_KEY, context
    )
    is_response_corrected = flux is not None
    if flux is None:
        flux = _array_from(spectroscopy, "intensities", _RAW_FLUX_KEY, context)
        errors = _array_from(spectroscopy, "intensity_errors", _RAW_FLUX_ERROR_KEY, context)
    if flux is None or flux.size != wavelengths.size:
        message = "The spectrum has no brightness that matches its wavelengths."
        raise ValueError(message)
    uncertainty = None
    if errors is not None and errors.size == flux.size:
        uncertainty = StdDevUncertainty(errors, unit=u.dimensionless_unscaled)
    mask = ~(np.isfinite(wavelengths) & np.isfinite(flux))
    return SpectrumClass(
        spectral_axis=wavelengths * u.AA,
        flux=flux * u.dimensionless_unscaled,
        uncertainty=uncertainty,
        mask=mask,
        meta={"is_response_corrected": is_response_corrected, "wavelength_medium": "air"},
    )


def _classification_from_legacy(spectroscopy: SpectroscopyResult) -> SpectrumClassification:
    """Map today's type fields to the classification record.

    Today's candidates, RMS gaps and line-index cross-check are dropped, and
    `class_probability`, the type range, the redshift and our own reddening
    do not exist yet, so they stay `None`. Today's reddening record holds the
    catalog's value, which is not ours.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result.

    Returns
    -------
    classification : `SpectrumClassification`
        The classification.
    """
    spectral_type = spectroscopy.self_determined_spectral_type.strip()
    has_type = bool(spectral_type) and spectral_type.lower() != "unknown"
    note = spectroscopy.self_determined_spectral_type_note.strip()
    return SpectrumClassification(
        spectral_type=spectral_type if has_type else None,
        is_emission_source=spectroscopy.is_emission_line_source,
        reason=note or None,
    )


def _calibration_from_legacy(
    spectroscopy: SpectroscopyResult, context: LegacySpectrumContext
) -> SpectrumCalibration:
    """Regroup today's calibration records.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result.
    context : `LegacySpectrumContext`
        May name the response's camera, standard star and reference source.

    Returns
    -------
    calibration : `SpectrumCalibration`
        The calibration group.
    """
    extinction = spectroscopy.extinction_correction
    response = InstrumentResponseRecord(
        is_applied=bool(
            _array_from(spectroscopy, "response_corrected_intensities", _RESPONSE_FLUX_KEY, context)
            is not None
        ),
        camera_name=context.instrument_camera_name,
        standard_star=context.instrument_standard_star,
        reference_source=context.instrument_reference_source,
        reference_airmass=None if extinction is None else extinction.reference_airmass,
    )
    return SpectrumCalibration(
        wavelength_zero_point=spectroscopy.wavelength_zero_point,
        extinction_correction=extinction,
        differential_refraction=spectroscopy.differential_refraction,
        instrument_response=response,
    )


def _extraction_from_legacy(spectroscopy: SpectroscopyResult) -> SpectrumExtraction:
    """Regroup today's extraction fields, with the unit-suffix renames.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result.

    Returns
    -------
    extraction : `SpectrumExtraction`
        The extraction group.
    """
    return SpectrumExtraction(
        star_position_px=spectroscopy.star_position_px,
        rectangle=spectroscopy.rectangle,
        detected_angle_deg=spectroscopy.detected_angle,
        dispersion_angle_deg=spectroscopy.dispersion_angle,
        extraction_radius_px=spectroscopy.extraction_radius,
        extraction_diagnostics=spectroscopy.extraction_diagnostics,
        measured_line_spread=spectroscopy.measured_line_spread,
        resolution_element_angstrom=spectroscopy.resolution_element_angstrom,
        neighbor_wing_status=spectroscopy.neighbor_wing_status,
        neighbor_share_estimate=spectroscopy.neighbor_share_estimate,
        neighbor_overlap_count=spectroscopy.neighbor_overlap_count,
        possible_neighbor_contamination=spectroscopy.possible_neighbor_contamination,
        valid_fraction=spectroscopy.valid_fraction,
        requested_wavelength_range_angstrom=spectroscopy.requested_wavelength_range_angstrom,
        counts_per_second_factor=spectroscopy.counts_per_second_factor,
    )


def _quality_from_legacy(spectroscopy: SpectroscopyResult, job_id: str) -> StellarSpectrumQuality:
    """Regroup today's quality records.

    Only the headline metric (signal-to-noise) can be rebuilt from today's
    data, from the input assessment, and only when a job id is known. The
    other registered metrics stay `None` until the pipeline writes them.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's result.
    job_id : `str`
        The job to name on the metric entry; empty when unknown.

    Returns
    -------
    quality : `StellarSpectrumQuality`
        The quality group.
    """
    assessment = spectroscopy.input_quality
    signal_to_noise = None if assessment is None else assessment.signal_to_noise
    entry = None
    if signal_to_noise is not None and math.isfinite(signal_to_noise) and job_id:
        model = spectroscopy.intensity_noise_model
        is_assumed = model is not None and (model.gain_is_assumed or model.read_noise_is_assumed)
        entry = QualityEntry(
            value=signal_to_noise,
            status=MeasurementStatus.ASSUMED if is_assumed else MeasurementStatus.MEASURED,
            reason="The gain or the read noise was assumed." if is_assumed else "",
            job_id=job_id,
        )
    return StellarSpectrumQuality(
        signal_to_noise=entry,
        catalog_comparison=spectroscopy.catalog_comparison,
        gaia_xp_comparison=spectroscopy.gaia_xp_comparison,
    )


def _from_legacy(spectroscopy: SpectroscopyResult, stack_context: LegacySpectrumContext) -> StellarSpectrum:
    """Build the new spectrum record from today's `SpectroscopyResult`.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        Today's spectroscopy result of one star.
    stack_context : `LegacySpectrumContext`
        The target, setup, filter and job, plus the arrays already read from
        the sidecar FITS file.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The new record. It raises `ValueError` when the spectrum arrays
        are missing (see `_spectrum_from_legacy`).
    """
    job_id = stack_context.job_id or spectroscopy.generated_by_job_id or ""
    spectrum = _spectrum_from_legacy(spectroscopy, stack_context)
    return StellarSpectrum(
        data=spectrum,
        target_id=stack_context.target_id,
        configuration_id=stack_context.configuration_id,
        filter=stack_context.filter,
        job_id=job_id,
        classification=_classification_from_legacy(spectroscopy),
        features=_features_from_legacy(spectroscopy, spectrum),
        calibration=_calibration_from_legacy(spectroscopy, stack_context),
        extraction=_extraction_from_legacy(spectroscopy),
        quality=_quality_from_legacy(spectroscopy, job_id),
    )
