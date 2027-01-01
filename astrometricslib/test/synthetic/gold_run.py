"""Purpose: Run the real pipelines on the gold field through public calls.

Description: It is our real pipeline with all of its tools. We only know what
the inputs are, so we can judge the outputs. The inputs come from physical
equations, not from pictures we have taken.

So the runs use the public calls, Siril, the plate solver, the star naming,
the photometry and the spectroscopy, with the settings a new user has. What
differs from a user's run, and why:

* StarNet2 is not set up: its license forbids using it to test other
  software. It changes only preview pictures.
* GraXpert and Cosmic Clarity are not set up, as in a new user's settings.
  They change only preview pictures.
* Nothing leaves the computer. The Gaia stars of the field come from the
  truth table's Gaia columns, stored in the run's own catalog cache; SIMBAD
  and the variable star index have no stored answers. No temperature, line or
  brightness change is in anything the pipelines are told.

The observing site is made up (the open Atlantic Ocean), and the frames hold
the matching bending of the colors by the air, so that correction runs too.

These functions run inside the sandboxed process of `gold_child`; they do not
choose the folders.
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from astrometricslib import AppConfiguration, Astrometrics, FilterType, Stack, Target
from astrometricslib._internal.drivers.catalog_store import record_tile_fetch
from astrometricslib._internal.drivers.sky_tiles import tile_of_source_id, tiles_for_cone
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.processing_results import RunResult
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    load_line_spread_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    _feature_equivalent_width,
)
from astrometricslib.test.synthetic.gold_field import (
    GOLD,
    blur_like_camera,
    frame_time,
    input_spectrum,
    response_departure,
)
from astrometricslib.test.synthetic.line_fit import fit_line, scaled_to_visual
from astrometricslib.test.synthetic.stellar_models import BALMER_LINES_A, telluric_transmission
from astrometricslib.utilities.gaia_record_ids import gaia_record_id

__all__ = [
    "CATALOG_COLUMNS",
    "GoldRun",
    "line_table",
    "pipeline_widths_without_noise",
    "run_counts",
    "run_gold_pipelines",
    "run_spectra",
    "store_gold_catalog",
    "tested_spectra",
    "tested_stars",
]

# The only columns of the truth table the pipelines are ever told: what Gaia
# publishes about these stars.
CATALOG_COLUMNS = ("source_id", "ra", "dec", "pmra", "pmdec", "g_mag", "gaia_ag", "gaia_ebpminrp")
_GAIA_TILE_LEVEL = 7


def store_gold_catalog(truth: Table, config: AppConfiguration | None = None) -> int:
    """Store the field's Gaia stars in the run's catalog cache.

    Only `CATALOG_COLUMNS` are read. The tiles around the field are marked
    complete, so that nothing is asked online.

    Parameters
    ----------
    truth : `astropy.table.Table`
        The truth table.
    config : `AppConfiguration`, optional
        The settings of the throwaway library.

    Returns
    -------
    count : `int`
        How many stars were stored.
    """
    catalog = truth[list(CATALOG_COLUMNS)]

    def known(value: Any) -> float | None:
        """Give a catalog value, or `None` where the table has none.

        Returns
        -------
        value : `float` or `None`
            The number.
        """
        return None if np.ma.is_masked(value) or not np.isfinite(value) else float(value)

    rows = [
        (
            str(star["source_id"]),
            float(star["ra"]),
            float(star["dec"]),
            float(star["g_mag"]),
            gaia_record_id(str(star["source_id"])),
            float(star["pmra"]),
            float(star["pmdec"]),
            known(star["gaia_ebpminrp"]),
            known(star["gaia_ag"]),
        )
        for star in catalog
    ]
    of_row = tile_of_source_id(np.asarray(catalog["source_id"]), _GAIA_TILE_LEVEL).tolist()
    around = tiles_for_cone(GOLD.center_ra_deg, GOLD.center_dec_deg, 2.0, _GAIA_TILE_LEVEL)
    for tile in sorted({int(number) for number in around} | set(of_row)):
        here = [row for row, its in zip(rows, of_row, strict=True) if its == tile]
        record_tile_fetch(config, tile, 21.0, here, "gold field truth table")
    return len(rows)


@dataclass
class GoldRun:
    """What one run of the pipelines on the gold field made.

    Attributes
    ----------
    target : `Target`
        The target.
    luminance_stack, spectral_stack : `Stack`
        The two stacks.
    results : `dict` [`str`, `RunResult`]
        The result of each step.
    seconds : `dict` [`str`, `float`]
        How long each step took.
    """

    target: Target
    luminance_stack: Stack
    spectral_stack: Stack
    results: dict[str, RunResult] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)


def _timed(run_seconds: dict[str, float], name: str, step: Any) -> Any:
    """Run a step and note how long it took.

    Returns
    -------
    answer : `Any`
        What the step gave.
    """
    start = time.monotonic()
    answer = step()
    run_seconds[name] = time.monotonic() - start
    return answer


def run_gold_pipelines(
    astrometrics: Astrometrics,
    frames: dict[str, list[Path]],
    calibration: dict[str, list[Path]] | None = None,
) -> GoldRun:
    """Stack, plate solve, measure brightness and spectra, as a user would.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The throwaway library.
    frames : `dict` [`str`, `list` [`pathlib.Path`]]
        The frames `write_gold_field` wrote.
    calibration : `dict` [`str`, `list` [`pathlib.Path`]], optional
        The frames `write_calibration_frames` wrote, added to the library
        before anything is stacked.

    Returns
    -------
    run : `GoldRun`
        The stacks and each step's result.
    """
    seconds: dict[str, float] = {}
    if calibration:
        files = [str(path) for kind in calibration.values() for path in kind]
        _timed(seconds, "adding calibration", lambda: astrometrics.calibration.frames.add(files))
    center = SkyCoord(GOLD.center_ra_deg * u.deg, GOLD.center_dec_deg * u.deg)
    target = astrometrics.targets.create("M 39", sky=center)
    paths = [str(path) for kind in frames.values() for path in kind]
    _timed(seconds, "adding frames", lambda: astrometrics.targets.frames.add(target, paths))
    query = astrometrics.targets.frames.query
    processing = astrometrics.processing
    luminance = query(target, filter=FilterType.L)
    results = {}
    results["luminance stack"] = _timed(
        seconds, "luminance stack", lambda: processing.stacking.run(target, frames=luminance)
    )
    stack = results["luminance stack"].stack
    results["astrometry"] = _timed(seconds, "astrometry", lambda: processing.astrometry.run(stack))
    stack = results["astrometry"].stack
    results["photometry"] = _timed(seconds, "photometry", lambda: processing.photometry.run(stack, luminance))
    results["spectral stack"] = _timed(
        seconds,
        "spectral stack",
        lambda: processing.stacking.run(target, frames=query(target, filter="SPEC")),
    )
    spectral = results["spectral stack"].stack
    results["spectroscopy"] = _timed(seconds, "spectroscopy", lambda: processing.spectroscopy.run(spectral))
    return GoldRun(target, stack, spectral, results, seconds)


def run_spectra(astrometrics: Astrometrics, run: GoldRun, paths: Sequence[Path]) -> GoldRun:
    """Stack another set of spectral frames and read its spectra.

    The frames replace the spectral stack of the same target, as when a user
    stacks another night. The solved Luminance stack is used again.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library of `run`.
    run : `GoldRun`
        An earlier full run.
    paths : `~collections.abc.Sequence` [`pathlib.Path`]
        The new spectral frames.

    Returns
    -------
    repeat : `GoldRun`
        The new stack and results.
    """
    seconds: dict[str, float] = {}
    target = run.target
    names = [Path(path).name for path in paths]
    _timed(seconds, "adding frames", lambda: astrometrics.targets.frames.add(target, [str(p) for p in paths]))
    frames = [
        frame
        for frame in astrometrics.targets.frames.query(target, filter="SPEC")
        if Path(frame.path).name in names
    ]
    stacked = _timed(
        seconds, "spectral stack", lambda: astrometrics.processing.stacking.run(target, frames=frames)
    )
    spectra = _timed(seconds, "spectroscopy", lambda: astrometrics.processing.spectroscopy.run(stacked.stack))
    results = {"spectral stack": stacked, "spectroscopy": spectra}
    return GoldRun(target, run.luminance_stack, stacked.stack, results, seconds)


def tested_stars(run: GoldRun, truth: Table) -> dict[int, Any]:
    """Match the stars the spectroscopy saved with the tested stars.

    Parameters
    ----------
    run : `GoldRun`
        A run.
    truth : `astropy.table.Table`
        The truth table.

    Returns
    -------
    stars : `dict` [`int`, `StellarObject`]
        The row number of each tested star in the truth table and the star the
        pipeline saved there, within 3 arcseconds. A tested star with no
        saved star is left out.
    """
    saved = [star for star in run.results["spectroscopy"].stars if star.sky is not None]
    found = SkyCoord([star.sky.ra for star in saved], [star.sky.dec for star in saved])
    years = frame_time("Luminance", 0).jyear - 2016.0
    matched = {}
    for number, row in enumerate(truth):
        if row["role"] in ("field", "cluster"):
            continue
        declination = row["dec"] + row["pmdec"] * years / 3.6e6
        right_ascension = row["ra"] + row["pmra"] * years / 3.6e6 / np.cos(np.radians(row["dec"]))
        index, separation, _ = SkyCoord(right_ascension * u.deg, declination * u.deg).match_to_catalog_sky(
            found
        )
        if separation < 3.0 * u.arcsec:
            matched[number] = saved[int(index)]
    return matched


def tested_spectra(run: GoldRun, truth: Table) -> dict[str, np.ndarray]:
    """Give the spectra the run saved for the tested stars, to keep or study.

    Parameters
    ----------
    run : `GoldRun`
        A run.
    truth : `astropy.table.Table`
        The truth table.

    Returns
    -------
    arrays : `dict` [`str`, `numpy.ndarray`]
        ``<source id>_wavelength``, ``_flux`` and ``_error`` for each tested
        star with a spectrum; a sample that is not to be used has a blank flux.
    """
    job = run.results["spectroscopy"].job.id
    arrays: dict[str, np.ndarray] = {}
    for number, star in tested_stars(run, truth).items():
        spectrum = next((item for item in star.spectra if item.job_id == job), None)
        if spectrum is None:
            continue
        flux = np.asarray(spectrum.data.flux.value, dtype=float)
        if spectrum.data.mask is not None:
            flux = np.where(spectrum.data.mask, np.nan, flux)
        name = str(truth["source_id"][number])
        arrays[f"{name}_wavelength"] = np.asarray(spectrum.data.spectral_axis.value, dtype=float)
        arrays[f"{name}_flux"] = flux
        arrays[f"{name}_error"] = np.asarray(spectrum.data.uncertainty.array, dtype=float)
    return arrays


def _number(value: Any) -> float:
    """Give a value or quantity as a plain number, blank when there is none.

    Returns
    -------
    number : `float`
        The value, or NaN.
    """
    if value is None:
        return float("nan")
    return float(np.ma.filled(getattr(value, "value", value), np.nan))


def run_counts(run: GoldRun, truth: Table) -> dict[str, Any]:
    """Count the stars and lines a run found, and list the wrong ones.

    Parameters
    ----------
    run : `GoldRun`
        A run.
    truth : `astropy.table.Table`
        The truth table.

    Returns
    -------
    counts : `dict`
        ``spectra``: stars with a spectrum from this run. ``emission``: every
        star and line the pipeline calls a detected bright line.
        ``detected``: for each tested star, the lines it calls detected.
    """
    job = run.results["spectroscopy"].job.id

    def detected(star: Any) -> list[tuple[str, str]]:
        """Give one star's detected lines of this run.

        Returns
        -------
        lines : `list` [`tuple` [`str`, `str`]]
            Each line's name and kind.
        """
        spectrum = next((item for item in star.spectra if item.job_id == job), None)
        if spectrum is None:
            return []
        return [
            (str(line["name"]), str(line["line_type"]))
            for line in spectrum.features
            if str(line["verdict"]) == "detected"
        ]

    saved = run.results["spectroscopy"].stars
    return {
        "spectra": sum(any(item.job_id == job for item in star.spectra) for star in saved),
        "emission": [
            [str(star.id), name] for star in saved for name, kind in detected(star) if kind == "emission"
        ],
        "detected": {
            f"{truth['role'][n]} {truth['source_id'][n]}": [name for name, _ in detected(star)]
            for n, star in tested_stars(run, truth).items()
        },
    }


_CAMERA = "ZWO ASI 533MM Pro"
# Each line with its column of the truth table and the half window the
# pipeline's line table uses, in angstroms.
_LINES = (("H-alpha", "halpha_ew", 25.0), ("H-beta", "hbeta_ew", 25.0), ("H-gamma", "hgamma_ew", 20.0))


def pipeline_widths_without_noise(row: object, wavelength_a: np.ndarray) -> dict[str, float]:
    """Measure the exact blurred light of a made star as the pipeline does.

    This is what the pipeline's own width gives with a perfect picture: the
    star's light with the air's bands and the camera's blur, sampled where the
    pipeline's spectrum has its samples, and no noise. It is less than the
    whole width put in where a line's far wings lie under the strips beside
    it or outside its window.

    Parameters
    ----------
    row : `astropy.table.Row`
        The star.
    wavelength_a : `numpy.ndarray`
        The spectrum's wavelengths, in angstroms.

    Returns
    -------
    widths : `dict` [`str`, `float`]
        The equivalent width of each Balmer line, NaN where the spectrum does
        not reach far enough.
    """
    fine = np.arange(3700.0, 8500.0, 2.0)
    light = input_spectrum(row, fine) * telluric_transmission(fine)
    light = light * response_departure(fine, GOLD.response_departure)
    seen = np.interp(wavelength_a, fine, blur_like_camera(fine, light))
    profile = load_line_spread_profile(_CAMERA)
    element = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    widths = {}
    for line, _, half_window in _LINES:
        found = _feature_equivalent_width(
            wavelength_a,
            seen,
            np.full(wavelength_a.size, 0.001),
            BALMER_LINES_A[line],
            half_window,
            element,
            profile,
        )
        widths[line] = np.nan if found is None else found.equivalent_width_angstrom
    return widths


def line_table(run: GoldRun, truth: Table, seed: int) -> Table:
    """List every tested line: put in, and measured two ways.

    Parameters
    ----------
    run : `GoldRun`
        A run.
    truth : `astropy.table.Table`
        The truth table.
    seed : `int`
        The noise seed of the run's spectral frames.

    Returns
    -------
    lines : `astropy.table.Table`
        One row per tested star and line. ``fit_`` columns come from
        `line_fit.fit_line` on the pipeline's spectrum, ``app_`` columns from
        the pipeline's own line table. ``found_type`` is the class the
        pipeline gave and ``class_probability`` how sure it says it is.
    """
    job = run.results["spectroscopy"].job.id
    names = (
        "seed",
        "role",
        "source_id",
        "line",
        "put_w",
        "exact_w",
        "fit_w",
        "fit_w_err",
        "fit_center",
        "fit_center_err",
        "app_w",
        "app_w_err",
        "app_verdict",
        "found_type",
        "app_center",
        "class_probability",
    )
    rows = []
    for number, star in tested_stars(run, truth).items():
        spectrum = next((item for item in star.spectra if item.job_id == job), None)
        if spectrum is None:
            continue
        row = truth[number]
        wavelength = np.asarray(spectrum.data.spectral_axis.value, dtype=float)
        flux = np.asarray(spectrum.data.flux.value, dtype=float)
        error = np.asarray(spectrum.data.uncertainty.array, dtype=float)
        if spectrum.data.mask is not None:
            flux = np.where(spectrum.data.mask, np.nan, flux)
        scale = scaled_to_visual(wavelength, flux)
        exact = pipeline_widths_without_noise(row, wavelength)
        for line, column, _ in _LINES:
            fit = fit_line(
                wavelength, flux * scale, error * scale, BALMER_LINES_A[line], row["temperature_k"]
            )
            app = next((item for item in spectrum.features if f"({line})" in str(item["name"])), None)
            app_width = np.nan if app is None else float(u.Quantity(app["equivalent_width"], u.AA).value)
            app_error = np.nan if app is None else float(u.Quantity(app["equivalent_width_err"], u.AA).value)
            rows.append((
                seed,
                str(row["role"]),
                int(row["source_id"]),
                line,
                float(row[column]),
                exact[line],
                np.nan if fit is None else fit.equivalent_width_a,
                np.nan if fit is None else fit.equivalent_width_err_a,
                np.nan if fit is None else fit.center_a,
                np.nan if fit is None else fit.center_err_a,
                app_width,
                app_error,
                "" if app is None else str(app["verdict"]),
                spectrum.classification.spectral_type or "",
                _number(None if app is None else app["measured_wavelength"]),
                _number(spectrum.classification.class_probability),
            ))
    return Table(rows=rows, names=names)
