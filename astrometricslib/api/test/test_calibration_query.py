"""Tests for `calibration.query`: the sets, their counts and their health."""

from pathlib import Path

import pytest

from astrometricslib import Camera, ObservatoryConfiguration, Telescope
from astrometricslib.api.calibration import CalibrationCatalog
from astrometricslib.api.test.calibration_library_support import (
    CAMERA,
    CAMERA_HEADER_NAME,
    FRAMES_PER_SET,
    flat_folder,
    make_catalog,
    write_bias,
    write_dark,
    write_flat,
)
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.pipelines.stacking import calibration_catalog, calibration_changes
from astrometricslib.pipelines.stacking.pre_processing import flat_calibration


@pytest.fixture
def catalog(tmp_path: Path) -> CalibrationCatalog:
    """Make a catalog over 12 biases and 12 darks, measured.

    The last dark has a bright band across its top third.

    Returns
    -------
    catalog : `CalibrationCatalog`
        The catalog.
    """
    for index in range(FRAMES_PER_SET):
        write_bias(tmp_path / "frames" / "biases" / f"Bias_{index}.fits", index)
        band = 80.0 if index == FRAMES_PER_SET - 1 else 0.0
        write_dark(tmp_path / "frames" / "darks" / f"Dark_{index}.fits", 100 + index, band)
    catalog = make_catalog(tmp_path)
    catalog.frames.reindex()
    return catalog


def _statuses(calibration_set: object) -> dict[str, GateStatus]:
    """Index the checks of one set by name.

    Returns
    -------
    statuses : `dict`
        Check name to status.
    """
    return {check.name: check.status for check in calibration_set.checks}


def _equipment(camera: str, telescope: str) -> ObservatoryConfiguration:
    """Make one set of equipment.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        The equipment.
    """
    return ObservatoryConfiguration(
        name="test",
        telescope=Telescope(id="scope", name=telescope, focal_length_mm=400),
        camera=Camera(
            id="camera", name=camera, pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008
        ),
    )


def test_a_measured_bias_set_is_good_and_carries_its_settings(catalog: CalibrationCatalog) -> None:
    """Twelve clean biases at the profile level and noise pass."""
    (bias,) = catalog.query("bias")
    assert (bias.kind, bias.camera, bias.gain, bias.offset, bias.binning) == ("bias", CAMERA, 0, 10, 1)
    assert (bias.exposure_s, bias.sensor_temperature_c, bias.filter, bias.telescope) == (None,) * 4
    assert bias.frame_count == bias.measured_frame_count == FRAMES_PER_SET
    assert (bias.status, bias.reason) == ("good", "No problem found.")
    assert set(_statuses(bias).values()) == {GateStatus.PASSED}


def test_the_light_struck_dark_is_found_and_the_set_warns(catalog: CalibrationCatalog) -> None:
    """The dark with the bright band fails the light leak check."""
    (dark,) = catalog.query("dark")
    assert dark.status == "warning"
    assert _statuses(dark)["dark_light_leak"] is GateStatus.FAILED
    assert [Path(concern.path).name for concern in dark.frames_of_concern] == [
        f"Dark_{FRAMES_PER_SET - 1}.fits"
    ]
    assert dark.exposure_s == pytest.approx(30.0)
    assert dark.sensor_temperature_c == pytest.approx(-9.0)


def test_the_page_lists_darks_first_and_a_limit_of_zero_only_counts(
    catalog: CalibrationCatalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The total counts every set; nothing is judged for a mere count."""
    assert [row.kind for row in catalog.query()] == ["dark", "bias"]
    page = catalog.query(limit=1)
    assert (len(page), page.total, page.next_offset) == (1, 2, 1)
    assert catalog.query(offset=1)[0].kind == "bias"

    monkeypatch.setattr(calibration_catalog, "_judged_sets", lambda *_: pytest.fail("judged"))
    assert (len(catalog.query(limit=0)), catalog.query(limit=0).total) == (0, 2)


def test_an_unknown_kind_is_refused(catalog: CalibrationCatalog) -> None:
    """Only dark, bias and flat are kinds."""
    with pytest.raises(InvalidArgumentError, match="kind must be one of"):
        catalog.query("lamp")  # ty: ignore[invalid-argument-type]


def test_a_configuration_picks_its_camera_and_for_flats_its_telescope(
    catalog: CalibrationCatalog, tmp_path: Path
) -> None:
    """Any spelling of the camera matches. Darks have no telescope."""
    write_flat(flat_folder(tmp_path) / "flat.fits", 1)
    catalog.frames.reindex("flat")
    mine = _equipment(CAMERA_HEADER_NAME, "scope")
    assert [row.kind for row in catalog.query(configuration=mine)] == ["dark", "bias", "flat"]
    other_scope = _equipment(CAMERA, "Other scope")
    assert [row.kind for row in catalog.query(configuration=other_scope)] == ["dark", "bias"]
    assert catalog.query(configuration=_equipment("Other camera", "Scope")).total == 0


def test_frames_that_are_not_measured_leave_the_set_not_checked(
    catalog: CalibrationCatalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A set with no numbers is "not_checked", and says what to do."""
    monkeypatch.setattr(calibration_changes, "_measure", lambda *_: set())
    write_bias(tmp_path / "frames" / "biases" / "Bias_new.fits", 500)
    for index in range(3):
        write_flat(flat_folder(tmp_path) / f"flat_{index}.fits", index)
    fresh = make_catalog(tmp_path)
    fresh.frames.reindex()

    (bias,) = fresh.query("bias")
    assert bias.measured_frame_count == FRAMES_PER_SET
    assert "1 of 13 frame(s) are not measured yet" in bias.reason
    (flat,) = fresh.query("flat")
    assert (flat.status, flat.measured_frame_count, flat.frame_count) == ("not_checked", 0, 3)
    assert "has been measured yet; read the calibration folders again" in flat.reason

    quality = tmp_path / "library" / "astrometrics.db"
    quality.unlink()
    (dark,) = make_catalog(tmp_path).query("dark")
    assert dark.status == "not_checked"
    assert "none of the 12 dark frame(s) has been measured yet" in dark.reason


def test_an_unchanged_library_is_judged_once(
    catalog: CalibrationCatalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The judgement is kept until a frame or a stored number changes."""
    calls: list[str] = []
    judge = calibration_catalog._judge_dark_or_bias_sets

    def counted(library: object, config: object, kind: str, groups: list) -> list:
        """Count the call and judge.

        Returns
        -------
        sets : `list`
            The judgement.
        """
        calls.append(kind)
        return judge(library, config, kind, groups)

    monkeypatch.setattr(calibration_catalog, "_judge_dark_or_bias_sets", counted)
    first = catalog.query("bias")
    assert catalog.query("bias") == first
    assert calls == ["bias"]

    write_bias(tmp_path / "frames" / "biases" / "Bias_new.fits", 999)
    catalog.frames.reindex("bias")
    (grown,) = catalog.query("bias")
    assert calls == ["bias", "bias"]
    assert grown.frame_count == grown.measured_frame_count == FRAMES_PER_SET + 1


def test_flats_are_measured_once_per_set_and_a_query_opens_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two filters are two sets. Their numbers survive a restart."""
    for index in range(6):
        write_flat(flat_folder(tmp_path) / f"flat_{index}.fits", index)
        write_flat(flat_folder(tmp_path, "SPEC") / f"flat_{index}.fits", 40 + index, "Spectroscopy", 0.02)
    report = make_catalog(tmp_path).frames.reindex("flat")
    assert len(report.added) == 12

    def fail(*_: object, **__: object) -> None:
        """Fail the test: no flat may be read again."""
        pytest.fail("a flat was read")

    monkeypatch.setattr(calibration_changes, "assess_flats", fail)
    catalog = make_catalog(tmp_path)
    sets = {row.filter: row for row in catalog.query("flat")}
    assert sets[FilterType.L].status == "good"
    assert sets[FilterType.L].telescope == "Scope"
    assert sets[FilterType.SPEC].status == "warning"
    assert "faint" in sets[FilterType.SPEC].reason
    assert catalog.frames.reindex("flat").updated == []


def test_a_changed_limit_or_file_asks_for_a_new_flat_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stored flat numbers hold only for the same frames and limits."""
    paths = [write_flat(flat_folder(tmp_path) / f"flat_{index}.fits", index) for index in range(3)]
    catalog = make_catalog(tmp_path)
    catalog.frames.reindex("flat")

    write_flat(Path(paths[0]), 77, level=0.02)
    assert catalog.frames.reindex("flat").updated == sorted(paths)

    basis = flat_calibration.assessment_basis
    monkeypatch.setattr(calibration_catalog, "assessment_basis", lambda camera: basis(camera) + " changed")
    (flat,) = catalog.query("flat")
    assert flat.status == "not_checked"
    assert "a limit or the camera profile changed" in flat.reason
