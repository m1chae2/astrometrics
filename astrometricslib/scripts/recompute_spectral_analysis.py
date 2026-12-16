r"""Re-analyze every stored spectrum with the current spectral analysis.

Spectra saved by older versions of the pipeline have three problems this
script repairs without re-extracting anything from the images:

1. Where the spectrum trail ran off the image, the missing part was saved
   as brightness zero. Runs of exact zeros at either end are removed and
   the star's ``valid_fraction`` and requested wavelength range are
   recorded, so the spectrum shows where measurement really stopped.
2. Samples beyond the camera's wavelength range are removed.
3. The wavelength zero point is measured again, with the template shift
   fit (see `pre_processing.wavelength_zero_point`). The pipeline stored the
   wavelengths after it removed the zero point it measured. The script adds
   the stored offset back, measures again, and removes the new offset. A
   spectrum with no stored zero-point record is left alone, since it is not
   known whether its wavelengths were corrected.
4. The spectral-type match and the absorption-feature test were made with
   older, less careful methods. They are recomputed with
   `analyze_spectrum`: the instrument's response is removed before
   matching reference spectra, and each feature gets a p-value, an
   expected depth and a verdict.
5. The pipeline scales the response-corrected flux for the difference
   between the target's airmass and the airmass of the standard star the
   response was fitted to (see
   `pre_processing.atmospheric_extinction`). Airmass is how much air the
   light crossed (1.0 straight overhead). The script applies the same
   correction with the same function, so a recomputed spectrum matches the
   one the pipeline would give. The target's airmass is the one the
   pipeline recorded in the spectrum's ``extinction_correction`` record
   when it read the frame header. A spectrum saved before that record
   existed has no airmass here, so the correction is skipped and the skip
   is recorded.

Check first, then apply::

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
from astrometricslib.models.stellar_source import (
    ExtinctionCorrectionRecord,
    SpectroscopyResult,
    StellarObject,
)
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import (
    compare_analysis_to_catalog,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.assess_input_quality import assess_input_quality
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
from astrometricslib.pipelines.spectroscopy.processing.detection_label_limits import (
    build_detection_label_limits,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import analyze_spectrum

logger = logging.getLogger(__name__)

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


def _recorded_target_airmass(spectroscopy: SpectroscopyResult) -> float | None:
    """Read the airmass the pipeline recorded for a stored spectrum.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        The star's stored spectrum.

    Returns
    -------
    airmass : `float` or `None`
        The target airmass in the spectrum's extinction record, or `None`
        when the spectrum has no such record (it was saved before the
        pipeline recorded one) or the record has no airmass.
    """
    record = spectroscopy.extinction_correction
    return record.target_airmass if record is not None else None


def _remeasure_zero_point(
    spectroscopy: SpectroscopyResult, camera_line_spread: ResolutionProfile | None
) -> bool:
    """Measure a stored spectrum's wavelength zero point again, in place.

    The stored wavelengths already had the old offset removed (when the
    record says it was applied). That offset is added back, the zero point is
    measured on the result as the pipeline does, and the new offset is removed.
    Running this twice gives the same wavelengths.

    Parameters
    ----------
    spectroscopy : `SpectroscopyResult`
        The stored spectrum. Its wavelengths and zero-point record are
        replaced. A spectrum with no zero-point record is left alone.
    camera_line_spread : `ResolutionProfile` or `None`
        The camera's stored line spread, used when the trail widths give none.

    Returns
    -------
    is_remeasured : `bool`
        `True` when the zero point was measured again.
    """
    previous = spectroscopy.wavelength_zero_point
    if previous is None or not spectroscopy.wavelengths_angstrom:
        return False
    stored = np.array(spectroscopy.wavelengths_angstrom, dtype=float)
    previous_offset = (
        previous.offset_angstrom if previous.is_applied and previous.offset_angstrom is not None else 0.0
    )
    read_wavelengths = stored + previous_offset
    errors = spectroscopy.intensity_errors
    blur_angstrom, _is_blur_measured = resolve_resolution_element_angstrom(
        read_wavelengths, spectroscopy.trail_width_px
    )
    own_line_spread = to_resolution_profile(
        measure_line_spread(read_wavelengths, spectroscopy.trail_width_px)
    )
    record = measure_wavelength_zero_point(
        read_wavelengths,
        np.array(spectroscopy.intensities, dtype=float),
        blur_angstrom,
        own_line_spread or camera_line_spread,
        previous.zero_order_saturated_pixel_fraction,
        intensity_error=(
            np.array(errors, dtype=float) if errors is not None and len(errors) == stored.size else None
        ),
    )
    spectroscopy.wavelengths_angstrom = shift_wavelengths(read_wavelengths, record).tolist()
    spectroscopy.wavelength_zero_point = record
    return True


def recompute_star(
    star: StellarObject,
    instrument_response: InstrumentResponse | None,
    minimum_wavelength_angstrom: float,
    maximum_wavelength_angstrom: float,
    resolution_profile: ResolutionProfile | None = None,
) -> bool:
    """Repair and re-analyze one star's stored spectrum, in place.

    Parameters
    ----------
    star : `StellarObject`
        The star, changed in place.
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
    changed : `bool`
        `True` when the star had a spectrum to re-analyze.
    """
    spectroscopy = star.spectroscopy
    if spectroscopy is None or not spectroscopy.wavelengths_angstrom:
        return False

    wavelengths = np.array(spectroscopy.wavelengths_angstrom, dtype=float)
    intensities = np.array(spectroscopy.intensities, dtype=float)
    corrected = (
        np.array(spectroscopy.quantum_efficiency_corrected_intensities, dtype=float)
        if spectroscopy.quantum_efficiency_corrected_intensities
        else None
    )
    measured = find_measured_samples(
        wavelengths, intensities, minimum_wavelength_angstrom, maximum_wavelength_angstrom
    )
    if corrected is not None and corrected.size == measured.size:
        measured &= np.isfinite(corrected)

    if spectroscopy.requested_wavelength_range_angstrom is None:
        spectroscopy.requested_wavelength_range_angstrom = [
            float(wavelengths.min()),
            float(wavelengths.max()),
        ]
    spectroscopy.valid_fraction = float(measured.mean())

    def trim(values: list | None) -> list | None:
        """Keep only the measured samples of a per-sample list.

        Returns
        -------
        trimmed : `list` or `None`
            The kept values, or the input unchanged if it does not line up
            with the spectrum one-to-one.
        """
        if values is None or len(values) != measured.size:
            return values
        return np.asarray(values, dtype=float)[measured].tolist()

    spectroscopy.wavelengths_angstrom = wavelengths[measured].tolist()
    spectroscopy.intensities = intensities[measured].tolist()
    if corrected is not None and corrected.size == measured.size:
        spectroscopy.quantum_efficiency_corrected_intensities = corrected[measured].tolist()
    spectroscopy.intensity_errors = trim(spectroscopy.intensity_errors)
    spectroscopy.trail_centerline_px = trim(spectroscopy.trail_centerline_px)
    spectroscopy.trail_width_px = trim(spectroscopy.trail_width_px)
    spectroscopy.second_order_blue_to_red_ratio = trim(spectroscopy.second_order_blue_to_red_ratio)

    if len(spectroscopy.wavelengths_angstrom) < _MINIMUM_SAMPLES_TO_ANALYZE:
        spectroscopy.self_determined_spectral_type = "Unknown"
        spectroscopy.self_determined_spectral_type_rms = None
        spectroscopy.self_determined_spectral_type_note = "too little of the spectrum was measured"
        spectroscopy.self_determined_spectral_type_candidates = []
        spectroscopy.probable_spectral_features = []
        spectroscopy.emission_lines = []
        spectroscopy.is_emission_line_source = False
        return True

    _remeasure_zero_point(spectroscopy, resolution_profile)

    # The instrument response was derived from QE-corrected spectra, so it
    # is only ever applied to one -- see pipeline.py's own
    # _apply_result_to_stellar_object, which computes this the same way.
    best_available_intensity = (
        spectroscopy.quantum_efficiency_corrected_intensities
        if spectroscopy.quantum_efficiency_corrected_intensities
        else spectroscopy.intensities
    )
    response = instrument_response if spectroscopy.quantum_efficiency_corrected_intensities else None
    response_corrected_intensity = (
        apply_instrument_response(
            np.array(spectroscopy.wavelengths_angstrom), np.array(best_available_intensity), response
        )
        if response is not None
        else None
    )
    # Scale to the response star's airmass, as pipeline.py does. The frame
    # header is not available here, so the airmass is the one recorded with
    # the spectrum when it was extracted.
    extinction_record = None
    if response_corrected_intensity is not None and response is not None:
        response_corrected_intensity, extinction_record = apply_extinction_correction(
            np.array(spectroscopy.wavelengths_angstrom),
            response_corrected_intensity,
            _recorded_target_airmass(spectroscopy),
            response.reference_airmass,
        )

    analysis = analyze_spectrum(
        np.array(spectroscopy.wavelengths_angstrom),
        np.array(best_available_intensity),
        response_corrected_intensity,
        trail_width_px=spectroscopy.trail_width_px,
        extraction_box_width_px=(
            float(spectroscopy.rectangle[3])
            if spectroscopy.rectangle is not None and len(spectroscopy.rectangle) > 3
            else None
        ),
        resolution_profile=resolution_profile,
        possible_neighbor_contamination=spectroscopy.possible_neighbor_contamination,
        extinction_correction=extinction_record,
        zero_point_uncertainty_angstrom=(
            zero_point.uncertainty_angstrom
            if (zero_point := spectroscopy.wavelength_zero_point) is not None and zero_point.is_applied
            else None
        ),
    )
    spectroscopy.extinction_correction = (
        ExtinctionCorrectionRecord.model_validate(analysis.extinction_correction)
        if analysis.extinction_correction is not None
        else None
    )
    spectroscopy.emission_lines = analysis.emission_lines
    spectroscopy.detection_label_limits = build_detection_label_limits()
    spectroscopy.is_emission_line_source = analysis.is_emission_line_source
    spectroscopy.response_corrected_intensities = analysis.response_corrected_intensity
    spectroscopy.resolution_element_angstrom = (
        analysis.resolution_element_angstrom if analysis.is_resolution_measured else None
    )
    classification = analysis.classification
    spectroscopy.self_determined_spectral_type = str(classification["spectral_type"])
    spectroscopy.self_determined_spectral_type_rms = classification["classification_rms"]
    spectroscopy.self_determined_spectral_type_note = str(classification.get("reason") or "")
    spectroscopy.self_determined_spectral_type_candidates = classification["ranked_types"]
    spectroscopy.probable_spectral_features = analysis.features
    # The catalog is read only after the analysis, to compare and record.
    spectroscopy.catalog_comparison = compare_analysis_to_catalog(
        analysis,
        np.array(spectroscopy.wavelengths_angstrom),
        star.spectral_type,
        star.b_minus_v,
        resolution_profile=resolution_profile,
    )
    spectroscopy.input_quality = assess_input_quality(
        resolution_element_angstrom=analysis.resolution_element_angstrom,
        is_resolution_measured=analysis.is_resolution_measured,
        zero_order_saturated_pixel_fraction=None,
        valid_fraction=spectroscopy.valid_fraction,
        signal_to_noise=analysis.signal_to_noise,
    )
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
        before_samples = len(star.spectroscopy.wavelengths_angstrom)
        before_type = star.spectroscopy.self_determined_spectral_type
        if not recompute_star(
            star,
            instrument_response,
            minimum_wavelength_angstrom,
            maximum_wavelength_angstrom,
            resolution_profile,
        ):
            continue
        changed_stars.append(star)
        spectroscopy = star.spectroscopy
        detected = [
            str(feature["feature"]).split("(")[-1].strip(")")
            for feature in spectroscopy.probable_spectral_features
            if feature["verdict"] in ("detected", "possible")
        ]
        print(
            f"  {star.id[:36]:36s} samples {before_samples:4d} -> "
            f"{len(spectroscopy.wavelengths_angstrom):4d}  "
            f"type {before_type or '-':8s} -> {spectroscopy.self_determined_spectral_type:8s} "
            f"(catalog {star.spectral_type or '-':8s})  features: {', '.join(detected) or 'none'}"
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
    # The library keeps one spectrum for each star and stack. Each star was
    # read with the key of the stack its spectrum belongs to, and the star
    # object keeps that key, so it is saved back to the same stack row.
    astrometrics._catalog_access.merge_and_record(
        "stellar_catalog", changed_stars, lambda _existing, updated: updated
    )
    print(f"Saved {len(changed_stars)} star(s).")
    return 0


if __name__ == "__main__":
    sys.exit(run_recompute())
