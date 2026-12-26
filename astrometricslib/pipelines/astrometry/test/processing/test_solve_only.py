"""Purpose: Tests that the solve-only path finds the WCS and asks no catalog.

Description: The stack noise step needs only the sky coordinates of a stack
(its WCS, the map from pixels to the sky). Running the whole astrometry
pipeline for them waited minutes on Gaia and SIMBAD time-outs on 2026-11-04.
`StarIdentifier.process_image(solve_only=True)` and
`AstrometryPipeline.solve_wcs` stop after the plate solver answers. These
tests use a fake solver and make every catalog, Gaia match and
cache-seeding step fail the test if it is reached, so no network is needed.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.interfaces import plate_solve_driver
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.pipelines.astrometry.pipeline import AstrometryPipeline
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier, solve_image
from astrometricslib.pipelines.astrometry.test.processing.test_plate_solve_fit_statistics import (
    FIELD_DEC_DEG,
    FIELD_RA_DEG,
    FakeSolver,
    make_wcs_header,
)
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad
from astrometricslib.utilities.exceptions import PlateSolveFailedError


def _fail_if_called(*arguments: Any, **keywords: Any) -> None:
    """Fail the test: a step that asks a catalog was reached.

    Parameters
    ----------
    *arguments
        Ignored.
    **keywords
        Ignored.

    Raises
    ------
    AssertionError
        Always.
    """
    raise AssertionError("the solve-only path must not reach this step")


def _forbid_catalog_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every Gaia match, naming, query and seeding step fail if called.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to replace the steps.
    """
    for name in (
        "_measure_wcs_against_gaia",
        "identify_stars_with_wcs",
        "_prepare_field_gaia_stars",
        "_query_simbad_region",
    ):
        monkeypatch.setattr(StarIdentifier, name, _fail_if_called)
    for module, name in (
        ("gaia_field_matching", "make_gaia_tile_fetcher"),
        ("gaia_field_matching", "load_field_gaia_stars"),
        ("plate_solution_steps", "load_field_gaia_stars"),
    ):
        monkeypatch.setattr(
            f"astrometricslib.pipelines.astrometry.processing.{module}.{name}", _fail_if_called
        )
    for name in ("_build_extended_source_hint", "check_extended_source"):
        monkeypatch.setattr(AstrometryPipeline, name, _fail_if_called)


def _identifier(answer: fits.Header | None) -> StarIdentifier:
    """Build an identifier with ten fake detections and a fake solver.

    Parameters
    ----------
    answer : `astropy.io.fits.Header` or `None`
        What the fake solver returns.

    Returns
    -------
    identifier : `StarIdentifier`
        The identifier, ready to run.
    """
    config = MagicMock()
    config.get_maximum_identified_stars.return_value = None
    config.get_value.return_value = None
    config.get_focal_length_mm.side_effect = ValueError("no focal length configured")
    identifier = StarIdentifier(
        config=config, drivers=Drivers(plate_solve=FakeSolver(answer), simbad=FakeSimbad())
    )
    sources = [{"x_centroid": 10.0 + 8 * i, "y_centroid": 10.0 + 8 * i, "flux": 100.0 - i} for i in range(10)]
    # No background-subtracted image: the point-source test is skipped.
    identifier.detector = MagicMock(last_background_subtracted=None, last_background_noise=None)
    identifier.detector.detect.return_value = sources
    identifier.detector.deduplicate.return_value = sources
    return identifier


def test_solve_only_returns_the_solvers_solution_and_asks_no_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`solve_only` returns the solver's WCS and keeps its fit numbers."""
    _forbid_catalog_work(monkeypatch)
    header = plate_solve_driver.PlateSolveHeader.from_header(
        make_wcs_header(), fit_residual_rms_arcsec=0.8, matched_star_count=31
    )
    identifier = _identifier(header)

    _, wcs, _ = identifier.process_image(np.zeros((100, 100)), solve_only=True)

    assert wcs is not None
    assert wcs.wcs.crval[0] == pytest.approx(FIELD_RA_DEG)
    assert wcs.wcs.crval[1] == pytest.approx(FIELD_DEC_DEG)
    assert identifier.plate_solve_fit_residual_rms_arcsec == pytest.approx(0.8)
    assert identifier.astrometry_flags == []


def test_solve_only_with_an_unsolved_field_still_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """A solver with no answer fails as in the full process."""
    _forbid_catalog_work(monkeypatch)
    identifier = _identifier(None)

    with pytest.raises(PlateSolveFailedError):
        identifier.process_image(np.zeros((100, 100)), solve_only=True)


def test_an_unsolved_field_raises_with_the_solvers_own_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """The error carries the reason the solver kept, so the job shows it."""
    _forbid_catalog_work(monkeypatch)
    identifier = _identifier(None)
    identifier.solver.last_failure_reason = "Plate solving failed: no match over the search radius"

    with pytest.raises(PlateSolveFailedError, match="no match over the search radius"):
        identifier.process_image(np.zeros((100, 100)), solve_only=True)


def test_the_pipeline_solve_wcs_skips_the_gaia_match_and_naming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`AstrometryPipeline.solve_wcs` reads a file and returns only the WCS."""
    _forbid_catalog_work(monkeypatch)
    path = tmp_path / "stack.fits"
    fits.PrimaryHDU(np.zeros((100, 100), dtype=np.float32)).writeto(path)
    config = MagicMock()
    config.get_maximum_identified_stars.return_value = None
    config.get_value.return_value = None
    config.get_focal_length_mm.side_effect = ValueError("no focal length configured")
    pipeline = AstrometryPipeline(
        app_config=config, drivers=Drivers(plate_solve=FakeSolver(make_wcs_header()), simbad=FakeSimbad())
    )
    identifier = _identifier(make_wcs_header())
    pipeline.star_identifier.detector = identifier.detector

    wcs = pipeline.solve_wcs(str(path))

    assert wcs is not None
    assert wcs.wcs.crval[0] == pytest.approx(FIELD_RA_DEG)


def test_a_position_only_solve_of_a_full_header_looks_for_no_star(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The solver reads the file, so finding stars first only costs time."""
    path = str(tmp_path / "frame.fits")
    header = fits.Header({
        "RA": 150.0,
        "DEC": 30.0,
        "FOCALLEN": 405.0,
        "XPIXSZ": 3.76,
        "INSTRUME": "ZWO ASI533MM Pro",
    })
    fits.writeto(path, np.zeros((100, 100), dtype=np.uint16), header)
    solved = fits.Header({
        "NAXIS": 2,
        "NAXIS1": 100,
        "NAXIS2": 100,
        "CTYPE1": "RA---TAN",
        "CTYPE2": "DEC--TAN",
        "CRVAL1": 150.0,
        "CRVAL2": 30.0,
        "CRPIX1": 50.5,
        "CRPIX2": 50.5,
        "CDELT1": -0.0005,
        "CDELT2": 0.0005,
    })
    asked: list[dict] = []

    class Solver:
        """A plate solver that answers at once."""

        last_failure_reason = None

        def solve(self, **arguments: object) -> fits.Header:
            """Record the call and give the solution.

            Returns
            -------
            header : `astropy.io.fits.Header`
                The sky map.
            """
            asked.append(arguments)
            return solved

    def refuse(*_args: object, **_kwargs: object) -> None:
        pytest.fail("stars were looked for")

    monkeypatch.setattr(StarIdentifier, "detect_stars", refuse)
    drivers = SimpleNamespace(plate_solve_or_default=lambda _key: Solver(), simbad_or_default=MagicMock)

    solution = solve_image(path, config=AppConfiguration(), drivers=drivers)

    assert (solution.ra_deg, solution.dec_deg) == pytest.approx((150.0, 30.0), abs=0.01)
    assert asked[0]["image_path"] == path


@pytest.mark.parametrize("stars", [0, 50])
def test_a_failed_solve_of_a_file_keeps_the_two_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stars: int
) -> None:
    """Too few stars give `None`; a pattern that cannot be matched raises."""
    path = str(tmp_path / "frame.fits")
    header = fits.Header({"RA": 150.0, "DEC": 30.0, "FOCALLEN": 405.0, "XPIXSZ": 3.76})
    fits.writeto(path, np.zeros((100, 100), dtype=np.uint16), header)

    def found(_self: StarIdentifier, _path: str, **_kwargs: object) -> tuple:
        """Stand in for the path that looks for the stars.

        Returns
        -------
        result : `tuple`
            No sky map for a frame with no stars.

        Raises
        ------
        PlateSolveFailedError
            For a frame with stars, as a pattern that cannot be matched.
        """
        if stars < 4:
            return [], None, None
        raise PlateSolveFailedError("Plate solving failed: no match.")

    monkeypatch.setattr(StarIdentifier, "process_image", found)
    solver = SimpleNamespace(solve=lambda **_: None, last_failure_reason=None)
    drivers = SimpleNamespace(plate_solve_or_default=lambda _key: solver, simbad_or_default=MagicMock)

    if stars < 4:
        assert solve_image(path, config=AppConfiguration(), drivers=drivers) is None
    else:
        with pytest.raises(PlateSolveFailedError):
            solve_image(path, config=AppConfiguration(), drivers=drivers)
