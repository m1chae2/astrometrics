"""Purpose: Tests for the shared library input reader.

Description: Checks what an observation takes from the record of a frame, the
target direction and the dominant setting; the observing site being read and
never stored; and when the frames are read and the sky models fitted again.
"""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration, FilterType, FrameRecord, Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import bump_data_version
from astrometricslib.models.target import FrameCapture
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.shared import library_inputs
from wayfindinglib.shared.frame_observations import (
    FrameObservation,
    equipment_key,
    target_direction,
    target_observations,
)
from wayfindinglib.shared.library_inputs import (
    LibraryInputs,
    dominant_setting,
    stored_site,
)
from wayfindinglib.shared.test.stored_night_helpers import (
    FIRST_NIGHT,
    REVIEWED,
    SETTING,
    STAR,
    FakeLibrary,
    make_target,
)

SITE = SiteProfile(id="default", name="Home", latitude_deg=40.0, longitude_deg=-105.0, elevation_m=1500.0)


@pytest.fixture
def config(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build an empty configuration in a temporary folder.

    Returns
    -------
    config : `AppConfiguration`
        The configuration, whose image library is an empty temporary folder.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    library = tmp_path / "library"
    library.mkdir()
    configuration = AppConfiguration()
    configuration.update_config({"Image Library": {"path": str(library)}})
    return configuration


def _butler(stored: SiteProfile | None = None) -> Any:
    """Build a stand-in butler that records any write.

    Returns
    -------
    butler : `SimpleNamespace`
        Reads the given site; ``writes`` lists every ``put``.
    """
    writes: list[Any] = []
    return SimpleNamespace(
        get=lambda kind, key=None: stored if kind == "site_profile" else None,
        get_all=lambda kind: [],
        put=lambda *arguments, **keywords: writes.append(arguments),
        writes=writes,
    )


def test_an_observation_says_what_the_record_of_the_frame_says() -> None:
    """The time is the middle of the exposure. No camera, no observation."""
    target = make_target(STAR, 1, frames_per_night=2)
    target.frames.append(FrameRecord(path="/lib/lights/x.fits", capture=FrameCapture(exposure_s=60)))
    target.frames[1].quality.sky_glow = None
    target.frames[1].capture.filter = FilterType.NONE

    first, second = target_observations(target, {"Scope": "Scope"})

    assert first.capture_setting == SETTING
    assert first.epoch_seconds == pytest.approx(FIRST_NIGHT.timestamp() + 30.0)
    assert first.night_id == observing_night_id(FIRST_NIGHT.timestamp())
    assert (first.ra_deg, first.dec_deg) == target_direction(target)
    assert (first.sky_rate_e_per_s_per_px, first.is_measured) == (0.5, True)
    assert (second.sky_rate_e_per_s_per_px, second.is_measured) == (None, False)
    assert second.capture_setting.filter_name is None


def test_the_target_direction_leaves_out_unverified_and_unknown_positions() -> None:
    """Only a verified, real position gives a direction."""
    target = make_target(STAR, 1)
    assert target_direction(target) is not None
    assert target_direction(target.model_copy(update={"sky_unverified": True})) is None
    assert target_direction(Target(id="X")) is None


def test_the_dominant_setting_holds_the_most_exposure() -> None:
    """The setting with the most exposure time wins."""
    other = SETTING.model_copy(update={"exposure_s": 120.0})
    observations = [
        FrameObservation(frame_id="a", capture_setting=SETTING),
        FrameObservation(frame_id="b", capture_setting=other),
    ]
    assert dominant_setting(observations) == other
    assert dominant_setting([]) is None


def test_the_site_is_read_never_stored_and_its_source_is_noted(config: AppConfiguration) -> None:
    """A missing stored site is rebuilt in memory; nothing is written."""
    config.update_config({
        "Observatory.Location": {"latitude": "40", "longitude": "-105", "elevation": "1500"}
    })
    butler = _butler(None)

    site = stored_site(butler, config)
    inputs = LibraryInputs(None, butler, config)
    assert inputs.site.id == site.id

    assert butler.writes == []
    assert any("No observing site is stored" in note for note in inputs.notes)
    assert LibraryInputs(None, _butler(SITE), config).site == SITE


def _located(latitude: float | None, longitude: float | None) -> SimpleNamespace:
    """Build a stand-in configuration with an ``Observatory.Location``.

    Parameters
    ----------
    latitude, longitude : `float` or `None`
        The configured position; ``None`` leaves the location unset.

    Returns
    -------
    config : `types.SimpleNamespace`
        With the ``get_observatory_site`` the site reader uses.
    """
    values = {"latitude": latitude, "longitude": longitude, "elevation": 1500.0}
    reader = SimpleNamespace(get_value=lambda section, key, fallback=None: values.get(key, fallback))
    return SimpleNamespace(get_observatory_site=lambda: AppConfiguration.get_observatory_site(reader))


def test_the_configured_location_wins_over_a_stored_profile_and_a_note_says_so() -> None:
    """A stored Denver profile does not shadow the configured site."""
    denver = SITE.model_copy(update={"latitude_deg": 39.74, "longitude_deg": -104.99, "name": "Stored"})
    notes: list[str] = []

    site = stored_site(_butler(denver), _located(40.0, -105.0), notes)

    assert (site.latitude_deg, site.longitude_deg, site.elevation_m) == (40.0, -105.0, 1500.0)
    assert site.name == "Stored"
    assert any("disagrees" in note for note in notes)

    quiet: list[str] = []
    stored_site(_butler(denver), _located(39.74, -104.99), quiet)
    assert quiet == []


def test_a_stored_profile_is_used_only_when_the_configuration_has_no_location() -> None:
    """With no configured location, the stored profile is used as is."""
    assert stored_site(_butler(SITE), _located(None, None)) == SITE


def _count_target_write(config: AppConfiguration) -> None:
    """Say that a target of the library changed, as a save does."""
    path = Path(config.get_library_path()) / "astrometrics.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        bump_data_version(connection, "targets")


def _local_evening(night_id: str) -> float:
    """Give a moment in the evening of an observing night.

    Returns
    -------
    seconds : `float`
        The Unix time of 20:00 local on that night's date.
    """
    return datetime.fromisoformat(f"{night_id}T20:00:00").timestamp()


@pytest.fixture
def fits(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the fit of a sky model and count the frames of each.

    Returns
    -------
    fits : `list` [`int`]
        The number of frames of each fit made.
    """
    made: list[int] = []

    def counted(_self: LibraryInputs, samples: Any, _key: str) -> tuple[None, str]:
        """Count the fit and give no model.

        Returns
        -------
        outcome : `tuple`
            No model and a reason.
        """
        made.append(len(samples))
        return None, "made up"

    monkeypatch.setattr(LibraryInputs, "_fit_sky_model", counted)
    library_inputs._SKY_MODEL_CACHE.invalidate()
    return made


def test_the_frames_are_read_again_only_when_a_target_changes(config: AppConfiguration) -> None:
    """Two runs share one reading until a target is saved."""
    library = FakeLibrary([make_target(STAR, 2)], config)
    _count_target_write(config)

    first = LibraryInputs(library, _butler(SITE), config).observations
    assert LibraryInputs(library, _butler(SITE), config).observations is first
    assert (len(first), library.reads) == (8, 1)
    assert LibraryInputs(library, _butler(SITE), config).capture_settings == (SETTING,)

    _count_target_write(config)
    assert LibraryInputs(library, _butler(SITE), config).observations == first
    assert library.reads == 2


def test_a_sky_model_is_fitted_again_only_when_its_frames_change(
    config: AppConfiguration, fits: list[int]
) -> None:
    """A frame of tonight or of another camera leaves the model as it is."""
    target = make_target(STAR, 4)
    tonight = target.frames[-1].capture.started_at.timestamp()
    library = FakeLibrary([target], config)

    def visit(now: float) -> None:
        """Ask for the model, as one run of the suggestions does."""
        _count_target_write(config)
        LibraryInputs(library, _butler(SITE), config, now=now).sky_model_for(SETTING)

    visit(tonight)
    assert fits == [12]
    target.frames[-1].quality.sky_glow = 7.0
    target.frames[0].capture.camera = "Other"
    visit(tonight)
    assert fits == [12, 11]
    target.frames[-2].quality.sky_glow = 7.0
    visit(tonight)
    assert fits == [12, 11]
    # Once the night is over, its frames count.
    visit(tonight + 86400.0)
    visit(tonight + 86400.0)
    assert fits == [12, 11, 15]


def test_a_sky_model_without_chosen_nights_is_fitted_and_kept_apart(
    config: AppConfiguration, fits: list[int]
) -> None:
    """Leaving a night out refits without it; the full fit is kept."""
    target = make_target(STAR, 3)
    inputs = LibraryInputs(FakeLibrary([target], config), _butler(SITE), config)
    first_night = observing_night_id(FIRST_NIGHT.timestamp())
    for left_out in ((), [first_night], [first_night], ()):
        inputs.sky_model_for(SETTING, left_out)
    assert fits == [12, 8]


def test_the_sky_samples_are_the_measured_frames_of_finished_nights(config: AppConfiguration) -> None:
    """Tonight, an unmeasured frame and one with no time are left out."""
    target = make_target(STAR, 4)
    target.frames[0].quality.sky_glow = None
    target.frames[1].capture.started_at = None
    inputs = LibraryInputs(FakeLibrary([target], config), _butler(SITE), config, now=_local_evening(REVIEWED))

    [(key, samples)] = inputs.sky_samples(SETTING.camera).items()

    assert key == equipment_key(SETTING)
    assert all(sample.night_id < REVIEWED for sample in samples)
    assert len(samples) == 8 - 2 + 4 * (observing_night_id(FIRST_NIGHT.timestamp() + 2 * 86400.0) < REVIEWED)
    assert inputs.sky_samples("Other") == {}
