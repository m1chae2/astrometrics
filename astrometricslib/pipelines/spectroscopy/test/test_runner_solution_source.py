"""Purpose: Unit tests for the plate solution the spectroscopy adapter reads.

Description: Spectroscopy never starts an astrometry run. It names a
spectral stack's stars with the solution of the target's solved imaging
stack of the same camera and optic, turned back when stacking turned that
stack north-up and then shifted onto the spectral stack, else
with the spectral stack's own solution when astrometry solved that stack, and
with the detections of the same stack.
These tests run `SpectroscopyPipelineAdapter` with the zero-order
search, the placement, the reference stars and the extraction replaced by
stand-ins, and check which solution names the stars, which stack's
detections are read, which sky map the extraction gets for the refraction
correction, and which frame center the reference stars are
chosen around. With no solution at all the adapter refuses; the stage
runner skips the
stage first.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.pipeline_base import PipelineRequest
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.pre_processing import (
    spectral_star_registration,
    zero_order_placement,
)

CAMERA = "ZWO CCD ASI533MM Pro"
IMAGING_CENTER = (279.2414, 38.7530)
SPECTRAL_CENTER = (279.3000, 38.8000)


def _write_stack(path: Path, center: tuple[float, float] | None, *, plate_solved_card: bool = True) -> str:
    """Write a small stack of the test camera and optic.

    Parameters
    ----------
    path : `Path`
        Where to write it.
    center : `tuple` [`float`, `float`] or `None`
        The solved centre, or `None` for a stack with no solution.
    plate_solved_card : `bool`, optional
        Whether to write the "plate solved" card astrometry writes.

    Returns
    -------
    path : `str`
        The file written.
    """
    header = fits.Header()
    header["INSTRUME"] = CAMERA
    header["FOCALLEN"] = 405.0
    if center is not None:
        # The reference pixel is the image centre, so the centre coordinate
        # is exactly CRVAL.
        header["CTYPE1"], header["CTYPE2"] = "RA---TAN", "DEC--TAN"
        header["CRPIX1"], header["CRPIX2"] = 50.0, 50.0
        header["CRVAL1"], header["CRVAL2"] = center
        header["CD1_1"], header["CD1_2"], header["CD2_1"], header["CD2_2"] = -5e-4, 0.0, 0.0, 5e-4
        if plate_solved_card:
            header["PLTSOLVD"] = True
    fits.PrimaryHDU(np.zeros((100, 100), dtype=np.float32), header=header).writeto(path)
    return str(path)


class _Detections:
    """A detection table that says which stack it came from."""

    def __init__(self, stack_path: str | None) -> None:
        """Keep the stack's path."""
        self.stack_path = stack_path

    def __len__(self) -> int:
        """Give the number of detections.

        Returns
        -------
        count : `int`
            One.
        """
        return 1


class _Calls:
    """What the stand-ins were asked to do."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.field_center: tuple[Any, Any] | None = None
        self.solution_calls: list[dict] = []
        self.sky_map_calls = 0
        self.detections_stack_path: str | None = None
        self.process_keywords: dict[str, Any] = {}
        self.dots_give_angle = False


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    """Replace detection, reference stars, naming and extraction.

    Returns
    -------
    calls : `_Calls`
        The record of what was asked.
    """
    recorded = _Calls()

    class _StandInSpectroscopy:
        """Stands in for the extraction."""

        def __init__(self, drivers: Any = None, camera_name: str | None = None) -> None:
            """Take no drivers, and have no camera settings."""
            self.config = None
            self.last_run_records: list = []

        def start_worker_pool(self) -> None:
            """Start no worker processes."""

        def close_worker_pool(self) -> None:
            """Stop no worker processes."""

        def resolve_global_dispersion_angle(self, image: Any, stars: Any) -> bool:
            """Report whether the dots gave an angle, as the test chose.

            Returns
            -------
            adopted : `bool`
                The test's choice.
            """
            return recorded.dots_give_angle

        def process(self, image: Any, placements: Any, **keywords: Any) -> list:
            """Extract nothing, and record the keywords it was given.

            Returns
            -------
            stars : `list`
                Empty.
            """
            recorded.process_keywords = dict(keywords)
            return []

    def identify_via_solution(spectral: list, reference: list, wcs: Any, **kwargs: Any) -> int:
        """Record a naming from a solution.

        Returns
        -------
        matched : `int`
            One named star.
        """
        recorded.solution_calls.append({"wcs": wcs, **kwargs})
        return 1

    def identify_via_sky_map(spectral: list, reference: list) -> tuple[int, None]:
        """Record a geometry match.

        Returns
        -------
        result : `tuple`
            No match and no map.
        """
        recorded.sky_map_calls += 1
        return 0, None

    def reference_stars(
        target: Target, catalog_access: Any, detections: Any, field_center: Any, target_center: Any
    ) -> list:
        """Give one reference star and record the stack read and the center.

        Returns
        -------
        stars : `list`
            One stand-in star.
        """
        recorded.detections_stack_path = detections.stack_path
        recorded.field_center = field_center
        return [SimpleNamespace(star_id="* alf Lyr", right_ascension=0.0, declination=0.0)]

    def stack_entry(target: Target, path: str | None) -> SimpleNamespace:
        """Give a stack entry whose detections name the stack they came from.

        Returns
        -------
        entry : `types.SimpleNamespace`
            An entry with one detection.
        """
        return SimpleNamespace(
            detections=_Detections(path), configuration_id="main", configuration_key="main", filter=""
        )

    monkeypatch.setattr(
        "astrometricslib.pipelines.spectroscopy.pipeline.SpectroscopyPipeline", _StandInSpectroscopy
    )
    monkeypatch.setattr(
        spectral_star_registration, "identify_spectral_stars_via_solution", identify_via_solution
    )
    monkeypatch.setattr(
        spectral_star_registration, "identify_spectral_stars_via_registered_sky_map", identify_via_sky_map
    )
    monkeypatch.setattr(
        spectral_star_registration, "solution_shifted_onto_spectral_image", lambda *_args: None
    )
    monkeypatch.setattr(runner, "_reference_stars", reference_stars)
    monkeypatch.setattr(runner, "stack_entry_for_path", stack_entry)
    monkeypatch.setattr(zero_order_placement, "find_zero_order_seeds", lambda *_args: [])
    monkeypatch.setattr(zero_order_placement, "place_zero_orders", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(zero_order_placement, "solution_rotated_onto_spectral_image", lambda *_args: None)
    monkeypatch.setattr(
        runner, "record_and_flag_spectroscopy_stars", lambda *_args, **_kwargs: ([], None, [])
    )
    return recorded


def _run(target: Target, spectral_path: str) -> None:
    """Run the adapter's main stage on a spectral stack.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral_path : `str`
        The spectral stack.
    """
    request = PipelineRequest(target=target, catalog_access=None, path=spectral_path, options={})
    adapter = runner.SpectroscopyPipelineAdapter()
    adapter.run(request, adapter.process_input(request))


def test_the_solved_imaging_stack_names_the_stars_first(tmp_path: Path, calls: _Calls) -> None:
    """Verify the borrowed solution wins, even over the stack's own."""
    imaging = _write_stack(tmp_path / "imaging.fits", IMAGING_CENTER)
    spectral = _write_stack(tmp_path / "spectral.fits", SPECTRAL_CENTER)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(configuration_key="main", stacked_image=imaging),
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            ),
        ],
    )

    _run(target, spectral)

    assert calls.field_center == pytest.approx(IMAGING_CENTER, abs=0.01)
    assert len(calls.solution_calls) == 1
    assert not calls.solution_calls[0].get("solution_fits_this_image", False)
    assert calls.solution_calls[0]["wcs"].wcs.crval[0] == pytest.approx(IMAGING_CENTER[0])
    assert calls.detections_stack_path == imaging


def test_the_spectral_stacks_own_solution_names_the_stars_next(tmp_path: Path, calls: _Calls) -> None:
    """Verify a solved spectral stack is read as it is, with no shift."""
    imaging = _write_stack(tmp_path / "imaging.fits", None)
    spectral = _write_stack(tmp_path / "spectral.fits", SPECTRAL_CENTER)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(configuration_key="main", stacked_image=imaging),
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            ),
        ],
    )

    _run(target, spectral)

    assert calls.field_center == pytest.approx(SPECTRAL_CENTER, abs=0.01)
    assert len(calls.solution_calls) == 1
    assert calls.solution_calls[0]["solution_fits_this_image"] is True
    assert calls.solution_calls[0]["wcs"].wcs.crval[0] == pytest.approx(SPECTRAL_CENTER[0])
    assert calls.sky_map_calls == 0
    assert calls.detections_stack_path == spectral


def test_a_mount_sky_map_is_not_taken_for_a_solution(tmp_path: Path, calls: _Calls) -> None:
    """Verify a sky map without the plate-solved card does not count."""
    spectral = _write_stack(tmp_path / "spectral.fits", SPECTRAL_CENTER, plate_solved_card=False)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            )
        ],
    )

    with pytest.raises(ProcessingError, match="needs astrometry"):
        _run(target, spectral)

    assert calls.solution_calls == []
    assert calls.detections_stack_path is None


def test_with_no_solution_a_direct_call_is_refused(tmp_path: Path, calls: _Calls) -> None:
    """Verify the adapter refuses a stack with no solution."""
    spectral = _write_stack(tmp_path / "spectral.fits", None)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            )
        ],
    )

    with pytest.raises(ProcessingError, match="needs astrometry"):
        _run(target, spectral)

    assert calls.solution_calls == []
    assert calls.sky_map_calls == 0


def test_a_borrowed_solution_has_the_north_up_turn_taken_back(tmp_path: Path) -> None:
    """Verify a turned stack's solution fits the unturned spectral stack.

    Stacking turns a solved imaging stack so north is near the top and
    writes ``QTURN``; the spectral stack is never turned. The stars of the
    spectral stack (the seeds) sit where the unturned solution puts them, so
    both resolvers must give back that solution, not the turned one.
    """
    from astropy.wcs import WCS

    from astrometricslib.pipelines.shared.target_center_hint import (
        resolve_solved_stack_wcs,
        resolve_spectral_stack_solution,
    )

    size = 100
    unturned = WCS(naxis=2)
    unturned.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    unturned.wcs.crpix = [40.0, 55.0]
    unturned.wcs.crval = list(IMAGING_CENTER)
    unturned.wcs.cd = np.array([[-5e-4, 1e-4], [1e-4, 5e-4]])
    unturned.wcs.set()

    # A 180 degree turn moves the 0-based pixel (x, y) to
    # (size - 1 - x, size - 1 - y): the 1-based reference pixel becomes
    # size + 1 - CRPIX and the matrix changes sign.
    header = fits.Header()
    header["INSTRUME"] = CAMERA
    header["FOCALLEN"] = 405.0
    header["CTYPE1"], header["CTYPE2"] = "RA---TAN", "DEC--TAN"
    header["CRPIX1"], header["CRPIX2"] = size + 1.0 - 40.0, size + 1.0 - 55.0
    header["CRVAL1"], header["CRVAL2"] = IMAGING_CENTER
    header["CD1_1"], header["CD1_2"], header["CD2_1"], header["CD2_2"] = 5e-4, -1e-4, -1e-4, -5e-4
    header["PLTSOLVD"] = True
    header["QTURN"] = 180
    imaging = tmp_path / "imaging.fits"
    fits.PrimaryHDU(np.zeros((size, size), dtype=np.float32), header=header).writeto(imaging)
    spectral = _write_stack(tmp_path / "spectral.fits", None)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(configuration_key="main", stacked_image=str(imaging)),
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            ),
        ],
    )
    seeds = np.array([[10.0, 12.0], [85.0, 20.0], [30.0, 90.0], [70.0, 75.0]])
    sky = unturned.pixel_to_world_values(seeds[:, 0], seeds[:, 1])

    solution = resolve_spectral_stack_solution(target, spectral)
    solved_stack_wcs = resolve_solved_stack_wcs(target, spectral)

    assert solution is not None and solution.borrowed
    assert solved_stack_wcs is not None
    for wcs in (solution.wcs, solved_stack_wcs):
        placed = np.column_stack(wcs.world_to_pixel_values(*sky))
        np.testing.assert_allclose(placed, seeds, atol=1.0)


def test_the_run_names_its_job_on_the_spectra_it_makes(
    tmp_path: Path, calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the pipeline is told the job, the setup and the filter.

    Each spectrum is built with the job that made it, so the stored spectrum
    names it without a stamp placed after the save.
    """
    from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline

    spectral = _write_stack(tmp_path / "spectral.fits", SPECTRAL_CENTER)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            )
        ],
    )
    seen: list[Any] = []

    def extract(self: Any, image: Any, placements: Any, **keywords: Any) -> list:
        """Note the source the pipeline was given.

        Returns
        -------
        stars : `list`
            No stars.
        """
        seen.append(self.spectrum_source)
        return []

    monkeypatch.setattr(SpectroscopyPipeline, "process", extract)
    request = PipelineRequest(target=target, catalog_access=None, path=spectral, options={"job_id": "job-42"})
    adapter = runner.SpectroscopyPipelineAdapter()

    adapter.run(request, adapter.process_input(request))

    assert seen[0].job_id == "job-42"
    assert seen[0].target_id == "Vega"


def test_the_spectral_stacks_own_solution_is_given_to_the_extraction(tmp_path: Path, calls: _Calls) -> None:
    """Verify the extraction gets the solved spectral stack's sky map."""
    imaging = _write_stack(tmp_path / "imaging.fits", None)
    spectral = _write_stack(tmp_path / "spectral.fits", SPECTRAL_CENTER)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(configuration_key="main", stacked_image=imaging),
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            ),
        ],
    )

    _run(target, spectral)

    sky_map = calls.process_keywords["sky_map"]
    assert sky_map is not None
    assert sky_map.wcs.crval[0] == pytest.approx(SPECTRAL_CENTER[0])


def test_the_direct_stacks_solution_moved_onto_the_spectral_stack_is_given_to_the_extraction(
    tmp_path: Path, calls: _Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the extraction gets the direct stack's solution, moved."""
    moved = object()
    monkeypatch.setattr(
        spectral_star_registration, "solution_shifted_onto_spectral_image", lambda *_args: moved
    )
    imaging = _write_stack(tmp_path / "imaging.fits", IMAGING_CENTER)
    spectral = _write_stack(tmp_path / "spectral.fits", None)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(configuration_key="main", stacked_image=imaging),
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            ),
        ],
    )

    _run(target, spectral)

    assert calls.process_keywords["sky_map"] is moved


@pytest.mark.parametrize("dots_give_angle", [True, False])
def test_extraction_keeps_the_dots_angle_only_when_the_dots_gave_one(
    tmp_path: Path, calls: _Calls, monkeypatch: pytest.MonkeyPatch, dots_give_angle: bool
) -> None:
    """Verify the angle is re-measured only when the dots gave none."""
    spectral = _write_stack(tmp_path / "spectral.fits", SPECTRAL_CENTER)
    target = Target(
        id="Vega",
        stacks=[
            StackConfigurationResult(
                configuration_key="main", filter="Star Analyzer 200", stacked_image=spectral
            )
        ],
    )
    monkeypatch.setattr(zero_order_placement, "find_zero_order_seeds", lambda *_args: ["seed"])
    calls.dots_give_angle = dots_give_angle

    _run(target, spectral)

    assert calls.process_keywords["auto_detect_angle"] is (not dots_give_angle)
