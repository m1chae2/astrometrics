"""Purpose: Test that every outgoing client of astrometricslib honors offline.

Description: When the launch says ``offline = true`` (see
`astrometricslib.foundation.launch_identity`), nothing may leave the
computer. Each test here turns the switch on, makes any attempt to open a
connection or look a name up fail the test, and calls one client. The client
must refuse with the error its callers already handle as "unavailable".
Nothing in these tests uses the network.
"""

import os
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- starts this Python without a network
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from astrometricslib.drivers import LaunchIdentity
from astrometricslib.exceptions import ExternalServiceError
from astrometricslib.foundation import offline
from astrometricslib.pipelines.astrometry.processing import gaia_tile_queries


@pytest.fixture(autouse=True)
def offline_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the offline switch on and forbid every connection and name lookup.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the settings the switch reads and the socket calls.
    """

    class _Configuration:
        """A settings object whose launch is offline."""

        @staticmethod
        def get_launch_identity() -> LaunchIdentity:
            """Give an offline identity.

            Returns
            -------
            identity : `LaunchIdentity`
                One with ``offline`` set.
            """
            return LaunchIdentity(offline=True)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        """Fail the test: an offline client opened a connection."""
        pytest.fail("an offline client touched the network")

    monkeypatch.setattr(offline, "get_configuration", _Configuration)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def test_simbad_refuses_every_query_without_pausing() -> None:
    """The SIMBAD driver raises its own "service" error and starts no pause."""
    from astrometricslib._internal.drivers import astroquery_simbad_driver as simbad

    driver = simbad.AstroquerySimbadDriver()

    with pytest.raises(ExternalServiceError, match="SIMBAD") as refusal:
        driver.query_object("M 31")
    assert refusal.value.details["offline"] is True
    with pytest.raises(ExternalServiceError):
        driver.query_region(object(), "0.5d")
    with pytest.raises(ExternalServiceError):
        driver.query_tap("SELECT 1")
    from astrometricslib._internal.drivers.outside_services import SIMBAD, host_state

    assert all(host_state.pause_remaining(host) == 0 for host in SIMBAD.hosts)  # no pause: nothing was tried


def test_gaia_tile_clients_refuse() -> None:
    """Both Gaia clients (VizieR and the ESA archive) refuse."""
    from astrometricslib._internal.drivers.gaia_cone_driver import query_gaia_cone_vizier, query_gaia_tile_esa

    with pytest.raises(ConnectionError, match="VizieR"):
        query_gaia_cone_vizier(10.0, 20.0, 0.5, 16.0, 100, 5.0)
    with pytest.raises(ConnectionError, match="Gaia"):
        query_gaia_tile_esa(7, 1000, 0.0, 16.0, 100)


def test_the_star_identifier_skips_gaia_quietly(caplog: pytest.LogCaptureFixture) -> None:
    """No tile fetcher is made, with no warning or mark."""
    with caplog.at_level("DEBUG"):
        fetch, reason = gaia_tile_queries.make_gaia_tile_fetcher()

    assert fetch is None
    assert "nothing off the computer" in reason
    assert not [record for record in caplog.records if record.levelname in ("WARNING", "ERROR")]
    assert not gaia_tile_queries._gaia_remote_queries_disabled()


def test_gaia_reddening_refuses_as_an_external_service_error() -> None:
    """The reddening driver wraps the refusal like any failed query."""
    from astrometricslib._internal.drivers.astroquery_gaia_reddening_driver import (
        AstroqueryGaiaReddeningDriver,
    )

    driver = AstroqueryGaiaReddeningDriver()

    with pytest.raises(ExternalServiceError, match="sends nothing off"):
        driver.get_reddening(4472832130942575872)
    with pytest.raises(ExternalServiceError, match="sends nothing off"):
        driver.prefetch_reddening([4472832130942575872])
    assert driver._consecutive_failures == 0


def test_the_online_plate_solver_is_not_asked() -> None:
    """With an API key the online solves return nothing, unasked."""
    from astrometricslib._internal.drivers.astrometry_net_client import AstrometryNetOnlineClient

    driver = AstrometryNetOnlineClient(api_key="a-key")
    driver.astrometry_net = MagicMock()

    assert driver.solve_sources([{"x_centroid": 1.0, "y_centroid": 2.0}], 100, 100) is None
    assert driver.solve_image("/does/not/exist.fits") is None
    assert not driver.astrometry_net.solve_from_source_list.called
    assert not driver.astrometry_net.solve_from_image.called


def test_skybot_is_not_asked_and_counts_no_attempt() -> None:
    """The ephemeris search returns nothing and counts no failure."""
    from astrometricslib.models.moving_object_config import MovingObjectConfig
    from astrometricslib.pipelines.asteroid_detection.ephemeris import EphemerisCrossMatcher

    matcher = EphemerisCrossMatcher(MovingObjectConfig())

    assert matcher.query_field(10.0, 20.0, 1.7e9, 0.5) is None
    assert matcher.queries_attempted == 0
    assert matcher.queries_failed == 0


def test_the_variable_star_field_query_refuses() -> None:
    """The VizieR field query cannot ask and has nothing stored."""
    from astrometricslib.pipelines.shared.variable_star_catalogs import (
        VSX_CATALOG,
        VSX_COLUMNS,
        query_vizier_field,
    )

    with pytest.raises(ExternalServiceError, match="VizieR"):
        query_vizier_field(VSX_CATALOG, list(VSX_COLUMNS), 1.0, 2.0, 0.5)


def test_the_drive_scripts_refuse(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The Drive upload and integrity check start no rclone."""
    from astrometricslib.scripts import check_drive_integrity, upload_library

    def forbidden(*_args: object, **_kwargs: object) -> None:
        """Fail the test: an offline script started a program."""
        pytest.fail("an offline script started a program")

    monkeypatch.setattr("subprocess.run", forbidden)
    monkeypatch.setattr("subprocess.Popen", forbidden)

    with pytest.raises(RuntimeError, match="Google Drive"):
        check_drive_integrity.fetch_manifest("rclone", "drive", "Library")
    assert upload_library.main(["--library", str(tmp_path), "--no-notify"]) == 2


@pytest.mark.skipif(not offline._can_cut_off_the_network(), reason="needs unshare")
def test_a_program_started_without_a_network_has_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """It sees no network device but its own, and stays the same user."""
    monkeypatch.setenv(offline.OFFLINE_VARIABLE, "1")
    look = "import os, socket; print([name for _, name in socket.if_nameindex()], os.getuid())"
    command = offline.without_network([sys.executable, "-c", look])
    seen = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- the test's own command
        command, capture_output=True, text=True, check=True, timeout=30
    ).stdout
    assert seen.strip() == f"['lo'] {os.getuid()}"


def test_a_system_that_cannot_cut_off_the_network_starts_it_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """The preview is still made."""
    monkeypatch.setenv(offline.OFFLINE_VARIABLE, "1")
    monkeypatch.setattr(offline, "_can_cut_off_the_network", lambda: False)
    assert offline.without_network(["graxpert", "-cli"]) == ["graxpert", "-cli"]
