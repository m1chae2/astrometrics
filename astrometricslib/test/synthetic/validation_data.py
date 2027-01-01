r"""Purpose: Write the data of the validation notebook.

Description: The notebook shows how the gold field's starlight is made, what
the air and camera do to it, and what the pipeline gives back. This program
writes everything it shows, from the same generator and truth table as the
tests, so there is no second copy of either::

    python -m astrometricslib.test.synthetic.validation_data FOLDER

All of it happens in the sandbox of `gold_sandbox`, which can write only
``FOLDER/run``: first the full pipeline run (noise seed 0), then the files
drawn from the generator alone.

Files, in ``FOLDER/run/notebook``:

* ``inputs.ecsv``: each tested star's spectrum as put in, and as it should
  come back (air bands and camera blur added).
* ``stars.ecsv``: the truth of the tested and cluster stars.
* ``numbers.ecsv``, ``checks.ecsv``: every number used, and the checks of the
  generator's equations.
* ``story.npz``: each followed star's starlight, what the air and camera add,
  and what the camera records.
* ``extras.json``: worked numbers that a run does not store.
* ``cutouts.npz``: each tested star's trail in the run's spectral stack.
"""

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.stats import sigma_clipped_stats
from astropy.table import Table
from scipy.ndimage import gaussian_filter, map_coordinates

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import (
    DETECTED_SIGNIFICANCE,
    ripple_noise_significance,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    MINIMUM_CONTROL_POSITIONS,
    center_search_tolerance_angstrom,
    control_dips,
)
from astrometricslib.test.synthetic.detector import CameraModel
from astrometricslib.test.synthetic.equation_checks import equation_checks
from astrometricslib.test.synthetic.gold_field import (
    GOLD,
    SPECTRAL_FRAMES,
    blur_like_camera,
    expected_electrons,
    frame_time,
    frame_wcs,
    gold_numbers,
    input_spectrum,
    read_gold_truth,
    response_departure,
    star_positions,
)
from astrometricslib.test.synthetic.gold_sandbox import run_in_sandbox
from astrometricslib.test.synthetic.line_fit import scaled_to_visual
from astrometricslib.test.synthetic.spectral_frame import grating_offset_px, grating_wavelength_a
from astrometricslib.test.synthetic.stellar_models import instrument_throughput, telluric_transmission

__all__ = [
    "STORY_ROLES",
    "TESTED_ROLES",
    "main",
    "story_arrays",
    "trail_cutout",
    "write_notebook_data",
    "zero_order",
]

TESTED_ROLES = ("a_planck", "a_star", "emission", "g_star", "k_star", "variable")
# The stars whose story is drawn, in the order shown.
STORY_ROLES = ("emission", "a_star", "a_planck", "k_star")
# The wavelengths the pictures of a trail cover, and their half width.
_CUTOUT_SPAN_A = (4000.0, 8000.0)
_CUTOUT_HALF_PX = 14
# The light of a trail is summed this far either side of its middle, and the
# sky is taken from this far out.
_APERTURE_HALF_PX = 8
_SKY_FROM_PX = 10


def zero_order(image: np.ndarray, x: float, y: float, reach: int = 12) -> tuple[float, float]:
    """Find a star's undispersed image near the place it should be.

    The stacking program may align on any of the frames, which were dithered
    by up to 8 pixels, so the place is read from the picture itself.

    Parameters
    ----------
    image : `numpy.ndarray`
        A sky-subtracted frame or stack.
    x, y : `float`
        Where the star is expected, in pixels.
    reach : `int`, optional
        How far to search, in pixels.

    Returns
    -------
    x, y : `float`
        The middle of the light around the brightest point found.
    """
    left, top = max(0, round(x) - reach), max(0, round(y) - reach)
    window = image[top : round(y) + reach + 1, left : round(x) + reach + 1]
    row, column = np.unravel_index(np.argmax(gaussian_filter(window, 1.0)), window.shape)
    first_row, first_column = max(0, row - 3), max(0, column - 3)
    near = window[first_row : row + 4, first_column : column + 4].clip(min=0.0)
    rows, columns = np.indices(near.shape)
    return (
        float(left + first_column + np.sum(columns * near) / near.sum()),
        float(top + first_row + np.sum(rows * near) / near.sum()),
    )


def trail_cutout(image: np.ndarray, x: float, y: float, tilt_deg: float) -> tuple[np.ndarray, np.ndarray]:
    """Straighten one spectrum trail so that wavelength runs left to right.

    Parameters
    ----------
    image : `numpy.ndarray`
        A frame or stack.
    x, y : `float`
        The star's undispersed image, in pixels of `image`.
    tilt_deg : `float`
        The trail's tilt from the columns.

    Returns
    -------
    wavelength_a : `numpy.ndarray`
        The wavelength of each column of the cut-out.
    cutout : `numpy.ndarray`
        ``(rows across, samples along)``, read between pixels.
    """
    offsets = np.arange(grating_offset_px(_CUTOUT_SPAN_A[0]), grating_offset_px(_CUTOUT_SPAN_A[1]))
    tilt = np.radians(tilt_deg)
    across = np.arange(-_CUTOUT_HALF_PX, _CUTOUT_HALF_PX + 1)[:, np.newaxis]
    rows = np.broadcast_to(y + offsets * np.cos(tilt), (across.size, offsets.size))
    columns = x - offsets * np.sin(tilt) + across
    cutout = map_coordinates(image, [rows, columns], order=1, mode="nearest")
    return grating_wavelength_a(offsets), cutout


def _inputs(truth: Table) -> Table:
    """Give each tested star's spectrum as put in and as expected back.

    Returns
    -------
    spectra : `astropy.table.Table`
        ``wavelength`` and, for each tested star, ``<id>_put`` and
        ``<id>_back``, both 1 near 5500 A.
    """
    wavelength = np.arange(3900.0, 8301.0, 2.0)
    spectra = Table({"wavelength": wavelength})
    for row in truth[np.isin(truth["role"], TESTED_ROLES)]:
        put = input_spectrum(row, wavelength)
        back = blur_like_camera(wavelength, put * telluric_transmission(wavelength))
        spectra[f"{row['source_id']}_put"] = put
        spectra[f"{row['source_id']}_back"] = back * scaled_to_visual(wavelength, back)
    return spectra


def _cutouts(truth: Table, run: Path, folder: Path) -> None:
    """Cut each tested star's trail out of the run's spectral stack."""
    results = json.loads((run / "results_00.json").read_text(encoding="utf-8"))
    with fits.open(results["spectral_stack"], memmap=False) as handle:
        stack = handle[0].data.astype(float)
    if stack.max() <= 1.5:
        stack = stack * 65535.0
    _, sky, _ = sigma_clipped_stats(stack, sigma=3.0)
    # Where each star is in the first spectral frame, to search from.
    x, y = star_positions(truth, frame_wcs("Spectroscopy", 0), frame_time("Spectroscopy", 0))
    arrays = {}
    for number in np.flatnonzero(np.isin(truth["role"], TESTED_ROLES)):
        place = zero_order(stack - sky, float(x[number]), float(y[number]))
        wavelength, image = trail_cutout(stack - sky, *place, GOLD.trail_angle_deg)
        arrays[f"{truth['source_id'][number]}"] = image.astype(np.float32)
        arrays["wavelength"] = wavelength
    np.savez_compressed(folder / "cutouts.npz", **arrays)


def _extract(cutout: np.ndarray) -> np.ndarray:
    """Sum a straightened trail across, less the sky beside it.

    Returns
    -------
    signal : `numpy.ndarray`
        One value per pixel along the trail.
    """
    across = np.abs(np.arange(-_CUTOUT_HALF_PX, _CUTOUT_HALF_PX + 1))
    sky = np.median(cutout[(across >= _SKY_FROM_PX)], axis=0)
    return np.sum(cutout[across <= _APERTURE_HALF_PX] - sky, axis=0)


def _sensitivity(wavelength: np.ndarray) -> np.ndarray:
    """Give what the air and camera pass at each wavelength, 1 at 5500 A.

    Returns
    -------
    share : `numpy.ndarray`
        The air's bands times the camera's sensitivity and the deliberate
        departure from the stored curve, before any blur.
    """

    def raw(w: np.ndarray) -> np.ndarray:
        """Give the share at any wavelength.

        Returns
        -------
        share : `numpy.ndarray`
            The share.
        """
        return (
            telluric_transmission(w)
            * instrument_throughput(w)
            * response_departure(w, GOLD.response_departure)
        )

    return raw(wavelength) / raw(np.array([5500.0]))[0]


def _model_cutouts(
    truth: Table, rows: list[int], only: int | None, camera: CameraModel
) -> dict[int, np.ndarray]:
    """Cut some stars' noiseless trails out of the model, frames averaged.

    Parameters
    ----------
    truth : `astropy.table.Table`
        The truth table.
    rows : `list` [`int`]
        The stars to cut out.
    only : `int` or `None`
        Draw only this star's light; `None` draws every star.
    camera : `CameraModel`
        The camera.

    Returns
    -------
    cutouts : `dict` [`int`, `numpy.ndarray`]
        The mean cut-out of each star, in ADU, without vignetting.
    """
    quiet = replace(GOLD, scintillation=False, calibration_flaws=False)
    drawn = truth if only is None else truth[only : only + 1]
    totals: dict[int, np.ndarray] = {}
    for index in range(SPECTRAL_FRAMES):
        model = expected_electrons(drawn, "Spectroscopy", index, setup=quiet, camera=camera, blemishes=False)
        model = model / camera.gain_e_per_adu
        x, y = star_positions(truth, frame_wcs("Spectroscopy", index), frame_time("Spectroscopy", index))
        for row in rows:
            _, cut = trail_cutout(model, float(x[row]), float(y[row]), GOLD.trail_angle_deg)
            totals[row] = totals.get(row, 0.0) + cut / SPECTRAL_FRAMES
    return totals


def story_arrays(truth: Table, roles: tuple[str, ...], stack_path: Path) -> dict[str, np.ndarray]:
    """Give the pieces of each star's story, from starlight to recorded counts.

    All counts are ADU per pixel along the trail, summed across it, for the
    stack of the spectral frames as the pipeline gets it. The noiseless model
    is the generator's own expected light of the same frames. It is split so
    that, point by point::

        recorded = ideal + sensitivity_air + blur + neighbors + stack_scale
                   + random

    ``stack_scale`` is one factor the stacking applies to all starlight,
    measured on other cluster stars.

    Parameters
    ----------
    truth : `astropy.table.Table`
        The truth table.
    roles : `tuple` [`str`, ...]
        The stars, by role; the first star of each role.
    stack_path : `pathlib.Path`
        The run's calibrated spectral stack.

    Returns
    -------
    arrays : `dict` [`str`, `numpy.ndarray`]
        Per role: ``wavelength``, ``ideal_px``, ``sensitivity_air``,
        ``blur``, ``neighbors``, ``stack_scale``, ``recorded``, ``random`` on
        the trail's pixels, and ``fine``, ``ideal``,
        ``blurred``, ``sensitivity`` on a fine wavelength grid; plus
        ``calibration_factor`` and ``scale_factor``.
    """
    camera = CameraModel.from_settings_template()
    chosen = {role: int(np.flatnonzero(truth["role"] == role)[0]) for role in roles}
    with fits.open(stack_path, memmap=False) as handle:
        stack = handle[0].data.astype(float)
    if stack.max() <= 1.5:
        stack = stack * 65535.0
    _, stack_sky, _ = sigma_clipped_stats(stack, sigma=3.0)
    exposure = GOLD.spectral_exposure_s
    # What calibration leaves of the light: the sky, the same everywhere,
    # shows it.
    factor = float(stack_sky / (GOLD.spectral_sky_adu_s * exposure))
    x, y = star_positions(truth, frame_wcs("Spectroscopy", 0), frame_time("Spectroscopy", 0))
    cluster = [int(n) for n in np.flatnonzero(truth["role"] == "cluster")]
    inside = [n for n in cluster if 40 < x[n] < GOLD.shape[1] - 40 and 0 < y[n] < GOLD.shape[0] - 800]
    others = sorted(inside, key=lambda n: float(truth["g_mag"][n]))[:8]
    every = _model_cutouts(truth, [*chosen.values(), *others], None, camera)

    def recorded_of(row: int) -> tuple[np.ndarray, np.ndarray]:
        """Cut one star's trail out of the stack and sum it across.

        Returns
        -------
        wavelength, signal : `numpy.ndarray`
            Per pixel along the trail.
        """
        place = zero_order(stack - stack_sky, float(x[row]), float(y[row]))
        wavelength, cut = trail_cutout(stack, *place, GOLD.trail_angle_deg)
        return wavelength, _extract(cut)

    ratios = []
    for row in others:
        wavelength, signal = recorded_of(row)
        use = (wavelength > 5000) & (wavelength < 6500)
        ratios.append(np.sum(signal[use]) / np.sum(factor * _extract(every[row])[use]))
    scale = float(np.median(ratios))

    fine = np.arange(3900.0, 8201.0, 2.0)
    arrays: dict[str, np.ndarray] = {"calibration_factor": np.array(factor), "scale_factor": np.array(scale)}
    for role, number in chosen.items():
        alone = factor * _extract(_model_cutouts(truth, [number], number, camera)[number])
        together = factor * _extract(every[number])
        wavelength, recorded = recorded_of(number)
        ideal = input_spectrum(truth[number], fine)
        ideal_px = np.interp(wavelength, fine, ideal)
        # The ideal light on the same scale: equal to the star alone near
        # 5500 A, where the air takes no band.
        near = (wavelength > 5400) & (wavelength < 5600)
        level = float(np.sum(alone[near]) / np.sum(ideal_px[near] * _sensitivity(wavelength[near])))
        ideal_px = level * ideal_px
        passed = ideal_px * _sensitivity(wavelength)
        arrays.update({
            f"{role}_wavelength": wavelength,
            f"{role}_ideal_px": ideal_px,
            f"{role}_sensitivity_air": passed - ideal_px,
            f"{role}_blur": alone - passed,
            f"{role}_neighbors": together - alone,
            f"{role}_stack_scale": (scale - 1.0) * together,
            f"{role}_recorded": recorded,
            f"{role}_random": recorded - scale * together,
            f"{role}_fine": fine,
            f"{role}_ideal": level * ideal,
            f"{role}_blurred": level * blur_like_camera(fine, ideal),
            f"{role}_sensitivity": _sensitivity(fine),
        })
    return arrays


def _worked_extras(truth: Table, results: dict) -> dict[str, float]:
    """Rebuild two worked examples' numbers that a run does not store.

    The line score's ripple and nearby depths are found again from the stored
    spectrum with the pipeline's own functions. The pipeline uses the blur it
    measured on that spectrum, which is not stored; its fixed fallback stands
    in, so these numbers are close to the run's, not identical.

    Parameters
    ----------
    truth : `astropy.table.Table`
        The truth table.
    results : `dict`
        The run's results.

    Returns
    -------
    extras : `dict` [`str`, `float`]
        The emission star's H-beta score and its parts, and the stored
        instrument response at H-beta over that at 5500 angstroms.
    """
    saved = {star["id"]: star for star in results["stars"]}
    row = truth[truth["role"] == "emission"][0]
    spectrum = saved[results["tested"][f"emission {row['source_id']}"]]["spectrum"]
    wavelength, flux = (np.asarray(spectrum[name], float) for name in ("wavelength", "flux"))
    keep = np.isfinite(flux)
    wavelength, flux = wavelength[keep], flux[keep]
    beta = next(f for f in spectrum["features"] if "H-beta" in f["name"])
    element = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    tolerance = center_search_tolerance_angstrom(wavelength, None)
    controls = control_dips(wavelength, flux, 25.0, element, tolerance)
    noise = (beta["depth_upper"] - beta["depth_lower"]) / 2.0
    score, ripple = ripple_noise_significance(
        beta["depth"], noise, beta["measured_wavelength"], controls, resolve(MINIMUM_CONTROL_POSITIONS).value
    )
    # The camera's quantum efficiency times the stored response, which the
    # pipeline divides out.
    at_beta, at_green = instrument_throughput(np.array([4861.0, 5500.0]))
    with fits.open(results["spectral_stack"], memmap=False) as handle:
        stack = handle[0].data.astype(float)
    if stack.max() <= 1.5:
        stack = stack * 65535.0
    _, stack_sky, _ = sigma_clipped_stats(stack, sigma=3.0)
    return {
        "depth": float(beta["depth"]),
        "depth_noise": float(noise),
        "ripple": float(ripple),
        "nearby_depth": float(beta["depth"] - score * np.hypot(ripple, noise)),
        "score": float(score),
        "score_limit": float(resolve(DETECTED_SIGNIFICANCE).value),
        "response_ratio": float(at_beta / at_green),
        "stack_sky": float(stack_sky),
    }


def write_notebook_data(run: Path) -> None:
    """Write every file the notebook reads beside a full run's results.

    This runs inside the sandboxed process of `gold_child`, after its full
    run.

    Parameters
    ----------
    run : `pathlib.Path`
        The run folder.
    """
    data = run / "notebook"
    data.mkdir(parents=True, exist_ok=True)
    truth = read_gold_truth()
    _inputs(truth).write(data / "inputs.ecsv", format="ascii.ecsv", overwrite=True)
    truth[truth["role"] != "field"].write(data / "stars.ecsv", format="ascii.ecsv", overwrite=True)
    gold_numbers().write(data / "numbers.ecsv", format="ascii.ecsv", overwrite=True)
    equation_checks().write(data / "checks.ecsv", format="ascii.ecsv", overwrite=True)
    _cutouts(truth, run, data)
    results = json.loads((run / "results_00.json").read_text(encoding="utf-8"))
    story = story_arrays(truth, STORY_ROLES, Path(results["spectral_stack"]))
    np.savez_compressed(data / "story.npz", **story)
    extras = _worked_extras(truth, results)
    (data / "extras.json").write_text(json.dumps(extras), encoding="utf-8")


def main(folder: Path) -> None:
    """Make the notebook's data in a fresh sandboxed run.

    Parameters
    ----------
    folder : `pathlib.Path`
        A folder under the home folder.

    Raises
    ------
    RuntimeError
        If the run failed.
    """
    run = Path(folder).resolve() / "run"
    completed = run_in_sandbox(run, ["notebook"])
    if completed.returncode:
        raise RuntimeError(f"The run failed:\n{completed.stderr[-4000:]}")
    sys.stdout.write(f"Notebook data written to {run / 'notebook'}\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
