"""Purpose: Test the choice between the real mount's driver and INDI's."""

import os
from pathlib import Path

import pytest

from simulator import mount_driver
from simulator.observatory import SimulatedObservatory, SimulationKind, indiserver_command


@pytest.fixture
def flatpak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a Flatpak folder with a driver that is no program of INDI.

    Returns
    -------
    driver : `pathlib.Path`
        The driver.
    """
    files = tmp_path / "flatpak" / mount_driver.KSTARS_FILES
    (files / "bin").mkdir(parents=True)
    driver = files / "bin" / mount_driver.REAL_MOUNT_DRIVER
    driver.symlink_to("/bin/true")
    monkeypatch.setattr(mount_driver, "FLATPAK_FOLDERS", (tmp_path / "flatpak",))
    return driver


def test_a_program_for_the_driver_is_written(tmp_path: Path, flatpak: Path) -> None:
    """With the folders of the Flatpak, and on the port of the motors."""
    program = tmp_path / "bin" / mount_driver.REAL_MOUNT_DRIVER

    assert mount_driver.prepare(tmp_path, program, {}) is None

    text = program.read_text(encoding="utf-8")
    assert f"INDIPREFIX={flatpak.parent.parent}" in text
    assert os.access(program, os.X_OK)
    assert indiserver_command(tmp_path, 1, program)[5] == str(program)
    assert mount_driver.connection_settings(tmp_path)[-1].endswith(f"PORT={tmp_path / 'mount_port'}")


def test_it_says_why_the_driver_cannot_run(
    tmp_path: Path, flatpak: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older program is removed, so that it is not used by mistake."""
    program = tmp_path / "bin" / mount_driver.REAL_MOUNT_DRIVER
    mount_driver.prepare(tmp_path, program, {})

    flatpak.unlink()
    assert "does not have it" in str(mount_driver.prepare(tmp_path, program, {}))
    assert not program.exists()
    monkeypatch.setattr(mount_driver, "FLATPAK_FOLDERS", (tmp_path / "none",))
    assert "not installed" in str(mount_driver.prepare(tmp_path, program, {}))


def test_the_launch_notes_say_that_indi_plays_the_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also that a fault of the mount cannot be shown then."""
    monkeypatch.setenv("ASTROMETRICS_SIMULATOR_TROUBLE", "dec-home=5.3")
    monkeypatch.setenv(mount_driver.MOUNT_VARIABLE, "real")
    monkeypatch.setattr(mount_driver, "FLATPAK_FOLDERS", (tmp_path / "none",))
    observatory = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 1, 2)

    observatory._start_mount()

    assert observatory.mount_program is None
    assert observatory.notes[0].startswith(mount_driver.MOUNT_FALLBACK_NOTE)
    assert "need the real driver" in observatory.notes[1]


def test_the_driver_plays_the_mount_unless_the_simulator_is_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Then there is nothing to tell."""
    assert mount_driver.is_wanted({})
    assert mount_driver.is_wanted({mount_driver.MOUNT_VARIABLE: "real"})
    monkeypatch.setenv(mount_driver.MOUNT_VARIABLE, "simulator")
    observatory = SimulatedObservatory(tmp_path, SimulationKind.SIMULATED_SKY, 1, 2)

    observatory._start_mount()

    assert (observatory.mount_program, observatory.notes) == (None, [])


def test_the_cameras_know_the_mount_before_they_start(tmp_path: Path) -> None:
    """Their other settings stay, also when INDI's mount comes back."""
    path = tmp_path / "Guide Simulator_config.xml"
    path.write_text(
        "<INDIDriver><newNumberVector device='Guide Simulator' name='POLLING_PERIOD'/>"
        "<newTextVector device='Guide Simulator' name='ACTIVE_DEVICES'>"
        "<oneText name='ACTIVE_TELESCOPE'>\nTelescope Simulator\n</oneText>"
        "<oneText name='ACTIVE_FILTER'>Wheel</oneText></newTextVector></INDIDriver>",
        encoding="utf-8",
    )
    cameras = ("CCD Simulator", "Guide Simulator")

    for mount in (mount_driver.REAL_MOUNT, "Telescope Simulator"):
        mount_driver.tell_cameras(tmp_path, mount, cameras)
        for camera in cameras:
            text = (tmp_path / f"{camera}_config.xml").read_text(encoding="utf-8")
            assert text.count("ACTIVE_TELESCOPE") == 1
            assert f'<oneText name="ACTIVE_TELESCOPE">{mount}</oneText>' in text
    assert "POLLING_PERIOD" in path.read_text(encoding="utf-8")
    assert ">Wheel<" in path.read_text(encoding="utf-8")
