"""Purpose: Tests of the reads of how the equipment did.

Description: `PerformanceService` passes the library's records on. These tests
check that a list of nights leaves out the many points of each alignment
without changing the library's own records, that the newest alignment of each
target is chosen, and that every method is served.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import InvalidArgumentError
from backend.public_interface import RPC_METHODS
from backend.routers import rpc_router
from backend.services.observatory.performance_service import PerformanceService
from wayfindinglib.models.session.equipment_performance import NightPerformance
from wayfindinglib.models.session.telemetry import Alignment, AlignmentTrackPoint


def _alignment(name: str, points: int = 1) -> Alignment:
    """Make an alignment with some measured points.

    Returns
    -------
    alignment : `Alignment`
        The alignment.
    """
    point = AlignmentTrackPoint(
        elapsed_s=0.0, delta_ra_arcsec=1.0, delta_dec_arcsec=1.0, total_error_arcsec=1.4, timestamp=1.0
    )
    return Alignment(
        id=name,
        target_name=name,
        mean_ra_deg=10.0,
        mean_dec_deg=20.0,
        frame_count=points,
        rms_ra_arcsec=0.0,
        rms_dec_arcsec=0.0,
        rms_total_arcsec=0.0,
        drift_ra_arcsec_per_min=0.0,
        drift_dec_arcsec_per_min=0.0,
        elapsed_s=0.0,
        time_series=[point] * points,
    )


@pytest.fixture
def observatory() -> MagicMock:
    """Give an observatory with two recorded nights, newest first.

    Returns
    -------
    observatory : `~unittest.mock.MagicMock`
        The stand-in.
    """
    stand_in = MagicMock()
    stand_in.performance.query.return_value = [
        NightPerformance(night="2026-10-03", alignments=[_alignment("M 57", 3)]),
        NightPerformance(night="2026-10-02", alignments=[_alignment("M_57", 2), _alignment("M 81")]),
    ]
    return stand_in


def test_a_list_of_nights_leaves_out_the_points(observatory: MagicMock) -> None:
    """The points are dropped from the copy, not from the library's record."""
    nights = PerformanceService(observatory).query(limit=2)

    observatory.performance.query.assert_called_once_with(limit=2)
    assert [night["night"] for night in nights] == ["2026-10-03", "2026-10-02"]
    assert nights[0]["alignments"][0]["frame_count"] == 3
    assert nights[0]["alignments"][0]["time_series"] == []
    assert len(observatory.performance.query.return_value[0].alignments[0].time_series) == 3
    with pytest.raises(InvalidArgumentError):
        PerformanceService(observatory).query(limit=0)


def test_each_target_gives_its_newest_alignment(observatory: MagicMock) -> None:
    """A name with an underscore is the same target."""
    alignments = PerformanceService(observatory).query_newest_alignments()
    assert [(item.target_name, item.frame_count) for item in alignments] == [("M 57", 3), ("M 81", 1)]
    assert [item.id for item in alignments] == ["2026-10-03/M 57", "2026-10-02/M 81"]


def test_the_night_and_the_limits_are_passed_on(observatory: MagicMock) -> None:
    """One night and the limits come back as the library gives them."""
    service = PerformanceService(observatory)
    observatory.performance.get.return_value = NightPerformance(night="2026-10-03")
    assert service.get("2026-10-03")["night"] == "2026-10-03"
    observatory.performance.get.assert_called_once_with("2026-10-03")
    assert service.get_limits() is observatory.performance.get_limits.return_value


def test_every_method_is_declared_and_served() -> None:
    """Each RPC method reaches its method of the service."""
    for name in ("query", "get", "query_newest_alignments", "get_limits"):
        assert f"performance:{name}" in RPC_METHODS
        assert rpc_router.rpc_registry._handlers[f"performance:{name}"] == ("performance_service", name)


@pytest.mark.parametrize(("per_axis", "level"), [(1.3, "good"), (1.4, "high")])
def test_a_night_is_judged_by_its_total(observatory: MagicMock, per_axis: float, level: str) -> None:
    """Both axes together are compared with one main camera pixel."""
    observatory.performance.get.return_value = NightPerformance(
        night="2026-10-03", guiding_rms_arcsec=per_axis
    )
    night = PerformanceService(observatory, guiding_limit=lambda: 1.9).get("2026-10-03")

    assert night["guiding_rms_total"] == pytest.approx(per_axis * 2**0.5)
    assert night["guiding_limit_arcsec"] == pytest.approx(1.9)
    assert night["guiding_level"] == level


def _run(minute: int, per_axis: float | None, ends: bool = True) -> SimpleNamespace:
    """Make a guiding run of five minutes.

    Returns
    -------
    run : `~types.SimpleNamespace`
        With the fields the service reads.
    """
    started = datetime(2026, 10, 3, 3, 0, tzinfo=UTC) + timedelta(minutes=minute)
    fields = {"id": f"log#{minute}", "guiding_rms_arcsec": per_axis}
    return SimpleNamespace(
        **fields,
        started_at=started,
        ended_at=started + timedelta(minutes=5) if ends else None,
        model_dump=lambda **_: dict(fields),
    )


def test_each_run_says_its_total_and_its_target(observatory: MagicMock) -> None:
    """A run of a few seconds is left out; a target is named by time."""
    runs = [_run(0, 1.0), _run(10, None), _run(20, 0.0), _run(30, 2.0, ends=False)]
    night = MagicMock(night="2026-10-03", guiding_rms_arcsec=1.0, guiding_runs=runs)
    night.model_dump.return_value = {"night": "2026-10-03"}
    observatory.performance.get.return_value = night
    picture = SimpleNamespace(
        capture=SimpleNamespace(started_at=datetime(2026, 10, 3, 3, 1, tzinfo=UTC), exposure_s=120.0)
    )
    service = PerformanceService(
        observatory,
        guiding_limit=lambda: 1.9,
        observations=lambda _night: [SimpleNamespace(target_id="M 31", frames=[picture])],
    )

    found = service.get("2026-10-03")["guiding_runs"]

    assert [(run["id"], run["target_id"], run["guiding_level"]) for run in found] == [
        ("log#0", "M 31", "good"),
        ("log#30", None, "high"),
    ]
    assert found[0]["guiding_rms_total"] == pytest.approx(2**0.5)
