"""Purpose: Build a star's spectrum record from an extraction result in tests.

Description: The pipeline turns an extraction result into a `StellarSpectrum`
(the star's approved record) and a `SpectrumRunRecord` (what the run-level
checks read). `apply_result` runs that step for one synthetic star, and
`AppliedSpectrum` offers the finished record and the run record under the
names the tests ask for, so a test reads the new records and not a stored
dictionary of results.
"""

from types import SimpleNamespace
from typing import Any

import numpy as np

from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY, StellarSpectrum
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline, SpectrumSource
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import SpectrumRunRecord
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement

SOURCE = SpectrumSource(
    target_id="Test target", configuration_id="Test setup", filter="Star Analyzer", job_id="job"
)
"""The stack and job the helper names on a spectrum."""


class AppliedSpectrum:
    """A finished spectrum record and the run record made with it.

    Attributes
    ----------
    placement : `SpectralPlacement`
        The star's dot.
    spectrum : `StellarSpectrum`
        The star's spectrum record.
    record : `SpectrumRunRecord`
        What the run-level checks read about the spectrum.
    result : `dict`
        The extraction result, with the spectrum added.
    """

    def __init__(
        self,
        placement: SpectralPlacement,
        spectrum: StellarSpectrum,
        record: SpectrumRunRecord,
        result: dict[str, Any],
    ) -> None:
        """Hold the records of one finished spectrum.

        Parameters
        ----------
        placement : `SpectralPlacement`
            The star's dot.
        spectrum : `StellarSpectrum`
            The star's spectrum record.
        record : `SpectrumRunRecord`
            What the run-level checks read about the spectrum.
        result : `dict`
            The extraction result.
        """
        self.placement = placement
        self.spectrum = spectrum
        self.record = record
        self.result = result

    @property
    def wavelengths_angstrom(self) -> list[float]:
        """Give the wavelengths of the spectrum.

        Returns
        -------
        wavelengths : `list` [`float`]
            The air wavelengths in Angstroms.
        """
        return [float(value) for value in self.spectrum.data.spectral_axis.value]

    @property
    def flux(self) -> np.ndarray:
        """Give the stored brightness.

        Returns
        -------
        flux : `numpy.ndarray`
            The response-corrected flux (or the raw brightness when the
            camera has no response).
        """
        return np.asarray(self.spectrum.data.flux.value, dtype=float)

    @property
    def flux_errors(self) -> np.ndarray | None:
        """Give the 1-sigma error bar of the stored brightness.

        Returns
        -------
        errors : `numpy.ndarray` or `None`
            The error bars, or `None` when none were propagated.
        """
        uncertainty = self.spectrum.data.uncertainty
        return None if uncertainty is None else np.asarray(uncertainty.array, dtype=float)

    @property
    def trail_arrays(self) -> dict[str, np.ndarray]:
        """Give the arrays along the trail that the spectrum keeps.

        Returns
        -------
        arrays : `dict` [`str`, `numpy.ndarray`]
            The arrays by FITS column name.
        """
        return dict(self.spectrum.data.meta.get(EXTRA_ARRAYS_KEY, {}))

    @property
    def stage_quality(self) -> list[Any]:
        """Give the four quality checkpoints of the spectrum.

        Returns
        -------
        checkpoints : `list` [`StageQualityCheckpoint`]
            The checkpoints, in stage order.
        """
        return self.record.stage_quality

    @property
    def self_determined_spectral_type(self) -> str:
        """Give the type found from the spectrum.

        Returns
        -------
        spectral_type : `str`
            The type, or ``"Unknown"`` when none was found.
        """
        return self.record.self_determined_spectral_type

    @property
    def self_determined_spectral_type_note(self) -> str:
        """Give why no type was found, or an empty string.

        Returns
        -------
        note : `str`
            The classification's reason.
        """
        return self.spectrum.classification.reason or ""

    @property
    def reddening(self) -> Any:
        """Give the catalog reddening recorded beside the type.

        Returns
        -------
        reddening : `ReddeningRecord` or `None`
            The record, or `None` when the star has no Gaia reddening.
        """
        return self.record.reddening

    @property
    def line_index_classification(self) -> Any:
        """Give the type read from line indices.

        Returns
        -------
        classification : `LineIndexClassification` or `None`
            The cross-check, when it was made.
        """
        return self.record.line_index_classification

    @property
    def probable_spectral_features(self) -> list[dict[str, Any]]:
        """Give the absorption-feature test's results.

        Returns
        -------
        features : `list` [`dict`]
            The entries of `detect_named_features`.
        """
        return self.record.probable_spectral_features

    @property
    def resolution_element_angstrom(self) -> float | None:
        """Give the measured resolution element.

        Returns
        -------
        resolution : `float` or `None`
            The resolution in Angstroms, `None` when a fallback was used.
        """
        return self.spectrum.extraction.resolution_element_angstrom

    @property
    def gaia_xp_comparison(self) -> Any:
        """Give the comparison with the Gaia XP spectrum.

        Returns
        -------
        comparison : `GaiaXpComparison` or `None`
            The comparison record.
        """
        return self.spectrum.quality.gaia_xp_comparison

    @property
    def catalog_comparison(self) -> Any:
        """Give the comparison with the catalog's type and color.

        Returns
        -------
        comparison : `CatalogComparison` or `None`
            The comparison record.
        """
        return self.spectrum.quality.catalog_comparison

    @property
    def wavelength_zero_point(self) -> Any:
        """Give the wavelength zero-point record.

        Returns
        -------
        record : `WavelengthZeroPointRecord` or `None`
            The record.
        """
        return self.spectrum.calibration.wavelength_zero_point

    @property
    def differential_refraction(self) -> Any:
        """Give the differential refraction record.

        Returns
        -------
        record : `DifferentialRefractionRecord` or `None`
            The record.
        """
        return self.spectrum.calibration.differential_refraction

    @property
    def extinction_correction(self) -> Any:
        """Give the airmass correction record.

        Returns
        -------
        record : `ExtinctionCorrectionRecord` or `None`
            The record.
        """
        return self.spectrum.calibration.extinction_correction

    @property
    def self_determined_spectral_type_rms(self) -> float | None:
        """Give the classifier's best relative RMS.

        Returns
        -------
        rms : `float` or `None`
            How far the winning reference is from the spectrum.
        """
        return self.record.self_determined_spectral_type_rms

    @property
    def self_determined_spectral_type_candidates(self) -> list[dict[str, Any]]:
        """Give every reference type the classifier compared.

        Returns
        -------
        candidates : `list` [`dict`]
            The candidates, closest first.
        """
        return self.record.self_determined_spectral_type_candidates

    @property
    def measured_line_spread(self) -> Any:
        """Give the line spread measured from the trail width.

        Returns
        -------
        spread : `MeasuredLineSpread` or `None`
            The measured blur against wavelength.
        """
        return self.spectrum.extraction.measured_line_spread

    @property
    def input_quality(self) -> Any:
        """Give the data-quality numbers of the spectrum.

        Returns
        -------
        assessment : `InputQualityAssessment` or `None`
            The assessment.
        """
        return self.record.input_quality

    @property
    def rms_gap_to_second_best(self) -> float | None:
        """Give how much closer the best reference is than the runner-up.

        Returns
        -------
        gap : `float` or `None`
            The gap in relative RMS.
        """
        return self.record.rms_gap_to_second_best

    @property
    def rms_gap_to_next_class(self) -> float | None:
        """Give how much closer the best reference is than the next class.

        Returns
        -------
        gap : `float` or `None`
            The gap in relative RMS.
        """
        return self.record.rms_gap_to_next_class

    @property
    def calibration(self) -> Any:
        """Give the spectrum's calibration record.

        Returns
        -------
        calibration : `SpectrumCalibration`
            The calibration group.
        """
        return self.spectrum.calibration

    @property
    def extraction(self) -> Any:
        """Give the spectrum's extraction record.

        Returns
        -------
        extraction : `SpectrumExtraction`
            The extraction group.
        """
        return self.spectrum.extraction

    @property
    def quality(self) -> Any:
        """Give the spectrum's quality group.

        Returns
        -------
        quality : `StellarSpectrumQuality`
            The quality group.
        """
        return self.spectrum.quality


def apply_result(
    pipeline: SpectroscopyPipeline,
    result: dict[str, Any],
    image: Any,
    star_id: str = "TestStar",
    *,
    stars: dict[str, Any] | None = None,
) -> AppliedSpectrum:
    """Build the spectrum record of one extraction result.

    Parameters
    ----------
    pipeline : `SpectroscopyPipeline`
        The pipeline that extracted the star.
    result : `dict`
        The extraction result (`_process_single_star`).
    image : `Any`
        The image the star was read from.
    star_id : `str`, optional
        The star's id.
    stars : `dict`, optional
        The star records of the run by id, for a star with catalog values.

    Returns
    -------
    applied : `AppliedSpectrum`
        The finished spectrum and the run record.
    """
    pipeline.spectrum_source = pipeline.spectrum_source or SOURCE
    pipeline._star_records = dict(stars or {})
    pipeline.last_run_records = []
    x, y = result["target_pos"]
    placement = SpectralPlacement(star_id=star_id, x=float(x), y=float(y), position_source="placed")
    pipeline._build_spectrum_record(placement, result, image)
    return AppliedSpectrum(placement, result["spectrum"], pipeline.last_run_records[-1], result)


def star_namespace(**fields: Any) -> SimpleNamespace:
    """Make a bare object that carries the fields a check reads.

    Parameters
    ----------
    **fields
        The attributes.

    Returns
    -------
    namespace : `types.SimpleNamespace`
        The object.
    """
    return SimpleNamespace(**fields)
