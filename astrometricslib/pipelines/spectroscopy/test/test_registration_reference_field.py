"""Purpose: Unit tests for the stars a spectral frame is registered against.

Description: Registration hands a spectral dot the name of whichever reference
star lines up with it, so the reference stars have to come from the frame's
own part of the sky. These tests check that the reference list is built from
the direct stack's detection table joined with the library's short records
(a brightness cut, the frame's part of the sky, the target's own star kept at
any brightness, no star without a position), and that the adapter reads the
detections of the stack that gives the solution.
"""

from types import SimpleNamespace
from typing import Any

import astropy.units as u
import pytest
from astropy.table import QTable
from astropy.wcs import WCS

from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.runner import REFERENCE_FAINT_LIMIT_G, _reference_stars

FIELD_CENTER = (292.68, 27.96)


def _summary(star_id: str, ra: float | None, dec: float | None, magnitude: float | None) -> SimpleNamespace:
    """Build the short record the library keeps of a star.

    Returns
    -------
    summary : `types.SimpleNamespace`
        The fields `_reference_stars` reads.
    """
    return SimpleNamespace(id=star_id, name=star_id, right_ascension=ra, declination=dec, magnitude=magnitude)


class _Catalog:
    """A catalog that lists the short records of one target's stars."""

    def __init__(self, summaries: list[SimpleNamespace]) -> None:
        """Keep the records to hand back."""
        self._summaries = summaries

    def list_star_summaries(self, target_id: str | None = None, limit: int | None = None) -> list[Any]:
        """List the records.

        Returns
        -------
        summaries : `list`
            Every record.
        """
        return self._summaries


def _detections(star_ids: list[str]) -> QTable:
    """Build a stack's detection table, with the star at pixel (10 i, 20 i).

    Returns
    -------
    detections : `astropy.table.QTable`
        The table.
    """
    count = len(star_ids)
    return QTable({
        "star_id": star_ids,
        "xcentroid": [10.0 * index for index in range(count)] * u.pix,
        "ycentroid": [20.0 * index for index in range(count)] * u.pix,
    })


def _references(
    summaries: list[SimpleNamespace], center: tuple[float, float] | None = FIELD_CENTER
) -> dict[str, Any]:
    """Run the reference search with every summary detected.

    Returns
    -------
    references : `dict`
        The reference stars by id.
    """
    target = SimpleNamespace(id="Albireo")
    found = _reference_stars(
        target,
        _Catalog(summaries),
        _detections([summary.id for summary in summaries]),
        center,
        (None, None),
    )
    return {star.star_id: star for star in found}


def test_the_detected_stars_become_reference_stars_with_their_stack_pixels() -> None:
    """Each star has its measured position and its stack pixels."""
    references = _references([
        _summary("A", FIELD_CENTER[0], FIELD_CENTER[1], 8.0),
        _summary("B", FIELD_CENTER[0], FIELD_CENTER[1] + 0.01, 9.0),
    ])

    assert set(references) == {"A", "B"}
    assert (references["B"].x, references["B"].y) == (10.0, 20.0)
    assert references["B"].declination == pytest.approx(FIELD_CENTER[1] + 0.01)


def test_a_star_far_from_the_frame_centre_is_left_out() -> None:
    """A star more than the field radius from the centre is no reference."""
    references = _references([
        _summary("near", FIELD_CENTER[0], FIELD_CENTER[1] + 0.2, 8.0),
        _summary("far", FIELD_CENTER[0], FIELD_CENTER[1] + 20.0, 8.0),
    ])

    assert set(references) == {"near"}


def test_nothing_is_ruled_out_when_the_frame_centre_is_unknown() -> None:
    """With no centre every star with a position stays."""
    references = _references([_summary("far", 10.0, 20.0, 8.0)], center=None)

    assert set(references) == {"far"}


def test_a_star_fainter_than_the_limit_is_left_out_and_one_with_no_magnitude_is_kept() -> None:
    """The brightness cut drops faint stars only."""
    limit = REFERENCE_FAINT_LIMIT_G.default
    references = _references([
        _summary("bright", FIELD_CENTER[0], FIELD_CENTER[1], limit - 1.0),
        _summary("faint", FIELD_CENTER[0], FIELD_CENTER[1], limit + 1.0),
        _summary("unknown", FIELD_CENTER[0], FIELD_CENTER[1], None),
    ])

    assert set(references) == {"bright", "unknown"}


def test_the_references_come_brightest_first() -> None:
    """A star with no magnitude comes last, as the placement step reads it."""
    summaries = [
        _summary("unknown", FIELD_CENTER[0], FIELD_CENTER[1], None),
        _summary("faint", FIELD_CENTER[0], FIELD_CENTER[1], 12.0),
        _summary("bright", FIELD_CENTER[0], FIELD_CENTER[1], 5.0),
    ]
    found = _reference_stars(
        SimpleNamespace(id="Albireo"),
        _Catalog(summaries),
        _detections([summary.id for summary in summaries]),
        FIELD_CENTER,
        (None, None),
    )

    assert [star.star_id for star in found] == ["bright", "faint", "unknown"]


def test_the_targets_own_star_is_kept_at_any_brightness() -> None:
    """The star nearest the target position stays however faint it is."""
    summaries = [_summary("HD 1", FIELD_CENTER[0], FIELD_CENTER[1], 20.0)]
    found = _reference_stars(
        SimpleNamespace(id="Albireo"),
        _Catalog(summaries),
        _detections(["HD 1"]),
        FIELD_CENTER,
        FIELD_CENTER,
    )

    assert [star.star_id for star in found] == ["HD 1"]


def test_a_star_with_no_position_or_a_placeholder_id_is_never_a_reference() -> None:
    """The library must have a position, and a placeholder id names nothing."""
    references = _references([
        _summary("no position", None, None, 8.0),
        _summary("Star_4", FIELD_CENTER[0], FIELD_CENTER[1], 8.0),
        _summary("ok", FIELD_CENTER[0], FIELD_CENTER[1], 8.0),
    ])

    assert set(references) == {"ok"}


def _wcs(center: tuple[float, float], size: int = 1000) -> WCS:
    """Build a sky map of a square stack, 2 arcseconds a pixel, north up.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The map.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = list(center)
    wcs.wcs.crpix = [size / 2.0 + 0.5, size / 2.0 + 0.5]
    wcs.wcs.cdelt = [-2.0 / 3600.0, 2.0 / 3600.0]
    return wcs


def _request(target: Target) -> Any:
    """Build a request for a spectral stack.

    Returns
    -------
    request : `PipelineRequest`
        The request.
    """
    from astrometricslib.pipelines.pipeline_base import PipelineRequest

    return PipelineRequest(
        target=target, catalog_access=None, frames=None, filter_type=None, path="spectral.fits", options={}
    )


def _spectral_stack() -> StackConfigurationResult:
    """Give the target's entry for the spectral stack the requests name.

    Returns
    -------
    stack : `StackConfigurationResult`
        The entry for ``spectral.fits``.
    """
    return StackConfigurationResult(
        configuration_key="cam", filter="Star Analyzer 200", stacked_image="spectral.fits"
    )


def test_the_adapter_refuses_a_stack_with_no_detections(monkeypatch: pytest.MonkeyPatch) -> None:
    """The adapter refuses inside, as photometry does, with the same reason."""
    from astrometricslib.foundation.errors import ProcessingError
    from astrometricslib.pipelines.shared.target_center_hint import SpectralStackSolution

    solution = SpectralStackSolution(wcs=_wcs(FIELD_CENTER), stack_path="imaging.fits", borrowed=True)
    monkeypatch.setattr(runner, "resolve_spectral_stack_solution", lambda _target, _path: solution)
    target = Target(
        id="Albireo",
        stacks=[
            StackConfigurationResult(configuration_key="cam", stacked_image="imaging.fits"),
            _spectral_stack(),
        ],
    )

    with pytest.raises(ProcessingError, match="needs astrometry on the current stack"):
        runner.SpectroscopyPipelineAdapter().process_input(_request(target))


def test_the_adapter_refuses_an_image_that_is_no_stack_of_the_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """An image that is no stack of the target is refused before any work.

    Each spectrum is saved with the stack it came from, so such an image
    would fail only at the save, after the whole analysis.
    """
    from unittest.mock import MagicMock

    from astrometricslib.foundation.errors import ProcessingError

    solution_lookup = MagicMock()
    monkeypatch.setattr(runner, "resolve_spectral_stack_solution", solution_lookup)
    target = Target(
        id="Albireo", stacks=[StackConfigurationResult(configuration_key="cam", stacked_image="imaging.fits")]
    )

    with pytest.raises(ProcessingError, match="must be a stack of the target"):
        runner.SpectroscopyPipelineAdapter().process_input(_request(target))
    solution_lookup.assert_not_called()


def test_the_adapter_reads_the_detections_of_the_solutions_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one stack that gives the solution gives the detections."""
    from astrometricslib.pipelines.shared.target_center_hint import SpectralStackSolution

    solution = SpectralStackSolution(wcs=_wcs(FIELD_CENTER), stack_path="imaging.fits", borrowed=True)
    stack = StackConfigurationResult(configuration_key="cam", stacked_image="imaging.fits")
    detections = _detections(["A", "B"])
    stack._detection_reader = lambda: detections
    target = Target(id="Albireo", stacks=[stack, _spectral_stack()])
    monkeypatch.setattr(runner, "resolve_spectral_stack_solution", lambda _target, _path: solution)

    result = runner.SpectroscopyPipelineAdapter().process_input(_request(target))

    assert result.payload["detections"] is detections
    assert result.payload["solution"] is solution
