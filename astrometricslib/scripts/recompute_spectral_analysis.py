r"""Re-analyze every stored spectrum with the current spectral analysis.

Run it after the analysis, the reference spectra or the instrument response
changed, to bring the spectra already in the library up to date without
extracting anything from the images again. For each stored spectrum it:

1. Drops the samples that were not measured: runs of exact zeros at either
   end of the brightness (where the trail ran off the image), samples
   beyond the camera's wavelength range. The
   spectrum's ``valid_fraction`` and requested wavelength range are recorded.
2. Measures the wavelength zero point again with the template shift fit (see
   `pre_processing.wavelength_zero_point`). The stored wavelengths already
   have the stored offset removed, so the script adds it back, measures
   again and removes the new offset. Like the pipeline, the fit runs on the
   extracted brightness (``RAW_FLUX``), weighted by its extraction errors.
   A sample the pipeline blanked (NaN, see
   ``SpectrumExtraction.masked_samples``) is missing and is left out.
   A spectrum stored with its private ``RAW_FLUX_ERR`` array gives them
   exactly, over the whole spectrum. An older spectrum has only the errors
   of its stored flux; they are carried back by the ratio of the two
   brightnesses (every correction multiplies a sample and its error by the
   same factor). There a sample outside the instrument response's range has
   no stored error, so the fit leaves it out. A spectrum with no zero-point
   record is left alone, since it is not known whether its wavelengths were
   corrected.
3. Starts from the brightness before any response (the spectrum's private
   ``QE_FLUX`` array, the brightness after the quantum-efficiency
   correction) and removes the instrument response again, so a changed
   response is applied once, never twice.
4. Scales the flux for the difference between the target's airmass and the
   airmass of the standard star the response was fitted to (see
   `pre_processing.atmospheric_extinction`). Airmass is how much air the
   light crossed (1.0 straight overhead). The target's airmass is the one
   the pipeline recorded in the spectrum's extinction record when it read
   the frame header. A spectrum with no recorded airmass skips the
   correction, and the skip is recorded.
5. Repeats the spectral-type match, the line tests and, for an emission-line
   source, the redshift (with the new zero-point offset undone, and the
   stored errors carried back to the brightness before the response) with
   `analyze_spectrum` and rebuilds the classification, the line table, the
   comparison with the catalog and the quality entries that depend on them.
   The entries it does not measure again (the headline signal-to-noise and
   the checks of the raw frame) stay as extracted.

The new record keeps its target, setup and filter, so it is saved back to the
same stack row of the star. Check first, then apply::

    python -m astrometricslib.scripts.recompute_spectral_analysis

    python -m astrometricslib.scripts.recompute_spectral_analysis --apply

To work on only the stars of one target, add ``--target`` (for example
``--target Vega``). Without it, every star with a spectrum is recomputed.

``--apply`` copies the catalog database to a timestamped ``.bak`` file in
the same directory before writing anything. Running it again gives the
same results.
"""

import argparse
import logging
import sys

import numpy as np

from astrometricslib import Astrometrics, configure_logging
from astrometricslib._internal.drivers.local_database import backup_catalog_database
from astrometricslib.models.spectrum_records import ExtinctionCorrectionRecord
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    EXTRA_ARRAYS_KEY,
    InstrumentResponseRecord,
    StellarSpectrum,
    build_spectrum_data,
    build_stellar_spectrum,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    output_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import (
    compare_analysis_to_catalog,
)
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import (
    build_classification,
    build_features_table,
    build_spectrum_quality,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import (
    apply_extinction_correction,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    InstrumentResponse,
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread import (
    measure_line_spread,
    to_resolution_profile,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    ResolutionProfile,
    load_line_spread_profile,
    resolve_resolution_element_angstrom,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    measure_wavelength_zero_point,
    shift_wavelengths,
)
from astrometricslib.pipelines.spectroscopy.processing.assess_processing_quality import (
    assess_processing_quality,
)
from astrometricslib.pipelines.spectroscopy.processing.detection_label_limits import (
    build_detection_label_limits,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

logger = logging.getLogger(__name__)

# The job id the re-analyzed quality entries carry. The spectrum keeps the job
# that extracted it; only the entries this script measures again name this job.
RECOMPUTE_JOB_ID = "recompute_spectral_analysis"

# Fewest exact-zero samples in a row, at the start or end of a spectrum,
# that count as "the trail ran off the image". A real spectrum can dip to
# zero at a single sample where a bad pixel was masked, but not for ten in
# a row (about 110 A at this dispersion).
_MINIMUM_ZERO_RUN_SAMPLES = 10

# Fewest samples that must remain for a spectrum to be analyzed at all.
_MINIMUM_SAMPLES_TO_ANALYZE = 30


def find_measured_samples(
    wavelength_angstrom: np.ndarray,
    intensity: np.ndarray,
    minimum_wavelength_angstrom: float,
    maximum_wavelength_angstrom: float,
) -> np.ndarray:
    """Find which samples of a stored spectrum were really measured.

    Trailing and leading runs of exact zeros (at least
    `_MINIMUM_ZERO_RUN_SAMPLES` long) are treated as "off the image", and
    anything outside the camera's wavelength range is dropped.

    Parameters
    ----------
    wavelength_angstrom : `np.ndarray`
        The stored wavelengths, in Angstroms.
    intensity : `np.ndarray`
        The stored brightness values.
    minimum_wavelength_angstrom : `float`
        The shortest wavelength the camera can see, in Angstroms.
    maximum_wavelength_angstrom : `float`
        The longest wavelength the camera can see, in Angstroms.

    Returns
    -------
    measured : `np.ndarray`
        A boolean array, `True` for each sample to keep.
    """
    measured = (
        np.isfinite(wavelength_angstrom)
        & np.isfinite(intensity)
        & (wavelength_angstrom >= minimum_wavelength_angstrom)
        & (wavelength_angstrom <= maximum_wavelength_angstrom)
    )
    # An exact zero, as the old extractor wrote for a sample off the image.
    is_zero = np.isclose(intensity, 0.0, rtol=0.0, atol=0.0)
    # Drop a run of zeros that starts at the end of the spectrum...
    end = len(intensity)
    while end > 0 and is_zero[end - 1]:
        end -= 1
    if len(intensity) - end >= _MINIMUM_ZERO_RUN_SAMPLES:
        measured[end:] = False
    # ...and one that starts at the beginning.
    start = 0
    while start < len(intensity) and is_zero[start]:
        start += 1
    if start >= _MINIMUM_ZERO_RUN_SAMPLES:
        measured[:start] = False
    return measured


def _trimmed(values: np.ndarray | None, measured: np.ndarray) -> np.ndarray | None:
    """Keep only the measured samples of a per-sample array.

    Parameters
    ----------
    values : `numpy.ndarray` or `None`
        One value per sample, or `None`.
    measured : `numpy.ndarray`
        `True` for each sample to keep.

    Returns
    -------
    trimmed : `numpy.ndarray` or `None`
        The kept values, or `None` when there are none to trim or the array
        does not line up with the spectrum one-to-one.
    """
    if values is None or len(values) != measured.size:
        return None
    return np.asarray(values, dtype=float)[measured]


def _errors_on_flux(
    stored_errors: np.ndarray | None, stored_flux: np.ndarray, flux: np.ndarray
) -> np.ndarray | None:
    """Carry a stored spectrum's errors over to another brightness scale.

    Every brightness correction the pipeline makes (quantum efficiency,
    instrument response, airmass) multiplies each sample by a factor, and
    `intensity_variance.propagate_calibration_errors` scales the error by the
    same factor. So the error of the brightness at another stage is the
    stored error times the ratio of the two brightnesses. A sample whose
    ratio is not a finite number (a stored brightness of 0 or NaN, for
    example outside the instrument response's range) has no known error and
    gets NaN; the fits leave such samples out.

    Parameters
    ----------
    stored_errors : `numpy.ndarray` or `None`
        The 1-sigma errors of `stored_flux`.
    stored_flux : `numpy.ndarray`
        The stored brightness.
    flux : `numpy.ndarray`
        The brightness to give errors to, on the same samples.

    Returns
    -------
    errors : `numpy.ndarray` or `None`
        The 1-sigma errors of `flux`, or `None` when none were stored.
    """
    if stored_errors is None:
        return None
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.abs(np.asarray(flux, dtype=float) / np.asarray(stored_flux, dtype=float))
    return np.where(np.isfinite(ratio), stored_errors * ratio, np.nan)


def _remeasure_zero_point(
    spectrum: StellarSpectrum,
    wavelengths: np.ndarray,
    raw_flux: np.ndarray,
    errors: np.ndarray | None,
    trail_width_px: np.ndarray | None,
    camera_line_spread: ResolutionProfile | None,
) -> tuple[np.ndarray, WavelengthZeroPointRecord | None]:
    """Measure a stored spectrum's wavelength zero point again.

    The stored wavelengths already had the old offset removed (when the
    record says it was applied). That offset is added back, the zero point is
    measured on the result as the pipeline does, and the new offset is removed.
    Running this twice gives the same wavelengths.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The stored spectrum, for its zero-point record.
    wavelengths : `numpy.ndarray`
        The stored wavelengths, in Angstroms.
    raw_flux : `numpy.ndarray`
        The extracted brightness, as read off the image.
    errors : `numpy.ndarray` or `None`
        The 1-sigma errors that go with ``raw_flux``, when known.
    trail_width_px : `numpy.ndarray` or `None`
        The trail width along the spectrum.
    camera_line_spread : `ResolutionProfile` or `None`
        The camera's stored line spread, used when the trail widths give none.

    Returns
    -------
    wavelengths : `numpy.ndarray`
        The wavelengths with the new offset removed; the input when the
        spectrum has no zero-point record (it is then not known whether its
        wavelengths were corrected, so they are left alone).
    record : `WavelengthZeroPointRecord` or `None`
        The new record, or the old one (`None`) when nothing was measured.
    """
    previous = spectrum.calibration.wavelength_zero_point
    if previous is None:
        return wavelengths, None
    previous_offset = (
        previous.offset_angstrom if previous.is_applied and previous.offset_angstrom is not None else 0.0
    )
    read_wavelengths = wavelengths + previous_offset
    blur_angstrom, _is_blur_measured = resolve_resolution_element_angstrom(read_wavelengths, trail_width_px)
    own_line_spread = to_resolution_profile(measure_line_spread(read_wavelengths, trail_width_px))
    record = measure_wavelength_zero_point(
        read_wavelengths,
        raw_flux,
        blur_angstrom,
        own_line_spread or camera_line_spread,
        previous.zero_order_saturated_pixel_fraction,
        intensity_error=errors if errors is not None and errors.size == wavelengths.size else None,
    )
    return shift_wavelengths(read_wavelengths, record), record


def recompute_spectrum(
    star: StellarObject,
    spectrum: StellarSpectrum,
    instrument_response: InstrumentResponse | None,
    minimum_wavelength_angstrom: float,
    maximum_wavelength_angstrom: float,
    resolution_profile: ResolutionProfile | None = None,
) -> StellarSpectrum:
    """Repair and re-analyze one stored spectrum.

    The brightness before any response (the private ``QE_FLUX`` array, or
    ``RAW_FLUX`` when the camera has no quantum-efficiency curve) is the
    starting point, so a changed instrument response is applied again and
    never twice. Nothing is read from the image.

    Parameters
    ----------
    star : `StellarObject`
        The star the spectrum belongs to, for its catalog values.
    spectrum : `StellarSpectrum`
        The stored spectrum. It is not changed.
    instrument_response : `InstrumentResponse` or `None`
        The stored correction for the camera the spectrum was taken with,
        or `None` when none has been derived.
    minimum_wavelength_angstrom : `float`
        The shortest wavelength the camera can see, in Angstroms.
    maximum_wavelength_angstrom : `float`
        The longest wavelength the camera can see, in Angstroms.
    resolution_profile : `ResolutionProfile`, optional
        How the camera's blur changes with wavelength (see
        `load_line_spread_profile`), or `None` when none is stored.

    Returns
    -------
    recomputed : `StellarSpectrum`
        A new record for the same stack. Its classification, line table,
        calibration, extraction facts and the quality entries that depend on
        them are measured again; the other quality entries are kept.
    """
    data = spectrum.data
    wavelengths = np.asarray(data.spectral_axis.value, dtype=float)
    flux = np.asarray(data.flux.value, dtype=float)
    errors = None if data.uncertainty is None else np.asarray(data.uncertainty.array, dtype=float)
    was_response_corrected = bool(data.meta.get("is_response_corrected", False))
    extras = {
        name: np.asarray(values, dtype=float) for name, values in data.meta.get(EXTRA_ARRAYS_KEY, {}).items()
    }
    # The brightness the analysis starts from: as extracted, and after the
    # quantum-efficiency correction. A spectrum with no response keeps its
    # flux as the extracted brightness.
    raw_flux = extras.get("RAW_FLUX", flux if not was_response_corrected else None)
    if raw_flux is None:
        raw_flux = flux
    corrected = extras.get("QE_FLUX")
    measured = find_measured_samples(
        wavelengths, raw_flux, minimum_wavelength_angstrom, maximum_wavelength_angstrom
    )
    if corrected is not None and corrected.size == measured.size:
        measured &= np.isfinite(corrected)
    requested_range = spectrum.extraction.requested_wavelength_range_angstrom or [
        float(wavelengths.min()),
        float(wavelengths.max()),
    ]
    valid_fraction = float(measured.mean())
    extraction = spectrum.extraction.model_copy(
        update={"requested_wavelength_range_angstrom": requested_range, "valid_fraction": valid_fraction}
    )

    wavelengths = wavelengths[measured]
    raw_flux = raw_flux[measured]
    old_flux = flux[measured]
    errors = _trimmed(errors, measured)
    corrected = _trimmed(corrected, measured)
    trimmed_extras = {name: _trimmed(values, measured) for name, values in extras.items()}
    trimmed_extras = {name: values for name, values in trimmed_extras.items() if values is not None}

    if wavelengths.size < _MINIMUM_SAMPLES_TO_ANALYZE:
        return build_stellar_spectrum(
            wavelengths,
            old_flux,
            errors,
            target_id=spectrum.target_id,
            configuration_id=spectrum.configuration_id,
            filter=spectrum.filter,
            job_id=spectrum.job_id,
            classification=build_classification(
                {"spectral_type": "Unknown", "reason": "too little of the spectrum was measured"},
                is_emission_source=False,
            ),
            features=build_features_table([], [], None),
            calibration=spectrum.calibration,
            extraction=extraction,
            quality=spectrum.quality,
            is_response_corrected=was_response_corrected,
            extra_arrays=trimmed_extras,
        )

    trail_width = trimmed_extras.get("TRAIL_WIDTH")
    # The errors every other brightness's errors are carried from: the
    # extraction errors (``RAW_FLUX_ERR``, exact and defined everywhere) when
    # the spectrum stored them, else the errors of the stored flux.
    extraction_errors = trimmed_extras.get("RAW_FLUX_ERR")
    if extraction_errors is not None:
        source_errors, source_flux = extraction_errors, raw_flux
    else:
        source_errors, source_flux = errors, old_flux
    # The pipeline fits the zero point on the extracted brightness, weighted
    # by the extraction errors; the stored errors are carried back to it.
    wavelengths, zero_point = _remeasure_zero_point(
        spectrum,
        wavelengths,
        raw_flux,
        _errors_on_flux(source_errors, source_flux, raw_flux),
        trail_width,
        resolution_profile,
    )
    calibration = spectrum.calibration
    if zero_point is not None:
        calibration = calibration.model_copy(update={"wavelength_zero_point": zero_point})

    # The instrument response was derived from QE-corrected spectra, so it is
    # only ever applied to one (see the pipeline's `_build_spectrum_record`).
    best_available_intensity = corrected if corrected is not None else raw_flux
    response = instrument_response if corrected is not None else None
    response_corrected_intensity = (
        apply_instrument_response(wavelengths, best_available_intensity, response)
        if response is not None
        else None
    )
    # Scale to the response star's airmass, as the pipeline does. The frame
    # header is not available here, so the airmass is the one recorded with
    # the spectrum when it was extracted.
    extinction_record = None
    previous_extinction = spectrum.calibration.extinction_correction
    if response_corrected_intensity is not None and response is not None:
        response_corrected_intensity, extinction_record = apply_extinction_correction(
            wavelengths,
            response_corrected_intensity,
            previous_extinction.target_airmass if previous_extinction is not None else None,
            response.reference_airmass,
        )

    # The stored errors belong to the stored flux. They are scaled by how much
    # the flux changed, so a changed response moves the error bars with it.
    corrected_errors = None
    if errors is not None and was_response_corrected and response_corrected_intensity is not None:
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.abs(response_corrected_intensity / old_flux)
        corrected_errors = np.where(np.isfinite(ratio), errors * ratio, errors)

    # The analysis tests the brightness before the response, so it needs that
    # brightness's errors, as the pipeline passes them. Without them an
    # emission-line source gets no redshift.
    intensity_errors = _errors_on_flux(source_errors, source_flux, best_available_intensity)

    analysis = analyze_spectrum(
        wavelengths,
        best_available_intensity,
        response_corrected_intensity,
        trail_width_px=trail_width,
        extraction_box_width_px=(
            float(spectrum.extraction.rectangle[3])
            if spectrum.extraction.rectangle is not None and len(spectrum.extraction.rectangle) > 3
            else None
        ),
        resolution_profile=resolution_profile,
        possible_neighbor_contamination=spectrum.extraction.possible_neighbor_contamination,
        extinction_correction=extinction_record,
        intensity_errors=intensity_errors,
        response_corrected_intensity_errors=corrected_errors,
        valid_fraction=valid_fraction,
        zero_point_uncertainty_angstrom=(
            calibration.wavelength_zero_point.uncertainty_angstrom
            if calibration.wavelength_zero_point is not None and calibration.wavelength_zero_point.is_applied
            else None
        ),
        # The offset just removed from `wavelengths` (none when the spectrum
        # has no zero-point record), so an emission-line source's redshift is
        # measured with it undone.
        applied_zero_point_offset_angstrom=(
            calibration.wavelength_zero_point.offset_angstrom
            if calibration.wavelength_zero_point is not None
            and calibration.wavelength_zero_point.is_applied
            and calibration.wavelength_zero_point.offset_angstrom is not None
            else None
        ),
        neighbor_share=spectrum.extraction.neighbor_share_estimate,
        sample_correlation=spectrum.extraction.sample_correlation or (),
    )
    is_response_corrected = analysis.response_corrected_intensity is not None
    new_flux = np.asarray(
        analysis.response_corrected_intensity if is_response_corrected else raw_flux, dtype=float
    )
    new_errors = (
        corrected_errors if is_response_corrected else _errors_on_flux(source_errors, source_flux, raw_flux)
    )

    # The catalog is read only after the analysis, to compare and record.
    catalog = star.catalog
    catalog_spectral_type = catalog.spectral_type if catalog is not None else None
    catalog_comparison = compare_analysis_to_catalog(
        analysis,
        wavelengths,
        catalog_spectral_type,
        catalog.b_minus_v if catalog is not None else None,
        resolution_profile=resolution_profile,
        response_corrected_intensity_errors=corrected_errors,
    )
    checkpoints = [
        assess_processing_quality(
            classification=analysis.classification,
            features=analysis.features,
            synthetic_b_minus_v=analysis.synthetic_b_minus_v,
            emission_lines=analysis.emission_lines,
            is_emission_line_source=analysis.is_emission_line_source,
            second_order_blue_to_red_ratio=trimmed_extras.get("ORDER2_RATIO"),
        ),
        output_quality_checkpoint(
            analysis.classification,
            own_spectral_type=str(analysis.classification["spectral_type"]),
            catalog_spectral_type=catalog_spectral_type,
            catalog_comparison=catalog_comparison,
            gaia_xp_comparison=spectrum.quality.gaia_xp_comparison,
        ),
    ]
    # Only the entries made again replace the stored ones. The headline
    # signal-to-noise and the checks of the raw frame stay as extracted.
    measured_again = build_spectrum_quality(
        checkpoints,
        job_id=RECOMPUTE_JOB_ID,
        signal_to_noise=None,
        catalog_comparison=catalog_comparison,
        gaia_xp_comparison=spectrum.quality.gaia_xp_comparison,
    )
    updates = {
        name: getattr(measured_again, name)
        for name in type(measured_again).model_fields
        if getattr(measured_again, name) is not None
    }
    quality = spectrum.quality.model_copy(update=updates)
    calibration = calibration.model_copy(
        update={
            "extinction_correction": (
                ExtinctionCorrectionRecord.model_validate(analysis.extinction_correction)
                if analysis.extinction_correction is not None
                else None
            ),
            "instrument_response": InstrumentResponseRecord(
                is_applied=is_response_corrected,
                camera_name=None if response is None else response.camera_name,
                standard_star=None if response is None else response.reference_type,
                reference_source=None if response is None else response.source,
                reference_airmass=None if response is None else response.reference_airmass,
            ),
        }
    )
    extraction = extraction.model_copy(
        update={
            "resolution_element_angstrom": (
                analysis.resolution_element_angstrom if analysis.is_resolution_measured else None
            )
        }
    )
    features = build_features_table(
        analysis.features,
        analysis.emission_lines,
        build_detection_label_limits(),
        build_spectrum_data(wavelengths, new_flux, new_errors, {}),
        is_glowing_gas=analysis.is_emission_line_source,
    )
    return build_stellar_spectrum(
        wavelengths,
        new_flux,
        new_errors,
        target_id=spectrum.target_id,
        configuration_id=spectrum.configuration_id,
        filter=spectrum.filter,
        job_id=spectrum.job_id,
        classification=build_classification(
            analysis.classification,
            is_emission_source=analysis.is_emission_line_source,
            emission_redshift=analysis.emission_redshift,
            neighbor_share=extraction.neighbor_share_estimate,
            nearest_zero_order_separation_px=extraction.nearest_zero_order_separation_px,
        ),
        features=features,
        calibration=calibration,
        extraction=extraction,
        quality=quality,
        is_response_corrected=is_response_corrected,
        extra_arrays=trimmed_extras,
    )


def recompute_star(
    star: StellarObject,
    instrument_response: InstrumentResponse | None,
    minimum_wavelength_angstrom: float,
    maximum_wavelength_angstrom: float,
    resolution_profile: ResolutionProfile | None = None,
) -> bool:
    """Re-analyze every stored spectrum of a star, in place.

    Each new record keeps its target, setup and filter, so saving the star
    writes it back to the same stack row.

    Parameters
    ----------
    star : `StellarObject`
        The star, changed in place (its ``spectra`` list is replaced).
    instrument_response : `InstrumentResponse` or `None`
        The stored correction for the camera, or `None` when none exists.
    minimum_wavelength_angstrom, maximum_wavelength_angstrom : `float`
        The wavelength limits of the camera, in Angstroms.
    resolution_profile : `ResolutionProfile`, optional
        How the camera's blur changes with wavelength.

    Returns
    -------
    changed : `bool`
        `True` when the star had a spectrum to re-analyze.
    """
    if not star.spectra:
        return False
    star.spectra = [
        recompute_spectrum(
            star,
            spectrum,
            instrument_response,
            minimum_wavelength_angstrom,
            maximum_wavelength_angstrom,
            resolution_profile,
        )
        for spectrum in star.spectra
    ]
    return True


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        Parser covering whether to write.
    """
    parser = argparse.ArgumentParser(
        prog="recompute_spectral_analysis",
        description="Repair stored spectra and recompute their spectral type and feature tests.",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write the results. Without this only a report is printed."
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Only recompute the stars of this target (for example Vega). Default: every star.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Explicitly request a preview. This is already the default."
    )
    return parser


def run_recompute(argv: list[str] | None = None) -> int:
    """Report or apply the recomputation for every star with a spectrum.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success, ``1`` if `--apply` was requested but the safety
        backup could not be made.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("recompute_spectral_analysis", level=logging.INFO, log_dir="")

    astrometrics = Astrometrics()
    camera_name = astrometrics.config.get_primary_camera_name()
    camera_config = astrometrics.config.get_camera_config(camera_name)
    minimum_wavelength_angstrom = float(camera_config.get("sensor_min_wavelength", 300.0)) * 10.0
    maximum_wavelength_angstrom = float(camera_config.get("sensor_max_wavelength", 1000.0)) * 10.0
    instrument_response = load_instrument_response(camera_name)
    resolution_profile = load_line_spread_profile(camera_name)

    star_ids = [
        summary.id
        for summary in astrometrics._catalog_access.list_star_summaries(target_id=arguments.target)
        if summary.has_spectra
    ]
    if not star_ids:
        print(
            "No stars with spectra found"
            + (f" for target {arguments.target!r}." if arguments.target else ".")
        )
        return 0

    stars = astrometrics._catalog_access.get_by_ids("stellar_catalog", star_ids)
    print(
        f"{len(stars)} star(s) with spectra, camera {camera_name} "
        f"({minimum_wavelength_angstrom:.0f}-{maximum_wavelength_angstrom:.0f} A):"
    )
    changed_stars = []
    for star in stars:
        before_samples = sum(len(spectrum.data.spectral_axis) for spectrum in star.spectra)
        before_type = (
            star.spectrum.classification.spectral_type if star.spectrum is not None else None
        ) or ""
        if not recompute_star(
            star,
            instrument_response,
            minimum_wavelength_angstrom,
            maximum_wavelength_angstrom,
            resolution_profile,
        ):
            continue
        changed_stars.append(star)
        best = star.spectrum
        detected = [
            str(row["name"]).split("(")[-1].strip(")")
            for row in best.features
            if str(row["verdict"]) in ("detected", "possible")
        ]
        after_type = (best.classification.spectral_type or "Unknown") if best is not None else "Unknown"
        catalog_type = (star.catalog.spectral_type if star.catalog is not None else None) or "-"
        print(
            f"  {star.id[:36]:36s} samples {before_samples:4d} -> "
            f"{sum(len(spectrum.data.spectral_axis) for spectrum in star.spectra):4d}  "
            f"type {before_type or '-':8s} -> {after_type:8s} "
            f"(catalog {catalog_type:8s})  features: {', '.join(detected) or 'none'}"
        )

    if not arguments.apply:
        print("\nDry run: nothing was written. Re-run with --apply to save these results.")
        return 0

    backup_path = backup_catalog_database(astrometrics.config)
    if backup_path is None:
        print(
            "\nCould not create a safety backup of the catalog database; aborting without writing anything."
        )
        return 1
    print(f"\nBacked up the catalog database to {backup_path}.")
    # The library keeps one spectrum for each star and stack. Each new record
    # names the target, setup and filter of its stack, so it is saved back to
    # the same stack row.
    astrometrics._catalog_access.merge_and_record(
        "stellar_catalog", changed_stars, lambda _existing, updated: updated
    )
    print(f"Saved {len(changed_stars)} star(s).")
    return 0


if __name__ == "__main__":
    sys.exit(run_recompute())
