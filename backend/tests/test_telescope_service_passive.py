"""Tests for TelescopeService tracking state detection and target inference."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import HardwareError
from wayfindinglib._internal.observatory import MountControlStatus, PolarAlignmentStatus


def _imaging_status() -> SimpleNamespace:
    """Build a stand-in `ImagingStatus` with the readings the panel shows.

    Returns
    -------
    status : `types.SimpleNamespace`
        Camera status, filter, focuser position and sensor temperature.
    """
    return SimpleNamespace(
        camera_status="Idle", current_filter="L", focuser_position=0, camera_temperature="-"
    )


def test_infer_target_at_coordinates() -> None:
    """Match the mount position to the nearest target within 1 degree."""
    from astrometricslib import Target
    from astrometricslib.arguments import Page
    from backend.services.observatory.telescope_service import TelescopeService

    target_service_mock = MagicMock()
    targets = target_service_mock.astrometrics.targets
    # The library replies with a page of targets, nearest first.
    targets.query.side_effect = [Page.of([Target(id="M 27")]), Page.of([])]

    service = TelescopeService(target_service=target_service_mock)

    # Coordinates near M 27 (within 20 arcmin)
    assert service._infer_target_at_coordinates("20h 01m 00s", "+22° 46′ 00″") == "M 27"
    asked = targets.query.call_args_list[0].kwargs
    assert asked["radius"].to_value("deg") == pytest.approx(1.0)
    assert asked["order_by"] == "separation"
    assert set(asked) == {"near", "radius", "order_by", "limit"}
    assert asked["near"].ra.deg == pytest.approx(300.25)
    assert asked["near"].dec.deg == pytest.approx(22.7667, abs=1e-3)

    # Coordinates far from every target (e.g. Vega)
    assert service._infer_target_at_coordinates("18h 36m 56s", "+38° 47′ 01″") is None


def test_infer_target_at_coordinates_returns_the_id_not_the_common_name() -> None:
    """A target whose common name differs from its id is inferred by its id.

    Remote folders, the library and jobs are keyed by id, so the automatic
    download must ask for the id.
    """
    from astrometricslib import Target
    from astrometricslib.arguments import Page
    from backend.services.observatory.telescope_service import TelescopeService

    target_service_mock = MagicMock()
    target_service_mock.astrometrics.targets.query.return_value = Page.of([
        Target(id="M 13", name="Test Target Name")
    ])
    service = TelescopeService(target_service=target_service_mock)

    assert service._infer_target_at_coordinates("16h 41m 41s", "+36° 27′ 36″") == "M 13"


def test_infer_target_at_coordinates_ignores_missing_coordinates() -> None:
    """Return no match without a query when the mount has no position."""
    from backend.services.observatory.telescope_service import TelescopeService

    target_service_mock = MagicMock()
    service = TelescopeService(target_service=target_service_mock)

    assert service._infer_target_at_coordinates(None, None) is None
    assert service._infer_target_at_coordinates("Unknown", "+22° 46′ 00″") is None
    target_service_mock.astrometrics.targets.query.assert_not_called()


def test_get_status_polls_external_guiding() -> None:
    """Verify get_status reads the guiding status, taking in new samples."""
    from backend.services.observatory.telescope_service import TelescopeService

    guiding_service_mock = MagicMock()
    guiding_service_mock.get_status.return_value = {"history": [{"time": 100, "dra": 0.1, "ddec": -0.1}]}

    wayfinder_mock = MagicMock()
    wayfinder_mock.observatory.get_status.return_value.mount = SimpleNamespace(
        ra_deg=None,
        dec_deg=None,
        altitude_deg=None,
        azimuth_deg=None,
        last_alignment_at=None,
        model_dump=lambda **_: {
            "ra": "20h 00m 00s",
            "dec": "+22° 00m 00s",
            "tracking_status": "Tracking",
            "connection_status": "Connected",
        },
    )
    wayfinder_mock.observatory.get_status.return_value.imaging = _imaging_status()

    service = TelescopeService(guiding_service=guiding_service_mock, wayfinder=wayfinder_mock)
    status = service.get_status()

    guiding_service_mock.get_status.assert_called_once()
    assert len(status["guiding_history"]) == 1
    assert status["guiding_history"][0]["dra"] == pytest.approx(0.1)


def test_the_status_passes_on_when_the_newest_alignment_was_made() -> None:
    """The alignment service hears the time, and the reply has the rest."""
    from backend.services.observatory.telescope_service import TelescopeService

    alignment = MagicMock()
    alignment.get_attempts.return_value = {}
    wayfinder = MagicMock()
    made_at = datetime(2026, 10, 3, tzinfo=UTC)
    mount = MountControlStatus(
        tracking_status="Tracking",
        polar_alignment=PolarAlignmentStatus(status="aligned", total_error_arcsec=12.0),
        last_alignment_at=made_at,
    )
    wayfinder.observatory.get_status.return_value = SimpleNamespace(mount=mount, imaging=_imaging_status())
    service = TelescopeService(alignment_service=alignment, wayfinder=wayfinder)

    status = service.get_status()

    alignment.note_last_alignment.assert_called_once_with(made_at)
    assert status["polar_alignment"]["total_error_arcsec"] == pytest.approx(12.0)
    assert "last_alignment_at" not in status
    wayfinder.observatory.get_status.assert_called_once_with(parts=["mount", "imaging"])


def test_an_offline_mount_leaves_the_kept_alignments_alone() -> None:
    """A failed read says nothing new about the alignments."""
    from backend.services.observatory.telescope_service import TelescopeService

    alignment = MagicMock()
    alignment.get_attempts.return_value = {}
    wayfinder = MagicMock()
    wayfinder.observatory.get_status.side_effect = HardwareError("The mount is off.")

    TelescopeService(alignment_service=alignment, wayfinder=wayfinder).poll()

    alignment.note_last_alignment.assert_not_called()
