"""Purpose: Test `astrometrics.equipment`.

Description: Builds a real `Astrometrics` over a temporary library and
settings file with one setup, then checks that the first call seeds the
setup's configuration and matches the stored frames to it, that `reindex`
adds a configuration for new settings, that `create`, `get`, `query` and
`update` work through the public object, that each method names its owner,
and that `targets.frames.query(target, configuration=...)` keeps only that
configuration's frames.
"""

import inspect
from datetime import date, datetime
from pathlib import Path

import pytest

from astrometricslib import Astrometrics, ObservatoryConfiguration
from astrometricslib._internal.testing import add_target
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.target import FrameCapture, FrameRecord, Target

SETTINGS = {
    "Observatory.Optics": {"available": "Refractor"},
    "Observatory.Optic.Refractor": {"focal_length_mm": "400", "focal_ratio": "5"},
    "Observatory.Setups": {"available": "Mono on Refractor", "active": "Mono on Refractor"},
    "Observatory.Setup.Mono on Refractor": {"camera": "Mono Camera", "optic": "Refractor"},
    "Observatory.Camera": {"models": "Mono Camera, Color Camera", "default_primary_camera": "Mono Camera"},
    "Observatory.Camera.Mono Camera": {
        "pixel_size_um": "3.76",
        "sensor_width_px": "300",
        "sensor_height_px": "200",
    },
    "Observatory.Camera.Color Camera": {
        "pixel_size_um": "3.9",
        "sensor_width_px": "600",
        "sensor_height_px": "400",
    },
}
"""One setup: a mono camera on a refractor; the color camera is in none."""


@pytest.fixture
def astrometrics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Astrometrics:
    """Build the library over a temporary settings file and library folder.

    The library holds one target with a frame of each camera at 400 mm.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(config_path))
    config = AppConfiguration()
    (tmp_path / "library").mkdir()
    config.update_config({**SETTINGS, "Image Library": {"path": str(tmp_path / "library")}})
    # The jobs are recorded in the library of the process's settings.
    monkeypatch.setattr("astrometricslib.foundation.config._instance", config)
    library = Astrometrics(config)
    target = Target(id="M13")
    timestamp = datetime(2026, 10, 3, 22, 0).timestamp()
    for camera in ("Mono Camera", "Color Camera"):
        frame = FrameRecord(
            path=f"/no/such/{camera}.fits", capture=FrameCapture(camera=camera, started_at=timestamp)
        )
        frame.capture.focal_length_mm = 400.0
        target.frames.append(frame)
    add_target(library, target)
    return library


def test_the_first_call_seeds_and_matches_the_frames(astrometrics: Astrometrics) -> None:
    """The setup and the other frames get configurations; frames are saved."""
    equipment = astrometrics.equipment
    page = equipment.query()
    assert sorted(item.name for item in page) == ["Color Camera@400mm", "Mono on Refractor"]
    mono = next(item for item in page if item.name == "Mono on Refractor")
    assert equipment.get(mono.id) == mono
    assert equipment.get("no-such-id") is None
    stored = Astrometrics(astrometrics.config).targets.get("M13")
    assert {frame.capture.camera: frame.configuration_id is not None for frame in stored.frames} == {
        "Mono Camera": True,
        "Color Camera": True,
    }
    assert equipment.reindex().added == []


def test_frame_query_keeps_one_configurations_frames(astrometrics: Astrometrics) -> None:
    """Choosing by configuration keeps only the frames of that equipment."""
    mono = next(item for item in astrometrics.equipment.query(text="mono on"))
    chosen = astrometrics.targets.frames.query(astrometrics.targets.get("M13"), configuration=mono)
    assert [frame.capture.camera for frame in chosen] == ["Mono Camera"]


def test_create_and_update_go_through_the_public_object(astrometrics: Astrometrics) -> None:
    """A new configuration is stored and renamed, next to the old one."""
    equipment = astrometrics.equipment
    mono = next(item for item in equipment.query(text="mono on"))
    created = equipment.create(mono.model_copy(update={"id": "", "name": "", "notes": "new focuser"}))
    assert isinstance(created, ObservatoryConfiguration) and created.id != mono.id
    renamed = equipment.update(created, name="Refractor with new focuser")
    assert equipment.get(created.id).name == "Refractor with new focuser"
    assert renamed.revision == 2
    assert [item.camera for item in equipment.query()].count(mono.camera) == 2


def test_reindex_adds_new_settings(astrometrics: Astrometrics) -> None:
    """A setup added to the settings gets a configuration on the next one."""
    equipment = astrometrics.equipment
    equipment.query()
    astrometrics.config.update_config({
        "Observatory.Setups": {"available": "Mono on Refractor, Color on Refractor"},
        "Observatory.Setup.Color on Refractor": {"camera": "Color Camera", "optic": "Refractor"},
    })
    # The frames' configuration already covers the color camera at 400 mm.
    assert equipment.reindex().added == []
    astrometrics.config.update_config({
        "Observatory.Optics": {"available": "Refractor, Lens"},
        "Observatory.Optic.Lens": {"focal_length_mm": "135"},
        "Observatory.Setups": {"available": "Mono on Refractor, Mono on Lens"},
        "Observatory.Setup.Mono on Lens": {"camera": "Mono Camera", "optic": "Lens"},
    })
    (added,) = equipment.reindex().added
    assert equipment.get(added).name == "Mono on Lens"


def test_a_night_keeps_the_equipment_in_use_then(astrometrics: Astrometrics) -> None:
    """`night` drops a configuration that started later; 0 only counts."""
    equipment = astrometrics.equipment
    mono = next(item for item in equipment.query(text="mono on"))
    equipment.update(mono, valid_from=date(2026, 10, 10))

    assert "Mono on Refractor" not in [item.name for item in equipment.query(night="2026-10-03")]
    assert "Mono on Refractor" in [item.name for item in equipment.query(night=date(2026, 10, 10))]
    counted = equipment.query(limit=0)
    assert len(counted) == 0 and counted.total == 2


def test_each_library_write_records_an_equipment_job(astrometrics: Astrometrics) -> None:
    """Create, update and reindex are jobs; a settings change is not."""
    equipment = astrometrics.equipment
    mono = next(item for item in equipment.query(text="mono on"))
    created = equipment.create(mono.model_copy(update={"id": "", "name": "second"}))
    equipment.update(created, notes="spare")
    report = equipment.reindex()
    equipment.set_default(mono)

    jobs = astrometrics.jobs.query(job_type="equipment")
    assert jobs.total == 3
    assert jobs[0].id == report.job.id and report.job.status == "completed"


def test_every_method_names_its_owner(astrometrics: Astrometrics) -> None:
    """Each public method is a thin wrapper that names its owner function."""
    equipment = astrometrics.equipment
    for name in ("get", "query", "create", "update", "reindex"):
        documentation = " ".join(inspect.getdoc(getattr(equipment, name)).split())
        assert "Owner: astrometricslib.pipelines.shared.equipment." in documentation


def test_the_default_is_unset_until_chosen_and_then_kept(astrometrics: Astrometrics) -> None:
    """`set_default` saves the id in the settings; `get_default` reads it."""
    equipment = astrometrics.equipment
    color = next(item for item in equipment.query(text="color camera"))
    equipment.set_default(color)
    assert equipment.get_default() == color
    assert astrometrics.config.get_value("Observatory.Configuration", "default_configuration_id") == color.id
    assert Astrometrics(AppConfiguration()).equipment.get_default().id == color.id


def test_the_setup_in_use_stands_in_until_a_default_is_chosen(astrometrics: Astrometrics) -> None:
    """The settings name a setup in use from the start; nothing is saved."""
    assert astrometrics.equipment.get_default().name == "Mono on Refractor"
    assert not astrometrics.config.get_value("Observatory.Configuration", "default_configuration_id")


def test_a_chosen_default_is_in_use_on_the_telescope_too(astrometrics: Astrometrics) -> None:
    """The setup in use follows the choice, when the settings list one."""
    astrometrics.config.update_config({
        "Observatory.Optics": {"available": "Refractor, Lens"},
        "Observatory.Optic.Lens": {"focal_length_mm": "135"},
        "Observatory.Setups": {"available": "Mono on Refractor, Mono on Lens"},
        "Observatory.Setup.Mono on Lens": {"camera": "Mono Camera", "optic": "Lens"},
    })
    equipment = astrometrics.equipment
    lens = next(item for item in equipment.query(text="mono on lens"))
    equipment.set_default(lens)
    assert astrometrics.config.get_observatory_setups().active_setup_name == "Mono on Lens"

    # No setup pairs the color camera with a telescope: the choice is saved,
    # and the equipment in use stays as it is.
    old = next(item for item in equipment.query(text="color camera"))
    equipment.set_default(old)
    assert equipment.get_default() == old
    assert astrometrics.config.get_observatory_setups().active_setup_name == "Mono on Lens"


def test_an_unstored_configuration_cannot_be_the_default(astrometrics: Astrometrics) -> None:
    """The choice is refused, and the settings keep the earlier one."""
    equipment = astrometrics.equipment
    mono = next(item for item in equipment.query(text="mono on"))
    equipment.set_default(mono)
    with pytest.raises(InvalidArgumentError):
        equipment.set_default(mono.model_copy(update={"id": "no-such-id"}))
    assert equipment.get_default() == mono


def test_an_unknown_stored_id_gives_no_default(astrometrics: Astrometrics) -> None:
    """A stored id that names no configuration reads as no default."""
    astrometrics.config.update_config({"Observatory.Configuration": {"default_configuration_id": "gone"}})
    assert astrometrics.equipment.get_default() is None


def test_an_old_default_camera_with_two_configurations_is_not_migrated(astrometrics: Astrometrics) -> None:
    """With two configurations of the camera, nothing is migrated."""
    equipment = astrometrics.equipment
    mono = next(item for item in equipment.query(text="mono on"))
    equipment.create(mono.model_copy(update={"id": "", "name": "second"}))
    # The first query already migrated; clear the result to migrate again.
    astrometrics.config.update_config({"Observatory.Configuration": {"default_configuration_id": ""}})
    assert equipment.get_default() is None


def test_frames_with_no_camera_get_the_default_configuration(astrometrics: Astrometrics) -> None:
    """A frame with no camera or focal length is given the default."""
    equipment = astrometrics.equipment
    mono = next(item for item in equipment.query(text="mono on"))
    equipment.set_default(mono)
    target = astrometrics.targets.get("M13")
    unknown = FrameRecord(
        path="/no/such/unknown.fits", capture=FrameCapture(camera="Unknown", started_at=1.0)
    )
    target.frames.append(unknown)
    add_target(astrometrics, target)
    equipment.reindex()
    stored = Astrometrics(astrometrics.config).targets.get("M13")
    assert {frame.path: frame.configuration_id for frame in stored.frames}["/no/such/unknown.fits"] == mono.id
    # A frame whose camera is known keeps its own configuration.
    known = {
        frame.capture.camera: frame.configuration_id
        for frame in stored.frames
        if frame.capture.camera != "Unknown"
    }
    assert known["Color Camera"] != mono.id
