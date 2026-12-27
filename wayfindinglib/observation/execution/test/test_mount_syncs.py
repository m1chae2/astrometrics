"""Purpose: Test that the mount's driver is told to keep its newest sync.

Description: A stand-in for the INDI session lists the devices and takes the
changes. ``simulator/test/test_real_mount_live.py`` does the same with the
real driver, and shows that no motor turns.
"""

import logging
from typing import Any

import pytest

from astrometricslib.exceptions import HardwareError
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import mount_syncs
from wayfindinglib.observation.execution.test.test_ekos_session import Rig, rig

__all__ = ["rig"]

POSITION = {"elements": {"RA": 1.0, "DEC": 2.0}}


class Devices:
    """The INDI session, with one camera and one mount."""

    def __init__(self) -> None:
        """Start as an EQMod driver does."""
        self.mount: dict[str, Any] = {"EQUATORIAL_EOD_COORD": POSITION}
        self.mode("ALIGNAPPENDSYNC")
        self.sent: list[tuple] = []
        self.fails = False

    def mode(self, name: str) -> None:
        """Choose a sync mode."""
        modes = ("ALIGNSTANDARDSYNC", "ALIGNAPPENDSYNC")
        self.mount["ALIGNSYNCMODE"] = {"elements": {mode: "On" if mode == name else "Off" for mode in modes}}

    def get_devices(self) -> list[str]:
        """List the devices.

        Returns
        -------
        names : `list` [`str`]
            Their names.
        """
        return ["Camera", "Mount"]

    def get_properties(self, name: str) -> dict[str, Any]:
        """List what a device offers.

        Returns
        -------
        properties : `dict`
            By name.
        """
        return self.mount if name == "Mount" else {"CCD_EXPOSURE": {"elements": {}}}

    def set_property(self, *change: Any) -> bool:
        """Take a change.

        Returns
        -------
        is_set : `bool`
            Always `True`.

        Raises
        ------
        HardwareError
            When the test wants one.
        """
        if self.fails:
            raise HardwareError("no answer")
        self.sent.append(change)
        if change[0] == "Mount" and change[1] == "ALIGNSYNCMODE":
            self.mode(change[3])
        return True


@pytest.fixture
def devices(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Devices:
    """Give the app command of a mount.

    Returns
    -------
    devices : `Devices`
        The INDI session.
    """
    devices = Devices()
    monkeypatch.setattr(type(rig.observatory._context), "indi_diagnostics", devices)
    monkeypatch.setattr(mount_syncs, "_LOOK_SECONDS", 0.0)
    return devices


def test_a_start_chooses_standard_sync_and_clears_the_list_once(rig: Rig, devices: Devices) -> None:
    """The second start finds it done, so no sync of the night is lost."""
    rig.observatory.start(rig.tonight())

    assert devices.sent == [
        ("Mount", "ALIGNSYNCMODE", "On", "ALIGNSTANDARDSYNC"),
        ("Mount", "ALIGNLIST", "On", "ALIGNLISTCLEAR"),
    ]
    mount_syncs.keep_the_newest(rig.observatory._context)
    assert len(devices.sent) == 2


def test_another_mount_is_left_alone(rig: Rig, devices: Devices, caplog: pytest.LogCaptureFixture) -> None:
    """With one line in the log."""
    caplog.set_level(logging.INFO, logger=mount_syncs.__name__)
    del devices.mount["ALIGNSYNCMODE"]

    mount_syncs.keep_the_newest(rig.observatory._context)

    assert devices.sent == []
    assert [record.levelno for record in caplog.records] == [logging.INFO]


def test_nothing_is_sent_without_command_of_the_mount(rig: Rig, devices: Devices) -> None:
    """In monitor mode, or for darks alone."""
    rig.allow(ObservatoryCapability.CAPTURE_ORCHESTRATION)
    mount_syncs.keep_the_newest(rig.observatory._context)
    assert devices.sent == []


def test_a_failure_does_not_keep_the_night_from_starting(rig: Rig, devices: Devices) -> None:
    """It is logged."""
    devices.fails = True
    assert rig.observatory.start(rig.tonight()).outcome == "ran"
