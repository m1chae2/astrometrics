"""Purpose: Tests for listing targets.

Description: `TargetCatalog.query` returns a page of targets that pass every
filter. These tests use a small fake store and check the filters, the orders
and that looking never marks a target as changed.
"""

from types import SimpleNamespace

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib.api.targets import TargetCatalog
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.target import FrameCapture, FrameRecord, Target

NIGHT_ONE = 1_790_000_000.0
NIGHT_TWO = NIGHT_ONE + 86_400.0


def make_frame(name: str, taken: float, filter_name: str = "Luminance", camera: str = "ZWO") -> FrameRecord:
    """Make a 60 second light frame.

    Returns
    -------
    frame : `FrameRecord`
        The frame.
    """
    return FrameRecord(
        path=f"/lights/{name}",
        capture=FrameCapture(filter=filter_name, exposure_s=60, started_at=taken, camera=camera),
    )


@pytest.fixture
def catalog() -> TargetCatalog:
    """Make a catalog of two real targets and an empty placeholder.

    Returns
    -------
    catalog : `TargetCatalog`
        With M 57 (three frames over two nights), M 13 (one frame, another
        camera) and an empty "Bias" placeholder.
    """
    targets = [
        Target(
            id="M 57",
            sky=SkyCoord("18 55 54.17", "32 37 45.85", unit=("hourangle", "deg")),
            frames=[
                make_frame("a1.fits", NIGHT_ONE),
                make_frame("a2.fits", NIGHT_ONE + 60),
                make_frame("a3.fits", NIGHT_TWO),
            ],
        ),
        Target(
            id="M 13",
            sky=SkyCoord("16 41 41.2", "36 27 37", unit=("hourangle", "deg")),
            frames=[make_frame("b1.fits", NIGHT_TWO + 600, camera="Nikon")],
        ),
        Target(id="Bias"),
    ]
    access = SimpleNamespace(get=lambda name, default=None: list(targets))
    return TargetCatalog(None, access)


def test_every_target_is_listed_and_the_newest_can_lead(catalog: TargetCatalog) -> None:
    """No filter hides nothing; the target with the newest frame leads."""
    answer = catalog.query(order_by="newest")
    assert [target.id for target in answer] == ["M 13", "M 57", "Bias"]
    assert answer.total == 3
    assert len(answer[1].frames) == 3
    assert [target.id for target in catalog.query(order_by="name")] == ["Bias", "M 13", "M 57"]


def test_has_frames_keeps_the_targets_with_or_without_frames(catalog: TargetCatalog) -> None:
    """Each value of ``has_frames`` keeps its own targets."""
    assert [target.id for target in catalog.query(has_frames=True)] == ["M 57", "M 13"]
    assert [target.id for target in catalog.query(has_frames=False)] == ["Bias"]


def test_a_limit_of_zero_only_counts(catalog: TargetCatalog) -> None:
    """``limit=0`` gives the total and no target."""
    page = catalog.query(has_frames=True, limit=0)
    assert (len(page), page.total) == (0, 2)


def test_filters_by_text_and_by_a_circle_on_the_sky(catalog: TargetCatalog) -> None:
    """The circle takes a position or a target, and measures the angle."""
    place = SkyCoord(283.9, 32.6, unit="deg")
    assert [target.id for target in catalog.query(text="57")] == ["M 57"]
    assert [target.id for target in catalog.query(near=place, radius=2.0 * u.deg)] == ["M 57"]
    m13 = catalog.query(text="M 13")[0]
    assert [target.id for target in catalog.query(near=m13, radius=1.0 * u.arcmin)] == ["M 13"]


def test_a_circle_can_put_the_nearest_target_first(catalog: TargetCatalog) -> None:
    """Ordering by separation lists the target nearest the center first."""
    place = SkyCoord(283.9, 32.6, unit="deg")
    near = catalog.query(near=place, radius=180.0 * u.deg, order_by="separation")
    assert [target.id for target in near] == ["M 57", "M 13"]


def test_an_incomplete_circle_is_refused(catalog: TargetCatalog) -> None:
    """The order by separation and each half of a circle need the rest."""
    with pytest.raises(InvalidArgumentError, match="near and radius"):
        catalog.query(order_by="separation")
    with pytest.raises(InvalidArgumentError, match="near and radius"):
        catalog.query(radius=1.0 * u.deg)
    with pytest.raises(InvalidArgumentError, match="position"):
        catalog.query(near=catalog.query(text="Bias")[0], radius=1.0 * u.deg)


def test_looking_does_not_mark_targets_as_touched(catalog: TargetCatalog) -> None:
    """A later save has nothing to write because of a query."""
    catalog.query()
    assert not getattr(catalog, "_touched_target_ids", set())
