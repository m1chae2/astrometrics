"""Purpose: Test how photometry maps each raw frame from the stack.

Description: A frame with a transform in the stack's registration record gets a
composed map. A frame with none gets a star-match map, or no map and the
reason when the fit is refused. These tests stand in for the registration
record and the star-match fit (their own tests are in
`test_frame_orientation.py` and `test_frame_star_match.py` of `shared/test`)
and check the choice between the kinds of map, the unreadable frame, and the
affine move that turns a fit into a sky map.
"""

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.pipelines.photometry.pre_processing import stack_frame_maps
from astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps import (
    _precise_star_positions,
    _wcs_through_affine,
    build_frame_maps,
)
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import RunStarList
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField

FRAME_SIZE = (120, 100)


def _registration_wcs() -> WCS:
    """Build a small sky map for the stack's registration grid.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A TAN map, 2 arcseconds per pixel, slightly turned.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [150.0, 30.0]
    wcs.wcs.crpix = [60.0, 50.0]
    angle = np.radians(5.0)
    scale = 2.0 / 3600.0
    wcs.wcs.cd = scale * np.array([[-np.cos(angle), np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    return wcs


def _write_frame(path: Path) -> str:
    """Write a blank raw frame that has a capture time.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write it.

    Returns
    -------
    path_text : `str`
        The path as text.
    """
    header = fits.Header()
    header["DATE-OBS"] = "2026-09-24T03:00:00"
    fits.PrimaryHDU(np.zeros((FRAME_SIZE[1], FRAME_SIZE[0]), dtype=np.float32), header=header).writeto(path)
    return str(path)


class _StandInOrientation:
    """A stand-in stack orientation that has a transform for some frames.

    Attributes
    ----------
    registration_wcs : `astropy.wcs.WCS`
        The registration grid's sky map.
    transformed : `set` [`str`]
        The frames the registration record holds a transform for.
    """

    def __init__(self, transformed: set[str]) -> None:
        """Keep the frames that have a transform.

        Parameters
        ----------
        transformed : `set` [`str`]
            The frames the registration record holds a transform for.
        """
        self.registration_wcs = _registration_wcs()
        self.transformed = transformed

    def transform_for(self, path: str) -> str | None:
        """Give a frame's transform, if the record has one.

        Parameters
        ----------
        path : `str`
            The frame.

        Returns
        -------
        transform : `str` or `None`
            A stand-in transform, or `None`.
        """
        return "a transform" if path in self.transformed else None


def _orientation(transformed: set[str]) -> _StandInOrientation:
    """Make a stand-in stack orientation that has a transform for some frames.

    Parameters
    ----------
    transformed : `set` [`str`]
        The frames the registration record holds a transform for.

    Returns
    -------
    orientation : `_StandInOrientation`
        An object with the registration map and `transform_for`. It can be
        pickled, as a pool needs.
    """
    return _StandInOrientation(transformed)


def test_the_affine_move_gives_the_map_the_stack_would_give(tmp_path: Path) -> None:
    """A frame that is the registration grid gets the stack's own map."""
    registration = _registration_wcs()
    identity = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])

    frame_wcs = _wcs_through_affine(registration, identity, FRAME_SIZE[0], FRAME_SIZE[1])

    columns, rows = np.array([5.0, 60.0, 110.0]), np.array([4.0, 50.0, 90.0])
    expected = registration.all_pix2world(columns, rows, 0)
    found = frame_wcs.all_pix2world(columns, rows, 0)
    assert found[0] == pytest.approx(expected[0], abs=1e-7)
    assert found[1] == pytest.approx(expected[1], abs=1e-7)


def test_a_frame_with_a_transform_is_composed_and_one_without_is_star_matched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record's transform decides how a frame is mapped.

    A frame with a transform never meets the star-match fit. A frame with none
    goes to it, and one the fit refuses has no map and a reason.
    """
    with_transform = _write_frame(tmp_path / "with_transform.fits")
    matched = _write_frame(tmp_path / "matched.fits")
    refused = _write_frame(tmp_path / "refused.fits")
    composed_wcs = _registration_wcs()
    monkeypatch.setattr(
        stack_frame_maps,
        "compose_frame_wcs",
        lambda _registration, _transform, _width, _height: (composed_wcs, 0.0),
    )
    star_matched: list[str] = []

    def stand_in_match(path: str, _registration: WCS, _stars: RunStarList) -> tuple:
        """Match one frame and refuse another.

        Returns
        -------
        result : `tuple`
            The map or the reason, the size and the time.
        """
        star_matched.append(path)
        if path == refused:
            return None, "the star-match fit was refused: too few stars", FRAME_SIZE, None
        return composed_wcs, None, FRAME_SIZE, None

    monkeypatch.setattr(stack_frame_maps, "_star_match_map", stand_in_match)

    maps = build_frame_maps([with_transform, matched, refused], _orientation({with_transform}), RunStarList())

    assert star_matched == [matched, refused]
    assert {path: frame_map.how for path, frame_map in maps.maps.items()} == {
        with_transform: "composed",
        matched: "star match",
    }
    assert maps.maps[with_transform].width == FRAME_SIZE[0]
    assert maps.maps[with_transform].observation_time is not None
    assert maps.unmapped == {refused: "the star-match fit was refused: too few stars"}
    assert set(maps.wcs_tuples()) == {with_transform, matched}


def test_the_pool_gives_the_same_maps_as_one_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mapping the frames in a pool changes nothing but where the work runs.

    The pool is stood in for by a loop that calls the worker function for each
    item, in a scrambled order, as a pool would finish them.
    """
    paths = [_write_frame(tmp_path / f"frame_{index}.fits") for index in range(4)]
    refused = paths[3]
    composed_wcs = _registration_wcs()
    monkeypatch.setattr(
        stack_frame_maps,
        "compose_frame_wcs",
        lambda _registration, _transform, _width, _height: (composed_wcs, 0.0),
    )

    def stand_in_match(path: str, _registration: WCS, _stars: RunStarList) -> tuple:
        """Match every frame but one.

        Returns
        -------
        result : `tuple`
            The map or the reason, the size and the time.
        """
        if path == refused:
            return None, "the star-match fit was refused: too few stars", FRAME_SIZE, None
        return composed_wcs, None, FRAME_SIZE, None

    monkeypatch.setattr(stack_frame_maps, "_star_match_map", stand_in_match)
    orientation = _orientation({paths[0], paths[1]})
    stand_in_pool_calls: list[list[str]] = []

    def stand_in_pool(
        item_ids: list[str],
        worker_function: Callable[..., dict],
        worker_arguments: tuple,
        *,
        on_item_complete: Callable[[str, dict, int, int], None],
        **_options: object,
    ) -> None:
        """Run each item here, last item first, and report it.

        Parameters
        ----------
        item_ids : `list` [`str`]
            The frames, as the pool would get them.
        worker_function : `Callable`
            The worker.
        worker_arguments : `tuple`
            The worker's extra arguments.
        on_item_complete : `Callable`
            Told about each finished item.
        """
        stand_in_pool_calls.append(list(item_ids))
        for done, item_id in enumerate(reversed(item_ids), start=1):
            on_item_complete(item_id, worker_function(item_id, *worker_arguments), done, len(item_ids))

    monkeypatch.setattr(stack_frame_maps, "run_parallel_batch", stand_in_pool)

    alone = build_frame_maps(paths, orientation, RunStarList())
    pooled = build_frame_maps(paths, orientation, RunStarList(), max_workers=4)

    assert [paths.index(paths[int(item)]) for item in stand_in_pool_calls[0]][:2] == [
        2,
        3,
    ]  # star matches first
    assert list(pooled.maps) == list(alone.maps) == paths[:3]
    assert pooled.unmapped == alone.unmapped == {refused: "the star-match fit was refused: too few stars"}
    for path in alone.maps:
        assert pooled.maps[path].how == alone.maps[path].how
        assert pooled.maps[path].observation_time == alone.maps[path].observation_time
        assert pooled.maps[path].wcs.to_header(relax=True) == alone.maps[path].wcs.to_header(relax=True)


def test_a_frame_that_cannot_be_read_is_left_unmapped_with_the_reason(tmp_path: Path) -> None:
    """A missing file is a frame with no map, not an error of the run."""
    missing = str(tmp_path / "missing.fits")

    maps = build_frame_maps([missing], _orientation(set()), RunStarList())

    assert maps.maps == {}
    assert "could not be read" in maps.unmapped[missing]


def test_precise_star_positions_keep_clean_stars_and_center_them() -> None:
    """The fit gets isolated, unsaturated stars, moved to their true centers.

    One star sits at a known sub-pixel position and is listed 0.4 px off. A
    second has a saturated core, and a third has a detection 2 px away.
    """
    rows, columns = np.mgrid[0:100, 0:120]

    def star(x: float, y: float, peak: float) -> np.ndarray:
        """Draw a Gaussian star, 3 px wide across its middle.

        Parameters
        ----------
        x, y : `float`
            The star's center.
        peak : `float`
            Its peak above the sky, in ADU.

        Returns
        -------
        image : `numpy.ndarray`
            The star on a zero background.
        """
        return peak * np.exp(-((columns - x) ** 2 + (rows - y) ** 2) / (2.0 * (3.0 / 2.355) ** 2))

    data = 100.0 + star(30.3, 40.2, 2000.0) + star(80.0, 20.0, 90000.0) + star(60.0, 70.0, 1500.0)
    data[data > 65000.0] = 65535.0
    detections = NeighborField(
        positions=np.array([[30.7, 40.5], [80.0, 20.0], [60.0, 70.0], [62.0, 70.0]]),
        peaks=np.array([2000.0, 65000.0, 1500.0, 40.0]),
        fluxes=np.array([9000.0, 90000.0, 7000.0, 200.0]),
    )

    x, y = _precise_star_positions(data, detections, 10)

    assert len(x) == 1
    assert (x[0], y[0]) == pytest.approx((30.3, 40.2), abs=0.05)
