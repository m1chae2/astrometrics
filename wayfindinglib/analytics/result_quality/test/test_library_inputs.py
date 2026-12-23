"""Purpose: Tests for the shared library input reader.

Description: Checks the one definition each of the frame times, the target
direction and the dominant setting; the observing site being read and never
stored; and when the sky models and the frames of a camera are read again.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration, CaptureSetting, FrameRecord, Target
from astrometricslib.models.target import FrameCapture
from wayfindinglib.analytics.result_quality import library_inputs
from wayfindinglib.analytics.result_quality.frame_observations import FrameObservation
from wayfindinglib.analytics.result_quality.library_inputs import (
    LibraryInputs,
    dominant_setting,
    frame_times,
    stored_site,
    target_direction,
)
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.analytics.test.stored_night_helpers import (
    FIRST_NIGHT,
    REVIEWED,
    SETTING,
    STAR,
    FakeLibrary,
    make_rows,
    make_target,
)
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile

SITE = SiteProfile(id="default", name="Home", latitude_deg=45.76, longitude_deg=-110.74, elevation_m=1400.0)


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


def _versions_only(config: AppConfiguration) -> Any:
    """Give a stand-in library that answers only the data versions.

    Returns
    -------
    library : `types.SimpleNamespace`
        Its data versions are those of the library folder `config` names.
    """
    empty = SimpleNamespace(targets=SimpleNamespace(), quality=SimpleNamespace(records=SimpleNamespace()))
    return attach_library_versions(empty, config)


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


def test_frame_times_are_mid_exposure_of_light_frames() -> None:
    """A time is the middle of the exposure; an untimed frame has none."""
    target = make_target(STAR, 1, frames_per_night=2)
    target.frames.append(FrameRecord(path="/lib/lights/x.fits", capture=FrameCapture(exposure_s=60)))

    times = frame_times(target)

    assert len(times) == 2
    assert min(times.values()) == pytest.approx(FIRST_NIGHT.timestamp() + 30.0)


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
        With the ``app_config.get`` the site reader uses.
    """
    values = {"latitude": latitude, "longitude": longitude, "elevation": 1500.0}
    return SimpleNamespace(
        app_config=SimpleNamespace(get=lambda section, key, fallback=None: values.get(key, fallback))
    )


def test_the_configured_location_wins_over_a_stored_profile_and_a_note_says_so() -> None:
    """A stored Denver profile does not shadow the configured site."""
    denver = SITE.model_copy(update={"latitude_deg": 39.74, "longitude_deg": -104.99, "name": "Stored"})
    notes: list[str] = []

    site = stored_site(_butler(denver), _located(45.76, -110.74), notes)

    assert (site.latitude_deg, site.longitude_deg, site.elevation_m) == (45.76, -110.74, 1500.0)
    assert site.name == "Stored"
    assert any("disagrees" in note for note in notes)

    quiet: list[str] = []
    stored_site(_butler(denver), _located(39.74, -104.99), quiet)
    assert quiet == []


def test_a_stored_profile_is_used_only_when_the_configuration_has_no_location() -> None:
    """With no configured location, the stored profile is used as is."""
    assert stored_site(_butler(SITE), _located(None, None)) == SITE


def _write_camera_row(
    config: AppConfiguration,
    camera: str,
    run_id: str,
    target_id: str = "T",
    observing_night_id: str | None = None,
) -> None:
    """Store one frame measurement taken with a camera.

    Parameters
    ----------
    config : `AppConfiguration`
        The configuration whose library gets the row.
    camera : `str`
        The camera of the row's capture setting.
    run_id : `str`
        The run that wrote it. A new run id makes a new row.
    target_id : `str`, optional
        The target the frame belongs to.
    observing_night_id : `str`, optional
        The observing night of the frame. Defaults to none.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore
    from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject
    from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel

    store = QualityStore.from_configuration(config)
    setting_id = store.get_or_create_capture_setting(CaptureSetting(camera=camera))
    store.write_measurements([
        QualityMeasurement(
            metric="frame.sky_rate_e_per_s_per_px",
            definition_version=1,
            subject=QualitySubject(
                level=SubjectLevel.FRAME,
                subject_id=f"{target_id}/{run_id}.fits",
                target_id=target_id,
                observing_night_id=observing_night_id,
                capture_setting_id=setting_id,
            ),
            status=MeasurementStatus.MEASURED,
            value=1.0,
            origin=MeasurementOrigin.MEASURED,
            run_id=run_id,
            measured_at=datetime(2026, 10, 1, 3, 0, tzinfo=UTC),
        )
    ])


def test_the_sky_model_is_fitted_once_for_every_report_until_its_camera_changes(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two reports share one fit until the same camera gets a frame."""
    monkeypatch.setattr(library_inputs, "_SKY_MODEL_CACHE", library_inputs.VersionedCache())
    fits: list[str] = []

    def counted_fit(
        self: LibraryInputs, setting: CaptureSetting, key: str, exclude_nights: frozenset[str] = frozenset()
    ) -> tuple[None, str]:
        """Count the fit and give no model.

        Returns
        -------
        outcome : `tuple`
            No model and a reason.
        """
        fits.append(key)
        return None, "made up"

    monkeypatch.setattr(LibraryInputs, "_fit_sky_model", counted_fit)

    LibraryInputs(_versions_only(config), _butler(SITE), config).sky_model_for(SETTING)
    second = LibraryInputs(_versions_only(config), _butler(SITE), config)
    assert second.sky_model_for(SETTING) == (None, "made up")
    assert len(fits) == 1

    # A frame of another camera leaves the fit as it is.
    _write_camera_row(config, "OtherCam", "run-1")
    LibraryInputs(_versions_only(config), _butler(SITE), config).sky_model_for(SETTING)
    assert len(fits) == 1

    # A frame of another target taken with the same camera fits it again.
    _write_camera_row(config, SETTING.camera, "run-2", target_id="Other", observing_night_id="2020-01-01")
    LibraryInputs(_versions_only(config), _butler(SITE), config).sky_model_for(SETTING)
    assert len(fits) == 2


def test_a_sky_model_without_chosen_nights_is_fitted_and_kept_apart(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leaving nights out refits without them; the full fit is kept."""
    monkeypatch.setattr(library_inputs, "_SKY_MODEL_CACHE", library_inputs.VersionedCache())
    fits: list[frozenset[str]] = []

    def counted_fit(
        self: LibraryInputs, setting: CaptureSetting, key: str, exclude_nights: frozenset[str] = frozenset()
    ) -> tuple[None, str]:
        """Note which nights the fit left out and give no model.

        Returns
        -------
        outcome : `tuple`
            No model and a reason.
        """
        fits.append(exclude_nights)
        return None, "made up"

    monkeypatch.setattr(LibraryInputs, "_fit_sky_model", counted_fit)

    inputs = LibraryInputs(_versions_only(config), _butler(SITE), config)
    inputs.sky_model_for(SETTING)
    inputs.sky_model_for(SETTING, ["2026-09-24"])
    inputs.sky_model_for(SETTING, ["2026-09-24"])
    inputs.sky_model_for(SETTING)
    assert fits == [frozenset(), frozenset({"2026-09-24"})]


def test_the_camera_observations_are_read_once_until_their_camera_changes(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A camera's frames are read again only after a write for it."""
    reads: list[str] = []
    original = LibraryInputs._read_camera_observations

    def counted(self: LibraryInputs, camera: str, **keywords: Any) -> list[FrameObservation]:
        """Count the read and do it.

        Returns
        -------
        observations : `list` [`FrameObservation`]
            The observations.
        """
        reads.append(camera)
        return original(self, camera, **keywords)

    monkeypatch.setattr(LibraryInputs, "_read_camera_observations", counted)
    target = make_target(STAR, 2)
    library = attach_library_versions(FakeLibrary([target], make_rows(target, REVIEWED)), config)

    first = LibraryInputs(library, _butler(SITE), config).camera_observations(SETTING.camera)
    second = LibraryInputs(library, _butler(SITE), config).camera_observations(SETTING.camera)
    assert reads == [SETTING.camera]
    assert first and second == first

    # The kept list equals a read made without the cache.
    assert first == original(LibraryInputs(library, _butler(SITE), config), SETTING.camera)

    _write_camera_row(config, "OtherCam", "run-1")
    LibraryInputs(library, _butler(SITE), config).camera_observations(SETTING.camera)
    assert reads == [SETTING.camera]

    _write_camera_row(config, SETTING.camera, "run-2", target_id="Other", observing_night_id="2020-01-01")
    LibraryInputs(library, _butler(SITE), config).camera_observations(SETTING.camera)
    assert reads == [SETTING.camera, SETTING.camera]


def test_a_failed_read_of_a_cameras_frames_is_not_kept(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read made in part is used once and not kept."""
    from astrometricslib.exceptions import AstrometricsError

    target = make_target(STAR, 1)
    library = attach_library_versions(FakeLibrary([target], make_rows(target, REVIEWED)), config)
    good_query = library.quality.records.query
    state = {"fail": True}

    def flaky(**keywords: Any) -> Any:
        """Fail on the first round of reads.

        Returns
        -------
        answer : `Page`
            The rows.

        Raises
        ------
        AstrometricsError
            While the test says the library is busy.
        """
        if state["fail"]:
            raise AstrometricsError("busy")
        return good_query(**keywords)

    library.quality.records.query = flaky
    inputs = LibraryInputs(library, _butler(SITE), config)
    assert inputs.camera_observations(SETTING.camera) == []
    assert inputs.notes
    state["fail"] = False
    assert LibraryInputs(library, _butler(SITE), config).camera_observations(SETTING.camera)


def _local_evening(night_id: str) -> float:
    """Give a moment in the evening of an observing night.

    Returns
    -------
    seconds : `float`
        The Unix time of 20:00 local on that night's date.
    """
    return datetime.fromisoformat(f"{night_id}T20:00:00").timestamp()


def test_the_camera_inputs_read_only_finished_nights(config: AppConfiguration) -> None:
    """Frames of the night in progress are left out of the observations."""
    target = make_target(STAR, 4)
    library = attach_library_versions(FakeLibrary([target], make_rows(target, REVIEWED)), config)
    inputs = LibraryInputs(library, _butler(SITE), config, now=_local_evening(REVIEWED))
    assert inputs.unfinished_night_id == REVIEWED
    nights = {observation.night_id for observation in inputs.camera_observations(SETTING.camera)}
    assert nights and all(night is not None and night < REVIEWED for night in nights)
    # The night's frames join once it is over (its measurements are then
    # counted by the version, so the kept list is not reused).
    _write_camera_row(config, SETTING.camera, "run-1", target_id="Other", observing_night_id=REVIEWED)
    everything = LibraryInputs(library, _butler(SITE), config, now=_local_evening("2026-12-31"))
    assert REVIEWED in {observation.night_id for observation in everything.camera_observations("CamA")}


def test_a_frame_tonight_keeps_the_camera_inputs_and_the_rollover_reads_once(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A frame tonight is a cache hit; an older night or the rollover reads."""
    monkeypatch.setattr(library_inputs, "_SKY_MODEL_CACHE", library_inputs.VersionedCache())
    monkeypatch.setattr(library_inputs, "_CAMERA_OBSERVATIONS_CACHE", library_inputs.VersionedCache())
    reads: list[str] = []
    fits: list[str] = []
    original = LibraryInputs._read_camera_observations

    def counted_read(self: LibraryInputs, camera: str, **keywords: Any) -> list[FrameObservation]:
        """Count the read and do it.

        Returns
        -------
        observations : `list` [`FrameObservation`]
            The observations.
        """
        reads.append(camera)
        return original(self, camera, **keywords)

    def counted_fit(self: LibraryInputs, setting: CaptureSetting, key: str) -> tuple[None, str]:
        """Count the fit and give no model.

        Returns
        -------
        outcome : `tuple`
            No model and a reason.
        """
        fits.append(key)
        return None, "made up"

    monkeypatch.setattr(LibraryInputs, "_read_camera_observations", counted_read)
    monkeypatch.setattr(LibraryInputs, "_fit_sky_model", counted_fit)
    target = make_target(STAR, 4)
    library = attach_library_versions(FakeLibrary([target], make_rows(target, REVIEWED)), config)
    tonight = _local_evening(REVIEWED)

    def visit(now: float) -> list[FrameObservation]:
        """Build the camera inputs of one report, as a visit does.

        Returns
        -------
        observations : `list` [`FrameObservation`]
            The camera's observations.
        """
        inputs = LibraryInputs(library, _butler(SITE), config, now=now)
        inputs.sky_model_for(SETTING)
        return inputs.camera_observations(SETTING.camera)

    _write_camera_row(config, SETTING.camera, "run-1", target_id="Other", observing_night_id="2026-09-25")
    first = visit(tonight)
    assert (len(reads), len(fits)) == (1, 1)

    # A same-camera frame tonight, of any target, changes nothing.
    _write_camera_row(config, SETTING.camera, "run-2", target_id="Other", observing_night_id=REVIEWED)
    _write_camera_row(config, SETTING.camera, "run-3", target_id=target.id, observing_night_id=REVIEWED)
    assert visit(tonight) == first
    assert (len(reads), len(fits)) == (1, 1)

    # A frame of a finished night reads and fits again.
    _write_camera_row(config, SETTING.camera, "run-4", target_id="Other", observing_night_id="2026-09-26")
    visit(tonight)
    assert (len(reads), len(fits)) == (2, 2)

    # The night rolls over: tonight's frames count, once.
    next_evening = tonight + 86400.0
    visit(next_evening)
    assert (len(reads), len(fits)) == (3, 3)
    visit(next_evening)
    assert (len(reads), len(fits)) == (3, 3)


def test_a_failed_target_lookup_leaves_a_note_and_is_not_kept(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed lookup is not a missing target, and nothing is kept."""
    from astrometricslib.exceptions import StorageError

    monkeypatch.setattr(library_inputs, "_CAMERA_OBSERVATIONS_CACHE", library_inputs.VersionedCache())
    target = make_target(STAR, 1)
    library = attach_library_versions(FakeLibrary([target], make_rows(target, REVIEWED)), config)
    good_get = library.targets.get
    state = {"fail": True}

    def flaky_get(target_id: str) -> Target | None:
        """Fail while the test says the database is busy.

        Returns
        -------
        target : `Target` or `None`
            The target.

        Raises
        ------
        StorageError
            While the test says the database is busy.
        """
        if state["fail"]:
            raise StorageError("database is locked")
        return good_get(target_id)

    library.targets.get = flaky_get
    inputs = LibraryInputs(library, _butler(SITE), config)
    assert inputs.target(target.id) is None
    assert any("could not be read" in note for note in inputs.notes)

    # A target that is not there leaves no note.
    state["fail"] = False
    quiet = LibraryInputs(library, _butler(SITE), config)
    assert quiet.target("No such target") is None
    assert not quiet.notes

    # A failed lookup inside the camera read marks it incomplete: not kept.
    state["fail"] = True
    first = LibraryInputs(library, _butler(SITE), config)
    first.camera_observations(SETTING.camera)
    assert first.notes
    state["fail"] = False
    second = LibraryInputs(library, _butler(SITE), config)
    assert second.camera_observations(SETTING.camera)
    assert not second.notes


def test_a_frame_row_with_no_night_is_not_a_finished_night(config: AppConfiguration) -> None:
    """A frame row with no night may be from tonight; it is left out."""
    target = make_target(STAR, 2)
    rows = make_rows(target, REVIEWED)
    no_night = [
        row.model_copy(update={"subject": row.subject.model_copy(update={"observing_night_id": None})})
        for row in rows
    ]
    library = attach_library_versions(FakeLibrary([target], no_night), config)
    inputs = LibraryInputs(library, _butler(SITE), config, now=_local_evening("2026-12-31"))
    assert inputs.camera_rows(SETTING.camera) == []
