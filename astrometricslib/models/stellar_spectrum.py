"""Purpose: The approved record of one star's spectrum (issue #239, step 3f).

Description: `StellarSpectrum` is a holder record. It holds a specutils
`Spectrum` in `data` (it does not subclass it) next to everything else a
reader needs to judge that spectrum: which star and stack it came from, what
the classifier made of it, the lines it found, how the wavelengths and the
brightness were calibrated, how the light was read off the image, and how far
to trust it.

`build_stellar_spectrum` is the one builder the spectroscopy pipeline calls:
it makes the record from the arrays and the finished sub-records.

The module holds no calculation beyond reshaping: it writes the line list as
a table.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import astropy.units as u
import numpy as np
from astropy.nddata import StdDevUncertainty
from astropy.table import QTable
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.astropy_fields import AstropyRecord, QTableField, SpectrumField
from astrometricslib.models.measured_line_spread import MeasuredLineSpread
from astrometricslib.models.quality.product_quality import ProductQuality, QualityLine
from astrometricslib.models.quality.spectroscopy_quality import CatalogComparison
from astrometricslib.models.spectrum_records import (
    DifferentialRefractionRecord,
    ExtinctionCorrectionRecord,
    SpectralExtractionDiagnostics,
)
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord

if TYPE_CHECKING:
    from specutils import Spectrum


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
    "not_seen": "not_seen",
    "nebula_light": "not_seen",
    "not_covered": None,
}

# How far from an emission line the continuum level is read, in Angstroms.
# The emission test fits each line's own local continuum over a region of
# about this size, so the same scale stands for "the light around the line".
# A design estimate, not tuned on real spectra.
LINE_CONTINUUM_WINDOW_ANGSTROM = TunedParameter(
    name="models.line_continuum_window_angstrom",
    default=300.0,
    unit="Angstrom",
    description="Half-width of the window around a line whose median gives the local continuum level.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The name of the sky that blocks a nebula-light line, written in
# `blended_with` for such a row.
_SKY_BLEND_NAME = "sky bands (nebula light)"

# The flag in a row's private ``_flags`` column that marks nebula light.
_FLAG_NEBULA_LIGHT = "nebula_light"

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
        The earliest and latest type of the range that holds the star's type
        with 68% probability, as class letter and subtype (such as
        ``("A0", "A5")``), earlier type first. On spectra of stars with a
        known type, the range held that type about two times in three.
        `None` when no type was found.
    class_probability : `float` or `None`
        How likely it is, from 0 to 1, that the spectral class (the letter)
        is right. Checked on stars with a known type: a star given 0.8 had
        the right letter about three times in four. `None` when no type was
        found, for an emission-line star (a type ending in "e"), whose
        light does not follow its type, and for a type M whose titanium oxide
        band is clearly missing.
    reddening_ebv : `float` or `None`
        How much interstellar dust reddened the star, as E(B-V) in
        magnitudes, found from this spectrum. Set only after the
        across-all-stars check passes. That check failed on 2026-12-16 (the
        fitted values did not follow Gaia's), so it is `None` for every star.
    reddening_ebv_lower, reddening_ebv_upper : `float` or `None`
        The 68% range of `reddening_ebv`. Reddening cannot be below zero, so
        the range is not symmetric. `None` while `reddening_ebv` is.
    redshift : `float` or `None`
        How far the spectral lines are shifted, defined by wavelength:
        ``z = (observed - rest) / rest`` (OpenStax *Astronomy 2e* 5.6 and
        26.5). Positive means shifted to longer (redder) wavelengths.
        Measured for emission-line objects only (`is_emission_source`), from
        the wavelength scale set by the zero-order position alone, since the
        zero-point fit would slide the lines back to rest. It is stored
        whenever the measurement gives a number, even one too small to tell
        from zero; `reason` then says it is an upper bound. For a point
        source on this instrument the smallest redshift detectable at 2
        sigma is roughly 0.006, set by the error of the zero-order position.
        `None` when no number was given; `reason` says why.
    redshift_err : `float` or `None`
        The 1-sigma error bar of `redshift`, including the zero-order
        position error.
    is_emission_source : `bool`
        True when at least two emission lines were found, so the spectrum
        looks like glowing gas and not like a star. A bright star whose
        found lines are all hydrogen (a Be star) is not counted.
    reason : `str` or `None`
        Why no type was found. For a typed star, notes on the type: always
        that interstellar dust was not removed, and for an emission-line
        star that its type from the continuum is unreliable, and for a type M
        without the titanium oxide band that the type is doubtful.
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


class ReferenceSpectrum(BaseModel):
    """A reference spectrum drawn on this star's spectrum, for comparison.

    The reference was blurred to this spectrum's resolution and scaled to its
    brightness the way the classifier compares them, so it lies on the same
    scale as ``StellarSpectrum.data.flux``. It is kept only at the observed
    wavelengths inside the range the classifier compares.

    Attributes
    ----------
    role : `str`
        ``"best_match"`` for the reference the classifier picked, or
        ``"catalog"`` for the reference nearest the star's catalog type.
    reference_type : `str`
        The reference's label, such as ``"F6V"``.
    wavelengths_angstrom : `list` [`float`]
        The air wavelengths, in Angstroms.
    flux : `list` [`float`]
        The scaled reference brightness at each wavelength, in the same
        units as ``StellarSpectrum.data.flux``.
    """

    model_config = ConfigDict(frozen=True)

    role: Literal["best_match", "catalog"]
    reference_type: str
    wavelengths_angstrom: list[float]
    flux: list[float]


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
    version : `int` or `None`
        The library version of the fixed equipment shape (issue #269), or
        `None` for the stored JSON response and for records made before it.
    detection_limits_version : `int` or `None`
        The library version of the detection limits (the "detected" and
        "possible" significances) that judged the spectrum's absorption lines,
        or `None` when the fixed defaults were used and for records made
        before the limits were kept.
    """

    model_config = ConfigDict(frozen=True)

    is_applied: bool = False
    camera_name: str | None = None
    standard_star: str | None = None
    reference_source: str | None = None
    reference_airmass: float | None = None
    version: int | None = None
    detection_limits_version: int | None = None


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
    neighbor_share_estimate : `float` or `None`
        A rough share of the box light that came from neighbor stars.
    neighbor_overlap_count : `int`
        How many neighbors have a trail alongside this one.
    nearest_zero_order_separation_px : `float` or `None`
        The straight-line distance, in pixels, from this star's zero order to
        the nearest other placed star's zero order, counting stars that got
        no spectrum too. `None` when there is no other placed star.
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
    masked_samples : `list` [`dict`] or `None`
        Samples marked as not to be used (``MASK`` is 1 and the brightness is
        NaN) because the data there is bad, one entry for each reason, with
        ``"reason"`` and ``"sample_count"``. ``"another_star_dot"`` also has
        ``"dot_radius_px"`` (how far the largest dot reaches, measured on the
        image) and ``"dots"`` (the position and reach of each dot and how
        many samples it touched); ``"error_jump"`` (error bar far above its
        neighbors') has ``"error_jump_factor"`` and ``"wavelengths_angstrom"``;
        ``"neighbor_contamination_window"`` has ``"windows_angstrom"``. `None`
        when no sample was marked. In those samples every brightness and error
        column of the spectrum's file is blank (NaN).
    sample_correlation : `list` [`float`] or `None`
        How much noise samples 1, 2, ... apart share, as a correlation from 0
        to 1, measured on the image's empty sky. An average over several
        samples needs it. `None` when it was not measured.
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
    neighbor_share_estimate: float | None = None
    neighbor_overlap_count: int = 0
    nearest_zero_order_separation_px: float | None = None
    possible_neighbor_contamination: list[dict[str, float | None]] | None = None
    valid_fraction: float | None = None
    requested_wavelength_range_angstrom: list[float] | None = None
    counts_per_second_factor: float | None = None
    masked_samples: list[dict[str, Any]] | None = None
    sample_correlation: list[float] | None = None


class SpectrumQuality(ProductQuality):
    """How far to trust one spectrum, as plain numbers.

    A value that is not known is `None`. The comparison with the catalog sits
    beside the numbers. It holds judgements of trust only, never measurements
    of the star.
    """

    model_config = ConfigDict(frozen=True, use_attribute_docstrings=True)

    _HEADLINE: ClassVar[str] = "signal_to_noise"
    _LINES: ClassVar[tuple[QualityLine, ...]] = (
        QualityLine("signal_to_noise", "Signal to noise", "result", digits=0),
        QualityLine("saturated_fraction", "Saturated star image", "input", digits=1, unit="%", scale=100.0),
        QualityLine(
            "sky_contaminated_fraction", "Contaminated sky", "input", digits=1, unit="%", scale=100.0
        ),
        QualityLine("classification_rms", "Difference from match", "result", digits=1, unit="%", scale=100.0),
    )

    saturated_fraction: float | None = None
    """Input. The share of the star's direct image (its zero order) that was
    too bright to measure, from 0 to 1. If it is high, use a shorter
    exposure."""

    sky_contaminated_fraction: float | None = None
    """Input. How often another star's light fell in the sky strip beside the
    spectrum, from 0 to 1. If it is high, rotate the camera."""

    signal_to_noise: float | None = None
    """Headline, result. How clearly the spectrum stands above its noise, for
    each resolution element. Higher is better. Add exposure to raise it."""

    classification_rms: float | None = None
    """Result. How far the best matching reference spectrum is from this one,
    as a fraction (0.08 is 8%). Lower is a better match."""

    catalog_comparison: CatalogComparison | None = None
    """Our spectral type and color next to the catalog's."""

    # The largest `classification_rms` that counts as a good match for this
    # spectrum (`poor_fit_limit`): a noisier spectrum has a higher one. The
    # library stores it, because the tuning tools compare the two again.
    # `None` when the spectrum has no error bars.
    _classification_rms_limit: float | None = PrivateAttr(default=None)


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
    quality : `SpectrumQuality`
        How far to trust the spectrum.
    reference_spectra : `list` [`ReferenceSpectrum`]
        Up to two reference spectra to draw over the spectrum: the one the
        classifier picked (``role == "best_match"``) and the one nearest the
        star's catalog type (``"catalog"``). Empty when the star was not
        classified, and for glowing gas. Stored with the record's other
        fields (not in the spectrum's FITS file).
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
            (
                "significance",
                "",
                "The depth divided by its error bar, in sigma. For the titanium oxide band, how far the "
                "depth stands above a hot star's.",
            ),
            ("p_value", "", "Chance that noise alone gives a feature this strong. NaN when not given."),
            ("verdict", "", "detected, possible, not_seen or not_measurable."),
            ("blended_with", "", "A nearby line or band that shares the dip, or empty."),
            (
                "expected_by_best_fit",
                "",
                "yes if the best-fit reference spectrum shows the feature, no if not, empty if unknown.",
            ),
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
    quality: SpectrumQuality = Field(default_factory=SpectrumQuality)
    reference_spectra: list[ReferenceSpectrum] = Field(default_factory=list)


EXTRA_ARRAYS_KEY = "extra_arrays"
"""The key of ``data.meta`` that holds the arrays along the trail (its
centerline and width, the second-order ratio, the neighbor-wing fraction).
The value maps a name to an array as long as the spectrum. The library keeps
them in the spectrum's FITS file, not in the star's record."""


def build_spectrum_data(
    wavelength: np.ndarray,
    flux: np.ndarray,
    flux_err: np.ndarray | None,
    meta: dict[str, Any],
    *,
    mask: np.ndarray | None = None,
) -> Spectrum:
    """Make the specutils spectrum from plain arrays.

    Parameters
    ----------
    wavelength : `numpy.ndarray`
        The air wavelengths in Angstroms.
    flux : `numpy.ndarray`
        The relative brightness (no unit).
    flux_err : `numpy.ndarray` or `None`
        The 1-sigma error bar of each sample, `None` when it is unknown.
    meta : `dict`
        The spectrum's metadata.
    mask : `numpy.ndarray`, optional
        Samples that are not to be used (`True`). A sample whose wavelength
        or brightness is not finite is masked as well.

    Returns
    -------
    spectrum : `specutils.Spectrum`
        The spectrum.

    Raises
    ------
    ValueError
        If the arrays do not all have the same length.
    """
    from specutils import Spectrum as SpectrumClass  # lazy: slow to import

    wavelength = np.asarray(wavelength, dtype=float)
    flux = np.asarray(flux, dtype=float)
    if flux.shape != wavelength.shape:
        message = "The spectrum has no brightness that matches its wavelengths."
        raise ValueError(message)
    uncertainty = None
    if flux_err is not None:
        errors = np.asarray(flux_err, dtype=float)
        if errors.shape != flux.shape:
            message = "The spectrum's error bars do not match its brightness."
            raise ValueError(message)
        uncertainty = StdDevUncertainty(errors, unit=u.dimensionless_unscaled)
    return SpectrumClass(
        spectral_axis=wavelength * u.AA,
        flux=flux * u.dimensionless_unscaled,
        uncertainty=uncertainty,
        mask=~(np.isfinite(wavelength) & np.isfinite(flux))
        | (False if mask is None else np.asarray(mask, dtype=bool)),
        meta=meta,
    )


def build_stellar_spectrum(
    wavelength: np.ndarray,
    flux: np.ndarray,
    flux_err: np.ndarray | None,
    *,
    target_id: str,
    configuration_id: str,
    filter: str,
    job_id: str,
    classification: SpectrumClassification | None = None,
    features: QTable | None = None,
    calibration: SpectrumCalibration | None = None,
    extraction: SpectrumExtraction | None = None,
    quality: SpectrumQuality | None = None,
    reference_spectra: list[ReferenceSpectrum] | None = None,
    is_response_corrected: bool = True,
    extra_arrays: Mapping[str, np.ndarray] | None = None,
) -> StellarSpectrum:
    """Build a star's spectrum record from arrays and the finished records.

    Parameters
    ----------
    wavelength : `numpy.ndarray`
        The air wavelengths in Angstroms.
    flux : `numpy.ndarray`
        The relative brightness, corrected for the camera's response and the
        airmass (no unit).
    flux_err : `numpy.ndarray` or `None`
        The 1-sigma error bar of each sample, `None` when unknown.
    target_id : `str`
        The target whose stack the spectrum came from.
    configuration_id : `str`
        The setup that took the frames.
    filter : `str`
        The filter in the light path, or an empty string.
    job_id : `str`
        The job that made the spectrum.
    classification, calibration, extraction, quality : optional
        The finished sub-records; an empty record when omitted.
    features : `astropy.table.QTable`, optional
        The line table (see `StellarSpectrum.table_columns`); an empty table
        when omitted.
    reference_spectra : `list` [`ReferenceSpectrum`], optional
        The reference curves to draw over the spectrum; none when omitted.
    is_response_corrected : `bool`, optional
        Whether the brightness was divided by the instrument response. Kept
        in ``data.meta``.
    extra_arrays : `~collections.abc.Mapping`, optional
        Arrays as long as the spectrum that the library keeps in the
        spectrum's FITS file, such as the trail centerline. Kept in
        ``data.meta[EXTRA_ARRAYS_KEY]``.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The record.

    Raises
    ------
    ValueError
        If an array does not have the length of the wavelengths.
    """
    meta: dict[str, Any] = {"is_response_corrected": is_response_corrected, "wavelength_medium": "air"}
    count = len(wavelength)
    if extra_arrays:
        for name, values in extra_arrays.items():
            if len(values) != count:
                message = f"The extra array {name!r} has {len(values)} entries for {count} wavelengths."
                raise ValueError(message)
        meta[EXTRA_ARRAYS_KEY] = {
            name: np.asarray(values, dtype=float) for name, values in extra_arrays.items()
        }
    fields: dict[str, Any] = {
        "data": build_spectrum_data(wavelength, flux, flux_err, meta),
        "target_id": target_id,
        "configuration_id": configuration_id,
        "filter": filter,
        "job_id": job_id,
    }
    for name, value in (
        ("classification", classification),
        ("features", features),
        ("calibration", calibration),
        ("extraction", extraction),
        ("quality", quality),
        ("reference_spectra", reference_spectra),
    ):
        if value is not None:
            fields[name] = value
    return StellarSpectrum(**fields)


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


# How the table stores "does the best-fit reference show the feature": text,
# so a value that is unknown (no type, or no reference coverage) stays empty.
_EXPECTED_TEXT: dict[bool | None, str] = {True: "yes", False: "no", None: ""}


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
        "expected_by_best_fit": np.array(
            [_EXPECTED_TEXT[row.get("expected_by_best_fit")] for row in rows], dtype=str
        ),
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
    is_nebula_light = entry.get("verdict") == "nebula_light"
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
        # The sky bands show the line too, so it is nebula light (see
        # `_emission_row`); the flag lets a reader tell without the text.
        "blended_with": _SKY_BLEND_NAME if is_nebula_light else entry.get("blended_with"),
        "expected_by_best_fit": entry.get("expected_by_best_fit"),
        "flags": [
            *([_FLAG_NEBULA_LIGHT] if is_nebula_light else []),
            *(str(flag) for flag in entry.get("flags") or []),
        ],
    }


def _local_continuum(spectrum: Spectrum | None, wavelength: float | None) -> float | None:
    """Estimate the continuum level beside a line.

    The level is the median brightness of the valid samples within
    ``LINE_CONTINUUM_WINDOW_ANGSTROM`` of the line, or of the whole spectrum
    when none is that close. A narrow line barely moves a median, so the median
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
    near = valid & (np.abs(axis - wavelength) <= float(resolve(LINE_CONTINUUM_WINDOW_ANGSTROM).value))
    chosen = near if near.any() else valid
    if not chosen.any():
        return None
    level = float(np.median(flux[chosen]))
    return level if level > 0 else None


def _emission_row(entry: dict[str, Any], spectrum: Spectrum | None = None) -> dict[str, Any] | None:
    """Map one entry of the emission-line test to a features row.

    The emission test gives an amplitude (height above the continuum) and
    the continuum level its fit found under the line, both on the brightness
    scale the test was run on. The amplitude divided by that continuum is
    ``depth``, the height as a fraction of the continuum, with its 68% range
    from the amplitude's error. The two must come from the same scale: the
    test runs on the extracted brightness, while ``spectrum`` is usually
    corrected for the instrument response, so dividing by the continuum of
    ``spectrum`` gave depths of hundreds or more. The test gives no p-value,
    equivalent width or measured wavelength, so those columns are NaN. A
    blend of several lines uses the mean of their rest wavelengths.

    Parameters
    ----------
    entry : `dict`
        An entry of `detect_emission_lines`.
    spectrum : `specutils.Spectrum`, optional
        Used only for an entry without a ``"continuum"`` (made before the test
        reported one): its continuum level near the line stands in, which is
        right only when ``spectrum`` is on the test's own scale. Without
        either, ``depth`` is NaN.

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
    else:
        # Lines fitted together, then any absorption feature the spectrum's
        # resolution cannot separate it from (`mark_lines_within_resolution`).
        names = [
            *(members if entry.get("is_blend") else []),
            *([str(entry["blended_with"])] if entry.get("blended_with") else []),
        ]
        blended_with = ", ".join(names) or None
    rest_wavelength = float(np.mean(rest_wavelengths)) if rest_wavelengths else None
    fitted_continuum = _number_or_none(entry.get("continuum"))
    if "continuum" in entry:
        continuum = fitted_continuum if fitted_continuum is not None and fitted_continuum > 0 else None
    else:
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
        "expected_by_best_fit": entry.get("expected_by_best_fit"),
        # The sky bands show the line too, so it is nebula light. The flag
        # lets a reader tell without matching the text of ``blended_with``.
        "flags": (
            [_FLAG_NEBULA_LIGHT]
            if raw_verdict == "nebula_light"
            else [str(flag) for flag in entry.get("flags") or []]
        ),
    }
