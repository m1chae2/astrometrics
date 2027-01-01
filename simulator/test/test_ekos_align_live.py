"""Purpose: Live test of centering a target with the real Ekos.

Description: The whole path runs for real: the public API, the worker process
that holds the INDI client, the SSH login, the Flatpak KStars on a hidden
display, and the INDI simulators, all on ports, a home folder and a desktop
bus of this test. Ekos solves the drawn pictures with the star index files of
this computer. Without them, without KStars, or without the star catalog that
the camera draws from, the test is skipped, as on GitHub.
"""

import logging
import shutil
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import AppConfiguration, SkyPosition
from simulator import ekos_options, kstars_launch, mount_driver, telescope_ssh
from simulator.fit.measurements import meridian_ra_degrees
from simulator.motor_controller import read_hidden_steps
from simulator.observatory import (
    SimulatedObservatory,
    SimulationKind,
    choose_free_port,
    star_catalog_installed,
    unavailable_reason,
)
from simulator.recorded_telescope import EKOS_OPTIONS
from simulator.test import indi_server_support as support
from simulator.test.telescope_support import private_bus
from wayfindinglib import Wayfinder
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.observation.execution import ekos_align
from wayfindinglib.observatory.control import hardware_operations

SITE_LONGITUDE_DEG = -105.0
"""The simulated site, near enough to tell what is in the east."""

INDEX_FILES = "index-42*.fits"
"""The indexes for a field of about 1.6 degrees."""

OFFSET_ARCSEC = 420.0
"""How far the pictures are shifted, as if the mount pointed wrong."""


@pytest.fixture
def telescope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[SimulatedObservatory, Wayfinder]]:
    """Run the simulated telescope with a KStars of its own, and the app.

    Yields
    ------
    observatory, wayfinder : `tuple`
        The simulator, and the app in command of it.
    """
    monkeypatch.delenv(kstars_launch.KSTARS_VARIABLE)
    monkeypatch.setattr(kstars_launch, "kstars_is_open", lambda: False)
    if reason := kstars_launch.why_not() or unavailable_reason(include_overlay=False):
        pytest.skip(f"The simulator with KStars cannot run: {reason}")
    place = Path(telescope_ssh.FLATPAK_FOLDER) / ekos_options.INDEX_FOLDER
    indexes = sorted((Path.home() / place).glob(INDEX_FILES))
    if not indexes or not star_catalog_installed():
        pytest.skip("The star index files or the star catalog are not installed.")
    home = tmp_path / "home"
    (home / place).mkdir(parents=True)
    for index in indexes:
        shutil.copy2(index, home / place)
    with private_bus() as address:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        observatory = SimulatedObservatory(
            tmp_path / "world",
            SimulationKind.SIMULATED_SKY,
            choose_free_port(),
            choose_free_port(),
            capture_by_app=True,
            kstars=True,
        )
        observatory.kstars_home = home
        # High in the east, so no slew of the test crosses the meridian.
        observatory.start_ra_hours = (
            meridian_ra_degrees(time.time(), SITE_LONGITUDE_DEG) / 15.0 + 3.0
        ) % 24.0
        observatory.start_dec_degrees = 40.0
        wayfinder = None
        try:
            observatory.start()
            observatory.wait_ready()
            assert "kstars" in observatory._processes, "KStars was not started; the log says why"
            for name, value in observatory.environment().items():
                monkeypatch.setenv(name, value)
            # The worker process reads its settings from these variables.
            monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(observatory.config_path))
            monkeypatch.setenv("ASTROMETRICS_CONFIG", str(observatory.config_path))
            monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: observatory.config_path)
            wayfinder = Wayfinder(AppConfiguration(), simulated=False, separate_process=True)
            entries = [
                CapabilityDelegation(capability=item, state=DelegationState.AUTHORITATIVE)
                for item in ObservatoryCapability
            ]
            wayfinder.observatory._context.butler.put(
                DelegationPolicy(id="default", capability_delegations=entries),
                "delegation_policy",
                {"id": "default"},
            )
            hardware_operations.connect(wayfinder.observatory.equipment._context)
            yield observatory, wayfinder
        finally:
            if wayfinder is not None:
                wayfinder.close()
            observatory.stop()


def attempts(wayfinder: Wayfinder, since: float) -> list[Any]:
    """Read the alignment attempts the way the app's table does.

    Returns
    -------
    attempts : `list` [`AlignmentAttempt`]
        Those since a time, oldest first.
    """
    found = [
        attempt
        for night in wayfinder.observatory.performance.query()
        for alignment in night.alignments
        for attempt in alignment.attempts
        if (attempt.timestamp or 0.0) >= since
    ]
    return sorted(found, key=lambda attempt: attempt.timestamp)


def beside(observatory: SimulatedObservatory, dec_deg: float) -> SkyPosition:
    """Give a place near where the mount starts, which is up.

    Returns
    -------
    position : `SkyPosition`
        The same right ascension, so many degrees further north.
    """
    return SkyPosition(
        ra_deg=observatory.start_ra_hours * 15.0, dec_deg=observatory.start_dec_degrees + dec_deg
    )


def test_ekos_centers_the_target_and_a_stop_ends_it(
    telescope: tuple[SimulatedObservatory, Wayfinder],
) -> None:
    """Each try is a row with its offset, and none is stored twice."""
    observatory, wayfinder = telescope
    mount = wayfinder.observatory.mount
    # The first slew comes from the parked position with the tracking off, and
    # takes 15 s. INDI's simulator lands where the target was when it began,
    # so it is late by 15 s of the sky's turn. From here on the mount tracks.
    context = wayfinder.observatory._context
    stops_before = context.motion_stop.count
    mount.slew(beside(observatory, 0.5))
    hardware_operations.wait_for_slew_end(context, stops_before=stops_before)
    target = beside(observatory, 1.5)
    shift = "CCD Simulator.SIM_POINTING_OFFSET.SIM_OFFSET_RA;SIM_OFFSET_DE"
    support.set_property(observatory.indi_port, f"{shift}=0;{OFFSET_ARCSEC / 3600.0}")
    began_at = time.time()

    mount.slew(target, center=True, max_iterations=10)

    seconds = time.time() - began_at
    # A sync of Ekos that is recorded late would show as another row.
    time.sleep(22.0)
    rows = attempts(wayfinder, began_at)
    for row in rows:
        print(row.status, row.delta_ra_arcsec, row.delta_dec_arcsec, row.pointing_error_arcsec)
    print(f"{seconds:.1f} s for {len(rows)} tries")
    # Ekos may fail to solve a picture now and then, and tries again.
    solved = [row for row in rows if row.status != "failed"]
    assert [row.status for row in solved] == ["warning", "aligned"]
    assert solved[0].delta_dec_arcsec == pytest.approx(OFFSET_ARCSEC, abs=30.0)
    assert solved[0].delta_ra_arcsec == pytest.approx(0.0, abs=60.0)
    assert solved[0].pointing_error_arcsec == pytest.approx(OFFSET_ARCSEC, abs=30.0)
    assert solved[1].pointing_error_arcsec <= EKOS_OPTIONS["Align"]["alignAccuracyThreshold"]
    status = wayfinder.observatory.get_status()
    print("filter", status.imaging.current_filter)
    assert status.imaging.current_filter == EKOS_OPTIONS["Align"]["alignFilter"]

    # Stopped in the middle, Ekos does not go on by itself.
    far = beside(observatory, 5.0)
    centering = threading.Thread(target=lambda: mount.slew(far, center=True), daemon=True)
    centering.start()
    time.sleep(6.0)
    stopped_at = time.time()
    mount.stop()
    centering.join(timeout=5.0)
    assert not centering.is_alive()
    ended_after_s = time.time() - stopped_at
    print(f"ended {ended_after_s:.1f} s after the stop")
    assert ended_after_s < 3.0
    time.sleep(8.0)
    status = hardware_operations.mount_status(wayfinder.observatory._context).tracking_status
    assert status not in ("Slewing", "Parking")
    count = len(attempts(wayfinder, stopped_at))
    time.sleep(8.0)
    assert len(attempts(wayfinder, stopped_at)) == count


@pytest.fixture
def real_mount(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ask for the driver of the real mount, which counts motor steps.

    It has to come before `telescope`, which starts the world.
    """
    monkeypatch.setenv(mount_driver.MOUNT_VARIABLE, "real")


def test_a_centering_takes_up_the_play_and_checks_it_with_one_more_picture(
    real_mount: None,
    telescope: tuple[SimulatedObservatory, Wayfinder],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slew east, the take-up on the telescope computer, and Ekos's check."""
    observatory, wayfinder = telescope
    assert observatory.mount_program is not None, "the real mount's driver does not run"
    mount = wayfinder.observatory.mount
    context = wayfinder.observatory._context
    context.config.update_config({"Wayfinding.Control": {"mount_ra_play_arcmin": "30"}})
    stops_before = context.motion_stop.count
    mount.slew(beside(observatory, 0.5))
    hardware_operations.wait_for_slew_end(context, stops_before=stops_before)
    # 5 degrees east, which is more than the play.
    target = SkyPosition(
        ra_deg=observatory.start_ra_hours * 15.0 + 5.0, dec_deg=observatory.start_dec_degrees + 0.5
    )
    hidden = mount_driver.hidden_steps_file(observatory.root)
    assert read_hidden_steps(hidden) == (0.0, 0.0)
    found: list[float | None] = []
    look = ekos_align._Alignment.look

    def noted_look(alignment: Any) -> float | None:
        """Keep what the check picture found.

        Returns
        -------
        error_arcsec : `float` or `None`
            As the real one.
        """
        found.append(look(alignment))
        return found[-1]

    monkeypatch.setattr(ekos_align._Alignment, "look", noted_look)
    began_at = time.time()

    with caplog.at_level(logging.INFO):
        mount.slew(target, center=True, max_iterations=10)

    for log in observatory.root.rglob("take-up.log"):
        print(log.read_text())
    for line in caplog.messages:
        if "play" in line or "Centering" in line:
            print(line)
    print(f"{time.time() - began_at:.1f} s")
    assert "Take-up of the mount's play after centering: taken" in caplog.text
    assert "No more take-ups" not in caplog.text
    assert read_hidden_steps(hidden)[0] > 0.0
    # Ekos solved the check picture, and the telescope had not moved.
    [error_arcsec] = found
    print(f"check picture {error_arcsec} arcsec from the target")
    assert error_arcsec is not None
    assert error_arcsec < 120.0
