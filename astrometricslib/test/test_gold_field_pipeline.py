r"""Purpose: Run the real pipelines on the gold field and judge the answers.

Description: It is the real pipeline with all of its tools. Only the inputs
are known, so the outputs can be judged. The inputs come from physical
equations, not from pictures taken with a telescope.

One full run (noise seed 0) makes the frames and calibration frames, stacks
them with Siril, plate solves, measures brightness and spectra, in the
sandbox of `gold_sandbox`, which can write only the run's own folder. The
tests share that run. Each tolerance comes from the noise and blur put in,
never from what came out. The run takes about ten minutes, so it runs only
when asked for, and needs Siril and its Gaia catalog::

    ASTROMETRICS_GOLD_RUN=1 pytest \\
        astrometricslib/test/test_gold_field_pipeline.py
"""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from astrometricslib.test.synthetic.detector import CameraModel
from astrometricslib.test.synthetic.gold_field import (
    GOLD,
    LUMINANCE_FRAMES,
    frame_time,
    read_gold_truth,
    variable_delta_mag,
)
from astrometricslib.test.synthetic.gold_sandbox import gaia_catalog_file, run_in_sandbox, sandbox_kind

pytestmark = [pytest.mark.golden, pytest.mark.spawns_processes]

# The tested stars that do not vary.
_CONSTANT_ROLES = ("a_planck", "a_star", "emission", "g_star", "k_star")
# The spectral class letters from hot to cool.
_LETTERS = "OBAFGKM"
_LINE_COLUMNS = {"H-alpha": "halpha_ew", "H-beta": "hbeta_ew", "H-gamma": "hgamma_ew"}


@pytest.fixture(scope="module")
def gold(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """Run the pipelines once on the gold field and read the results.

    Returns
    -------
    gold : `types.SimpleNamespace`
        ``truth``, ``results`` (the run's JSON), ``lines`` (its line table)
        and ``stars`` (the saved stars by id).
    """
    if os.environ.get("ASTROMETRICS_GOLD_RUN") != "1":
        pytest.skip("the full made-up run is long: set ASTROMETRICS_GOLD_RUN=1 to ask for it")
    if sandbox_kind() is None or gaia_catalog_file() is None:
        pytest.skip("needs Siril (Flathub, or siril-cli with bubblewrap) and Siril's Gaia catalog")
    folder = tmp_path_factory.mktemp("gold") / "run"
    if not folder.resolve().is_relative_to(Path.home().resolve()):
        pytest.skip("the run folder must lie under the home folder; set PYTEST_DEBUG_TEMPROOT")
    completed = run_in_sandbox(folder, ["full"], timeout_s=2400)
    assert completed.returncode == 0, completed.stderr[-6000:]
    results = json.loads((folder / "results_00.json").read_text(encoding="utf-8"))
    return SimpleNamespace(
        truth=read_gold_truth(),
        results=results,
        lines=Table.read(folder / "lines_00.ecsv", format="ascii.ecsv"),
        stars={star["id"]: star for star in results["stars"]},
    )


def _tested(gold: SimpleNamespace, roles: tuple[str, ...]) -> list[tuple[object, dict]]:
    """Give each tested star of some roles with its row of the truth table.

    Returns
    -------
    pairs : `list` [`tuple`]
        The truth row and the saved star. A tested star the pipeline did not
        save fails the test.
    """
    pairs = []
    for row in gold.truth[np.isin(gold.truth["role"], roles)]:
        key = f"{row['role']} {row['source_id']}"
        assert key in gold.results["tested"], f"the pipeline saved no star at the place of {key}"
        pairs.append((row, gold.stars[gold.results["tested"][key]]))
    return pairs


def _magnitudes(star: dict) -> np.ndarray:
    """Give a star's instrumental magnitude in every frame.

    Returns
    -------
    magnitudes : `numpy.ndarray`
        From the raw aperture flux.
    """
    flux = np.asarray(star["light_curve"]["flux"], dtype=float)
    return -2.5 * np.log10(flux)


def test_every_step_ran(gold: SimpleNamespace) -> None:
    """Stacking, plate solving, photometry and spectroscopy all ran."""
    for step, (outcome, reason) in gold.results["outcomes"].items():
        assert outcome == "ran", f"{step}: {reason}"


def test_the_stars_are_where_they_were_put(gold: SimpleNamespace) -> None:
    """Each tested star is measured within a quarter pixel of its true place.

    A bright star's center is good to a few hundredths of a pixel; a quarter
    pixel (0.48 arcsec) leaves room for the plate solution.
    """
    years = frame_time("Luminance", 0).jyear - 2016.0
    limit = 0.25 * np.degrees(GOLD.pixel_um * 1e-3 / GOLD.focal_length_mm) * u.deg
    for row, star in _tested(gold, (*_CONSTANT_ROLES, "variable")):
        declination = row["dec"] + row["pmdec"] * years / 3.6e6
        right_ascension = row["ra"] + row["pmra"] * years / 3.6e6 / np.cos(np.radians(row["dec"]))
        true = SkyCoord(right_ascension * u.deg, declination * u.deg)
        measured = SkyCoord(star["ra"] * u.deg, star["dec"] * u.deg)
        assert true.separation(measured) < limit, row["role"]


def test_the_stacked_sky_is_as_noisy_as_the_frames_put_in(gold: SimpleNamespace) -> None:
    """The stack's sky noise is that of its frames, averaged.

    One frame's sky carries the shot noise of the sky and the read noise,
    rounded to steps of 4; the mean of the frames has that over the square root
    of their number. Alignment interpolates between pixels, which smooths the
    noise, and rejection leaves some values out, so from 0.6 to 1.2 times.
    """
    camera = CameraModel.from_settings_template()
    sky_electrons = GOLD.luminance_sky_adu_s * GOLD.luminance_exposure_s * camera.gain_e_per_adu
    frame = np.sqrt(sky_electrons + camera.read_noise_e**2) / camera.gain_e_per_adu
    frame = np.sqrt(frame**2 + camera.step_adu**2 / 12.0)
    expected = frame / np.sqrt(LUMINANCE_FRAMES)
    assert 0.6 < gold.results["luminance_noise_adu"] / expected < 1.2


def test_the_brightness_of_the_constant_stars_follows_the_table(gold: SimpleNamespace) -> None:
    """Instrumental magnitudes match the table's, up to one zero point.

    Each frame carries the twinkling (3.2 percent in 1 s) and the photon
    noise; the median of 24 frames is good to about 0.01 mag. Allowed: four
    times that and 0.02 mag for the aperture's share of a star's light.
    """
    pairs = _tested(gold, _CONSTANT_ROLES)
    differences = np.array([np.median(_magnitudes(star)) - row["g_mag"] for row, star in pairs])
    offsets = differences - np.median(differences)
    noise = 1.25 * 1.0857 * 0.032 / np.sqrt(LUMINANCE_FRAMES)
    assert np.all(np.abs(offsets) < 4 * noise + 0.02), offsets


def test_only_the_variable_star_is_called_variable(gold: SimpleNamespace) -> None:
    """The star that was made to change is found; the constant ones are not.

    With a semi-amplitude of 0.2 mag against 0.035 mag of noise a frame, 24
    frames show it clearly. They cannot show a change much below the noise.
    """
    ((_, variable),) = _tested(gold, ("variable",))
    assert any(entry["brightness_changes"] for entry in variable["variability"])
    for row, star in _tested(gold, _CONSTANT_ROLES):
        assert not any(entry["brightness_changes"] for entry in star["variability"]), row["role"]


def test_the_variable_stars_swing_is_the_one_put_in(gold: SimpleNamespace) -> None:
    """A sine of the true period fits the variable star's brightness.

    The semi-amplitude comes out as 0.2 mag within four times its noise,
    0.035 mag a frame over 24 frames.
    """
    ((row, star),) = _tested(gold, ("variable",))
    magnitudes = _magnitudes(star)
    comparison = np.mean([_magnitudes(other) for _, other in _tested(gold, ("a_planck", "emission"))], axis=0)
    seconds = np.array([
        (frame_time("Luminance", n) - frame_time("Luminance", 0)).to_value(u.s)
        for n in range(magnitudes.size)
    ])
    angle = 2 * np.pi * seconds / row["period"]
    design = np.column_stack([np.ones_like(angle), np.sin(angle), np.cos(angle)])
    _, sine, cosine = np.linalg.lstsq(design, magnitudes - comparison, rcond=None)[0]
    noise = 0.035 * np.sqrt(1.5) * np.sqrt(2 / magnitudes.size)
    assert np.hypot(sine, cosine) == pytest.approx(row["semi_amplitude"], abs=4 * noise)
    # The first frame is off a zero crossing, so the fit has a phase to find.
    assert abs(variable_delta_mag(row, frame_time("Luminance", 0))) > 0.05


def test_the_class_of_each_tested_star(gold: SimpleNamespace) -> None:
    """The stated range holds the class put in, one letter off at most.

    The pipeline claims a range of types, not one letter: for real stars the
    letter is often one off (documentation/pipelines/spectroscopy.md, "How
    accurate it is"). So each star's range must reach the class put in, its
    letter must be that one or a neighbor, and the emission star must be
    marked ``e``. The plain blackbody star is redder than a real A star, so
    it is not judged.
    """
    wanted = {"a_star": "A", "emission": "A", "g_star": "G", "k_star": "K"}
    for row, star in _tested(gold, tuple(wanted)):
        role = str(row["role"])
        result = star["spectrum"]["classification"]
        found = result["spectral_type"] or ""
        assert found, f"{role}: not classed"
        low, high = (_LETTERS.index(end[0]) for end in result["spectral_type_range"])
        put = _LETTERS.index(wanted[role])
        assert low <= put <= high, f"{role}: range {result['spectral_type_range']}"
        assert abs(_LETTERS.index(found[0]) - put) <= 1, f"{role}: {found}"
        assert found.endswith("e") == (role == "emission"), f"{role}: {found}"


def test_the_bright_line_is_found_in_the_one_star_only(gold: SimpleNamespace) -> None:
    """H-alpha emission is detected in the emission star and nowhere else."""
    found = []
    for star in gold.results["stars"]:
        for feature in star.get("spectrum", {}).get("features", []):
            if feature["line_type"] == "emission" and feature["verdict"] == "detected":
                found.append((star["id"], feature["name"]))
    ((_, emission),) = _tested(gold, ("emission",))
    assert found == [(emission["id"], "Hydrogen Balmer series (H-alpha)")], found


@pytest.mark.parametrize("line", ["H-alpha", "H-beta", "H-gamma"])
def test_the_lines_come_back_as_put_in(gold: SimpleNamespace, line: str) -> None:
    """A separate fit finds each line's width and wavelength in the spectra.

    Its error bar comes from the spectrum's own errors. Allowed: four error
    bars, plus 1 A for the deliberate few percent of instrument error, which
    bends the continuum under a line by at most 0.3 percent over 400 A.
    """
    rows = gold.lines[
        (gold.lines["line"] == line) & np.isin(gold.lines["role"], ["a_planck", "a_star", "emission"])
    ]
    assert len(rows) >= 4
    for row in rows:
        allowed = 4 * row["fit_w_err"] + 1.0
        assert row["fit_w"] == pytest.approx(row["put_w"], abs=allowed), (row["role"], row["source_id"])
    centers = {"H-alpha": 6562.9, "H-beta": 4861.4, "H-gamma": 4340.5}
    for row in rows[rows["put_w"] != 0]:
        # Half a pixel for where the star's undispersed image is found.
        assert row["fit_center"] == pytest.approx(centers[line], abs=4 * row["fit_center_err"] + 6.0)


@pytest.mark.parametrize("line", ["H-alpha", "H-beta", "H-gamma"])
def test_the_pipelines_own_line_widths(gold: SimpleNamespace, line: str) -> None:
    """The pipeline's line table gives what a perfect picture would give.

    The reference is its own width function on the exact blurred light, which
    is less than the width put in where far wings fall outside its window.
    Allowed: four of its own error bars, plus 1 A for the instrument error.
    """
    rows = gold.lines[
        (gold.lines["line"] == line) & np.isin(gold.lines["role"], ["a_planck", "a_star", "emission"])
    ]
    for row in rows[np.isfinite(rows["app_w"])]:
        allowed = 4 * row["app_w_err"] + 1.0
        assert row["app_w"] == pytest.approx(row["exact_w"], abs=allowed), (row["role"], row["source_id"])
