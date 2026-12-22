"""Purpose: The records a spectrum keeps about its extraction and corrections.

Description: `SpectralExtractionDiagnostics`, `ExtinctionCorrectionRecord` and
`DifferentialRefractionRecord` were part of `stellar_source`. They moved here
so that `stellar_source` can hold the new spectrum record (`stellar_spectrum`)
without a circular import, since that record uses these three. They are still
importable from `stellar_source`.
"""

from pydantic import BaseModel, ConfigDict, Field


class SpectralExtractionDiagnostics(BaseModel):
    """What the extractor did while it read one star's spectrum.

    A short summary of the extractor's `ExtractionDiagnostics`. It shows
    whether the sky background was read cleanly and how wide the reading
    box was, so a reader can judge the spectrum without re-running the
    extraction.
    """

    model_config = ConfigDict(populate_by_name=True)

    # How many sky readings used each mode, keyed by mode name (for example
    # "both_bands" or "upper_band_contaminated"). Each step along the
    # spectrum makes one reading.
    sky_mode_counts: dict[str, int] = Field(default_factory=dict, alias="skyModeCounts")
    # The mode used by the most readings. `None` when no sky was read.
    dominant_sky_mode: str | None = Field(default=None, alias="dominantSkyMode")
    # The share of sky readings (0 to 1) that had to drop one sky band
    # because a neighbouring star's light fell in it. 0.0 when no sky was read.
    # A share well above a few percent means a neighbour's light lies beside
    # the trail, so the spectrum deserves a closer look.
    contaminated_sky_fraction: float = Field(default=0.0, alias="contaminatedSkyFraction")
    # The median half-width of the reading box, in pixels. A box reaches this
    # far each side of its centre. `None` for an extraction that does not
    # trace the spectrum, which uses one fixed radius.
    aperture_half_width_median_px: float | None = Field(default=None, alias="apertureHalfWidthMedianPx")
    # How much the half-width varied along the spectrum, as a standard
    # deviation in pixels. `None` for an untraced extraction.
    aperture_half_width_spread_px: float | None = Field(default=None, alias="apertureHalfWidthSpreadPx")


class ExtinctionCorrectionRecord(BaseModel):
    """Whether the airmass correction was applied to a spectrum, and with what.

    Mirrors `ExtinctionCorrection` in the spectroscopy pipeline. Airmass is
    how much air the light crossed (1.0 straight overhead, larger nearer the
    horizon). The instrument response removes the air's dimming at the
    standard star's airmass, and this correction rescales the spectrum for
    the airmass of the target's frame.
    """

    model_config = ConfigDict(populate_by_name=True)

    # True when the correction scaled the spectrum.
    is_applied: bool = Field(alias="isApplied")
    # The airmass of the target's frame. `None` when unknown.
    target_airmass: float | None = Field(default=None, alias="targetAirmass")
    # The airmass of the standard star the instrument response was fitted
    # to. `None` when unknown.
    reference_airmass: float | None = Field(default=None, alias="referenceAirmass")
    # The extinction curve used (or that would have been used).
    curve_name: str = Field(alias="curveName")
    # Why the correction was skipped. `None` when it was applied.
    reason: str | None = Field(default=None, alias="reason")


class DifferentialRefractionRecord(BaseModel):
    """What the refraction correction did to a spectrum's wavelengths.

    Mirrors `DifferentialRefraction` in the spectroscopy pipeline. Air bends
    blue light toward the zenith (the point straight overhead) more than red
    light. The zero-order image is a white-light image, so each wavelength of
    the spectrum lands slightly off the place the wavelength scale gives it.
    The part of that shift along the dispersion changes the wavelength. The
    part across it only widens the trail. Every number is `None` when it
    could not be computed.
    """

    model_config = ConfigDict(populate_by_name=True)

    # True when the displacement was computed. False without an observatory
    # site, a WCS or a time, and for a target below 20 degrees altitude.
    is_computed: bool = Field(alias="isComputed")
    # True when the wavelengths were shifted (`dar_correction_applied`).
    is_applied: bool = Field(alias="isApplied")
    # Why the displacement was not computed or the shift was not made.
    reason: str | None = Field(default=None, alias="reason")
    # The time of mid-exposure, UTC, as an ISO string.
    mid_exposure_utc: str | None = Field(default=None, alias="midExposureUtc")
    # The target's altitude above the horizon, in degrees.
    altitude_deg: float | None = Field(default=None, alias="altitudeDeg")
    # The position angle of the zenith as seen from the target, in degrees
    # from north through east.
    parallactic_angle_deg: float | None = Field(default=None, alias="parallacticAngleDeg")
    # The position angle of the direction of increasing wavelength along
    # the trail, in degrees from north through east.
    dispersion_position_angle_deg: float | None = Field(default=None, alias="dispersionPositionAngleDeg")
    # The dispersion position angle minus the parallactic angle, wrapped to
    # -180 to 180 degrees. 0 means the red end of the spectrum points at the
    # zenith.
    parallactic_to_dispersion_angle_deg: float | None = Field(
        default=None,
        alias="parallacticToDispersionAngleDeg",
    )
    # The sky angle of one pixel along the dispersion, in arcseconds.
    pixel_scale_arcsec: float | None = Field(default=None, alias="pixelScaleArcsec")
    # The wavelength of the zero-order image, in Angstroms: the mean
    # wavelength weighted by the camera's sensitivity and the star's spectrum.
    effective_wavelength_angstrom: float | None = Field(default=None, alias="effectiveWavelengthAngstrom")
    # The air's conditions and where they came from ("config", or the
    # standard atmosphere scaled to the site's elevation).
    pressure_hpa: float | None = Field(default=None, alias="pressureHpa")
    temperature_c: float | None = Field(default=None, alias="temperatureC")
    relative_humidity_pct: float | None = Field(default=None, alias="relativeHumidityPct")
    atmosphere_source: str | None = Field(default=None, alias="atmosphereSource")
    # The displacement of the light along the dispersion, relative to the
    # zero order, in arcseconds. Positive is toward longer wavelengths.
    along_dispersion_arcsec_at_4200: float | None = Field(default=None, alias="alongDispersionArcsecAt4200")
    along_dispersion_arcsec_at_8000: float | None = Field(default=None, alias="alongDispersionArcsecAt8000")
    # The same displacement as a wavelength error before the correction (the
    # labelled wavelength minus the true one), in Angstroms.
    along_dispersion_angstrom_at_4200: float | None = Field(
        default=None, alias="alongDispersionAngstromAt4200"
    )
    along_dispersion_angstrom_at_8000: float | None = Field(
        default=None, alias="alongDispersionAngstromAt8000"
    )
    # The displacement across the dispersion, in arcseconds. It widens the
    # trail and changes no wavelength. Positive is toward the dispersion
    # position angle plus 90 degrees.
    across_dispersion_arcsec_at_4200: float | None = Field(default=None, alias="acrossDispersionArcsecAt4200")
    across_dispersion_arcsec_at_8000: float | None = Field(default=None, alias="acrossDispersionArcsecAt8000")
    # The absolute difference between the wavelength errors at 4200 and
    # 8000 Angstroms.
    along_dispersion_span_angstrom: float | None = Field(default=None, alias="alongDispersionSpanAngstrom")
    # The absolute difference between the across-dispersion displacements at
    # 4200 and 8000 Angstroms, in pixels: how much the trail widens.
    across_dispersion_span_px: float | None = Field(default=None, alias="acrossDispersionSpanPx")
