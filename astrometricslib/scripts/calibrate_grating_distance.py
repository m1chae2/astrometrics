r"""Measure the distance from the grating to the sensor with several stars.

Run it after moving the grating, changing a spacer or changing the camera.
For each target it takes the newest spectrum stack, and compares the
brightest star's trail with the reference spectrum of its catalog type at
many trial distances. Every star gets a small position shift of its own; the
distance is the one that suits all stars together. It only prints, unless
``--save`` is given. Targets are the names of stars with a catalog type, or
``NAME:TYPE``::

    python -m astrometricslib.scripts.calibrate_grating_distance \
        --target Alcor Alhena Arcturus Aldebaran Vega:A0V

Without ``--target`` every target with a spectrum stack is used whose own
bright star has a stored spectrum and catalog type.
"""

import argparse
import logging
import sys

import astropy.units as u
import numpy as np

from astrometricslib import AppConfiguration, Astrometrics, configure_logging
from astrometricslib._internal.drivers.camera_profile_store import backup_config_file, resolve_camera_profile
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.shared.analysis_configuration import analyzed_camera_name
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing import template_shift_fit as shift_fit
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_mask import atmospheric_band_mask
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    InstrumentResponse,
    apply_instrument_response,
    load_instrument_response,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.optics_physics import (
    calculate_pixel_offset,
    calculate_wavelength,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.quantum_efficiency_correction import (
    QuantumEfficiencyCurve,
    apply_quantum_efficiency_correction,
    curve_from_profile_record,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    load_line_spread_profile,
    resolve_resolution_element_angstrom,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
    build_zero_order_placements,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import nearest_reference_type
from astrometricslib.models.target import Target
from astrometricslib.utilities import ConfigLoader, SpectroscopyConfig

# The search stays this close to the stored distance unless --search says
# otherwise: about 2 mm above 16.5 mm one hydrogen line falls on the next one
# and gives a false match.
SEARCH_HALF_WIDTH_MM = 1.0
STEP_MM = 0.02
MINIMUM_STARS = 3
# Without a given type, the star must be bright and where the target points,
# so it is the brightest trail of the stack.
NEAR_TARGET = 3.0 * u.arcmin
FAINTEST_MAGNITUDE = 6.0
# The largest standard deviation between the stars' own distances at which
# --save still writes. Five stars on the ASI533 scattered by 0.15 mm in
# December 2026; a larger scatter means a false match or a changed setup.
MAXIMUM_SPREAD_MM = 0.2


def explained_by_distance(
    distances_px: np.ndarray,
    counts: np.ndarray,
    reference_type: str,
    config: SpectroscopyConfig,
    grid_mm: np.ndarray,
    quantum_efficiency: QuantumEfficiencyCurve | None = None,
    response: InstrumentResponse | None = None,
) -> np.ndarray:
    """Say how well one trail matches its reference at each trial distance.

    Parameters
    ----------
    distances_px : `numpy.ndarray`
        The distance of each sample of the trail from the star, in pixels.
    counts : `numpy.ndarray`
        The trail's brightness at those distances.
    reference_type : `str`
        The label of the bundled reference spectrum.
    config : `SpectroscopyConfig`
        The camera and grating. Its stored distance chooses the samples.
    grid_mm : `numpy.ndarray`
        The trial distances, in millimeters.
    quantum_efficiency : `QuantumEfficiencyCurve`, optional
        The camera's sensitivity, divided out when given.
    response : `InstrumentResponse`, optional
        The instrument's tilt, divided out when given.

    Returns
    -------
    explained : `numpy.ndarray`
        For each distance, the fraction of the lines' signal the reference
        explains with its best position shift (0 to 1).
    """

    def angstrom(distance_mm: float, pixels: np.ndarray) -> np.ndarray:
        """Give the wavelengths at some pixel distances.

        Returns
        -------
        wavelengths : `numpy.ndarray`
            In Angstroms.
        """
        return 10.0 * calculate_wavelength(
            pixel_offset_px=pixels,
            grating_distance_mm=distance_mm,
            lines_per_mm=config.grating_lines_per_mm,
            pixel_size_um=config.camera.pixel_size_um,
        )

    # The same samples for every trial: 4000 to 7500 A, outside the air's
    # bands, as the stored distance places them.
    nominal = angstrom(config.grating_distance_mm, distances_px)
    keep = (nominal >= 4000.0) & (nominal <= 7500.0) & ~atmospheric_band_mask(nominal)
    distances_px, counts = distances_px[keep], counts[keep]
    width, _ = resolve_resolution_element_angstrom(nominal[keep], None)
    profile = load_line_spread_profile(config.camera.name)
    explained = np.zeros(grid_mm.size)
    for index, distance_mm in enumerate(grid_mm):
        wavelengths = angstrom(float(distance_mm), distances_px)
        flux = counts
        if quantum_efficiency is not None:
            flux = apply_quantum_efficiency_correction(wavelengths / 10.0, flux, quantum_efficiency)
        if response is not None:
            flux = apply_instrument_response(wavelengths, flux, response)
        usable = np.isfinite(flux)
        templates = [
            template
            for template in shift_fit.prepare_templates(
                width, profile, (wavelengths[usable].min(), wavelengths[usable].max())
            )
            if template.name == reference_type
        ]
        fit = shift_fit.fit_template_shift(wavelengths[usable], flux[usable], templates, width)
        explained[index] = 0.0 if fit is None else fit.explained_signal_fraction
    return explained


def read_trail(
    astrometrics: Astrometrics, stack_path: str, config: SpectroscopyConfig
) -> tuple[np.ndarray, np.ndarray]:
    """Extract the trail of the brightest star of a spectrum stack.

    Returns
    -------
    distances_px, counts : `numpy.ndarray`
        The distance of each sample from the star, and its brightness.

    Raises
    ------
    AstrometricsError
        If no star is found.
    """
    image = AstrometricsImage(stack_path)
    stars = build_zero_order_placements(image, config)
    if not stars:
        raise AstrometricsError("no star was found in the stack")
    pipeline = SpectroscopyPipeline(config=config, drivers=astrometrics.processing._drivers)
    result = pipeline._process_single_star(image, (stars[0].x, stars[0].y), auto_detect_angle=True)
    return np.asarray(result["sample_distances_px"], float), np.asarray(result["intensities"], float)


def _typed_star_type(astrometrics: Astrometrics, target: Target) -> str | None:
    """Give the catalog type of the bright star a target points at.

    Returns
    -------
    spectral_type : `str` or `None`
        The type of the bright stored star at the target's position, or
        `None` when there is none.
    """
    if target.sky is None:
        return None
    found = astrometrics.stars.query(
        near=target,
        radius=NEAR_TARGET,
        has_spectra=True,
        magnitude_max=FAINTEST_MAGNITUDE,
        order_by="useful",
    )
    for summary in found.items:
        star = astrometrics.stars.get(summary.id)
        if star and star.catalog and star.catalog.spectral_type:
            return star.catalog.spectral_type
    return None


def _camera_config(configuration: AppConfiguration, camera: str) -> SpectroscopyConfig:
    """Give the spectroscopy settings of one camera.

    Returns
    -------
    config : `SpectroscopyConfig`
        The camera and grating settings.
    """
    return ConfigLoader.load_spectroscopy_config(app_config=configuration, camera_name=camera)


def main(argv: list[str] | None = None) -> int:
    """Fit one grating distance to several stars, and save it if asked.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; default is the process's own.

    Returns
    -------
    exit_code : `int`
        0 on success, 1 when no distance can be given or saved.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--target", nargs="+", help="Star targets, as NAME or NAME:TYPE, such as Vega:A0V.")
    parser.add_argument("--camera", help="The camera. Default: that of the default configuration.")
    parser.add_argument("--search", nargs=2, type=float, metavar=("FROM_MM", "TO_MM"))
    parser.add_argument("--save", action="store_true", help="Write the distance to the settings.")
    arguments = parser.parse_args(argv)
    configure_logging("calibrate_grating_distance", level=logging.WARNING, log_dir="")

    astrometrics = Astrometrics()
    camera = arguments.camera or astrometrics.config.get_primary_camera_name()
    config = _camera_config(astrometrics.config, camera)
    stored = config.grating_distance_mm
    low, high = arguments.search or (stored - SEARCH_HALF_WIDTH_MM, stored + SEARCH_HALF_WIDTH_MM)
    grid = np.arange(low, high + STEP_MM / 2, STEP_MM)
    profile = resolve_camera_profile(camera, astrometrics.config).quantum_efficiency
    quantum_efficiency = None if profile is None else curve_from_profile_record(profile)
    response = load_instrument_response(camera)

    names = arguments.target or [target.id for target in astrometrics.targets.query().items]
    curves = []
    for name, _, given_type in (entry.partition(":") for entry in names):
        target = astrometrics.targets.get(name)
        stack = None if target is None else newest_stack_path(target, spectral=True)
        spectral_type = given_type or (_typed_star_type(astrometrics, target) if stack else None)
        reference = nearest_reference_type(spectral_type) if spectral_type else None
        reason = None
        if not stack:
            reason = "no spectrum stack"
        elif analyzed_camera_name(stack) not in (camera, None):
            reason = "another camera"
        elif not reference:
            reason = "no star type known (give NAME:TYPE)"
        else:
            try:
                distances_px, counts = read_trail(astrometrics, stack, config)
                explained = explained_by_distance(
                    distances_px, counts, reference, config, grid, quantum_efficiency, response
                )
            except (AstrometricsError, OSError, ValueError) as error:
                reason = str(error)
            else:
                needed = float(resolve(shift_fit.WELL_MEASURED_MINIMUM_EXPLAINED_SIGNAL).value)
                if explained.max() < needed:
                    reason = f"the lines do not match (explains {explained.max():.0%})"
                else:
                    curves.append(explained)
                    print(
                        f"{name:<20}{reference:<6}own best {grid[explained.argmax()]:.2f} mm, "
                        f"explains {explained.max():.0%}"
                    )
        # Without --target most targets are not typed stars; do not list them.
        if reason and arguments.target:
            print(f"{name}: left out, {reason}.")

    if len(curves) < MINIMUM_STARS:
        print(f"Only {len(curves)} usable star(s); at least {MINIMUM_STARS} are needed. No distance given.")
        return 1

    together = np.mean(curves, axis=0)
    best = float(grid[together.argmax()])
    spread = float(np.std([grid[curve.argmax()] for curve in curves], ddof=1))
    error = spread / np.sqrt(len(curves))
    at_edge = together.argmax() in (0, grid.size - 1)
    agrees = abs(best - stored) <= 2.0 * max(error, STEP_MM)
    print(
        f"All {len(curves)} stars together: {best:.2f} mm, uncertainty {error:.2f} mm (scatter between stars only)."
    )
    print(f"Spread between the stars: {spread:.2f} mm. Stored value: {stored:.2f} mm.")
    print("This agrees with the stored value." if agrees else "This differs from the stored value.")
    if at_edge:
        print("The best value is at the edge of the search range; widen it with --search.")

    if not arguments.save:
        print("Nothing was changed. Run again with --save to store the new value.")
        return 0
    if at_edge or spread > MAXIMUM_SPREAD_MM:
        print(f"Not saved: the stars must agree to {MAXIMUM_SPREAD_MM} mm, inside the search range.")
        return 1
    settings = {"grating_distance_mm": f"{best:.2f}"}
    # Where the spectrum starts follows from the distance.
    if config.dispersion_start_px is not None:
        start = calculate_pixel_offset(
            wavelength_nm=config.extraction_start_wavelength_nm,
            grating_distance_mm=best,
            lines_per_mm=config.grating_lines_per_mm,
            pixel_size_um=config.camera.pixel_size_um,
        )
        settings["dispersion_start_px"] = f"{start:.1f}"
    backup = backup_config_file(astrometrics.config)
    astrometrics.config.update_config({f"Observatory.Camera.{camera}": settings})
    print(f"Saved {settings}." + (f" The old settings are in {backup}." if backup else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
