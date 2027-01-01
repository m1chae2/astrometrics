"""Purpose: Tests for the calibration problems that go on the checklist.

Description: Builds one target with stored rows and a small calibration
library, and checks each of the four problems, their order, and that missing
or outdated measurements give no item.
"""

import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import CaptureSetting, Stack, Target
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject
from astrometricslib.exceptions import StorageError
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.reports import (
    LimitTier,
    MeasurementStatus,
    QualityLimit,
    QualityMeasurement,
    SubjectLevel,
)
from wayfindinglib.models.planning.observation_schedule import ChecklistItem
from wayfindinglib.shared.calibration_checklist import (
    BIAS_ZERO_PIXEL_CHECK,
    CHECKLIST_PURPOSES,
    DARK_ZERO_PIXEL_CHECK,
    EMPTY_APERTURE_NOISE_METRIC,
    FLAT_FRAME_COUNT_METRIC,
    FLAT_NOISE_FRACTION_METRIC,
    FLAT_NOISE_IN_APERTURE_METRIC,
    FRAME_WEIGHT_METRIC,
    FRAMES_STACKED_METRIC,
    PINNED_METRIC_VERSIONS,
    RAW_FRAME_CLIPPING_CHECK,
    CalibrationChecklist,
)
from wayfindinglib.test.calibration_support import stacker_match
from wayfindinglib.test.observatory_support import equipment_of
from wayfindinglib.test.plain_wording_support import banned_terms_in, sentences_of

SETTING = CaptureSetting(
    camera="Cam-A",
    telescope="Scope",
    filter_name="Luminance",
    exposure_s=60.0,
    gain=100,
    offset=10,
    binning=1,
)
DARK = SimpleNamespace(
    camera="cam a",
    gain="100",
    offset="10",
    binning="1x1",
    sensor_temperature_c=-10.0,
    exposure_s=60.0,
    filter=None,
    frame_count=20,
)
FLAT = SimpleNamespace(
    camera="Cam A",
    gain=100,
    offset=10,
    binning=1,
    sensor_temperature_c=None,
    exposure_s=2.0,
    filter="luminance",
    frame_count=30,
)
FRAME = "/lib/lights/M 81/a.fits"
STACK = "/lib/stacks/lights/M 81/stack.fits"
TARGET = Target(
    id="M 81",
    frames=[
        make_frame(
            path=FRAME,
            configuration_id="Scope",
            camera="Cam-A",
            filter="Luminance",
            exposure_s=60.0,
            gain=100,
            offset=10,
            binning=1,
            sensor_temperature_c=-10.4,
            star_width_px=2.0,
        )
    ],
    stacks=[Stack(stacked_image=STACK, configuration_id="Scope")],
)
MEASURED_AT = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)


def _row(
    metric: str, value: float, *, subject: str = STACK, failed: bool = False, **changes: Any
) -> QualityMeasurement:
    """Build one stored row of the target.

    Returns
    -------
    row : `QualityMeasurement`
        A row of the stack, or of the frame for the path of the frame.
    """
    is_frame = subject == FRAME
    limit = QualityLimit(value=0.0, unit="", tier=LimitTier.DESIGN_ESTIMATE, derivation="made up")
    fields: dict[str, Any] = {
        "metric": metric,
        "definition_version": PINNED_METRIC_VERSIONS.get(metric, 1),
        "subject": QualitySubject(
            level=SubjectLevel.FRAME if is_frame else SubjectLevel.STACK,
            subject_id=TARGET._frame_subject_id(subject),
            target_id=TARGET.id,
        ),
        "status": MeasurementStatus.MEASURED,
        "value": value,
        "origin": MeasurementOrigin.MEASURED,
        "run_id": "run",
        "measured_at": MEASURED_AT,
        "row_id": 1,
        **({"check_outcome": "failed", "check_limit": limit} if failed else {}),
    }
    return QualityMeasurement(**{**fields, **changes})


STACK_ROWS = [_row(FRAMES_STACKED_METRIC, 1.0), _row(FRAME_WEIGHT_METRIC, 1.0, subject=FRAME)]
"""The rows that say which frame the stack holds, and its setting."""


def _query_of(rows: list[QualityMeasurement]) -> Callable[..., list[QualityMeasurement]]:
    """Build a measurement query over some rows.

    Returns
    -------
    query : `~collections.abc.Callable`
        Gives the rows of a level, and of a metric when one is named.
    """
    return lambda *, level, metric=None, **_filters: [
        row for row in rows if row.subject.level == level and metric in (None, row.metric)
    ]


def _items(*rows: QualityMeasurement, dark: Any = DARK, flat: Any = FLAT) -> list[ChecklistItem]:
    """List the problems of the target.

    Returns
    -------
    items : `list` [`ChecklistItem`]
        The items. Their wording is checked on the way.
    """
    library = SimpleNamespace(
        quality=SimpleNamespace(records=SimpleNamespace(query=_query_of([*STACK_ROWS, *rows]))),
        equipment=equipment_of("Scope"),
        calibration=SimpleNamespace(match=stacker_match(Path(tempfile.mkdtemp()), [dark], [flat])),
        config=SimpleNamespace(get_minimum_calibration_frames=lambda: 3),
    )
    items = CalibrationChecklist(library).items_for(TARGET)
    for item in items:
        assert item.rule in CHECKLIST_PURPOSES
        assert not banned_terms_in(item.label), item.label
        assert len(sentences_of(item.label)) <= 2, item.label
    return items


def test_a_fitting_dark_and_flat_leave_nothing_to_do() -> None:
    """Names, numbers and temperatures are compared, not their spelling."""
    assert _items() == []


@pytest.mark.parametrize(
    "change",
    [
        {"gain": 0},
        {"exposure_s": 120.0},
        {"sensor_temperature_c": 5.0},
        {"frame_count": 0},
        {"frame_count": 1},
    ],
)
def test_a_missing_dark_names_the_settings_to_take(change: dict[str, float]) -> None:
    """The item asks for the light frames' settings and temperature."""
    [item] = _items(dark=SimpleNamespace(**{**vars(DARK), **change}))
    assert (item.rule, item.capture_setting) == ("calibration_gap", SETTING)
    assert item.label == (
        "No darks in your library match these frames, so the calibration may be off. "
        "Take new ones at gain 100, offset 10, bin 1, 60 s, -10 C."
    )


def test_a_missing_flat_names_the_filter() -> None:
    """A flat of another filter does not fit."""
    [item] = _items(flat=SimpleNamespace(**{**vars(FLAT), "filter": "R"}))
    assert item.label.endswith("Take new ones at gain 100, offset 10, bin 1, filter Luminance.")


def test_a_flat_that_adds_noise_asks_for_more_flats() -> None:
    """A fifth of the noise is 4% of the variance: four times as many."""
    [item] = _items(
        _row(FLAT_NOISE_IN_APERTURE_METRIC, 2.0),
        _row(EMPTY_APERTURE_NOISE_METRIC, 10.0),
        _row(FLAT_FRAME_COUNT_METRIC, 20.0),
    )
    assert (item.rule, item.capture_setting) == ("flat_noise_limits_stack", SETTING)
    assert "roughly 20% as much noise" in item.label
    assert item.label.endswith("Take 61 more flats.") or item.label.endswith("Take 60 more flats.")


def test_a_noisy_master_flat_asks_for_more_flats() -> None:
    """Twice the limit needs four times as many flats."""
    [item] = _items(_row(FLAT_NOISE_FRACTION_METRIC, 0.01), _row(FLAT_FRAME_COUNT_METRIC, 20.0))
    assert item.rule == "master_flat_noisy"
    assert item.label.endswith("1.00% against a limit of 0.5%. Take 60 more flats.")
    assert _items(_row(FLAT_NOISE_FRACTION_METRIC, 0.01)) == []


def test_a_failed_check_of_the_darks_asks_for_new_ones() -> None:
    """The offset advice goes when the light frames have it already."""
    [item] = _items(_row(DARK_ZERO_PIXEL_CHECK, 0.4, failed=True))
    assert item.rule == "retake_bad_calibration_set"
    assert "about 40% of the pixels" in item.label
    assert item.label.endswith("Take new dark frames, with the camera offset raised.")
    [item] = _items(
        _row(DARK_ZERO_PIXEL_CHECK, 0.4, failed=True), _row(RAW_FRAME_CLIPPING_CHECK, 0.4, failed=True)
    )
    assert item.label.endswith("Take new dark frames.")


def test_an_older_stack_keeps_its_advice() -> None:
    """A failure of the checks' first version still counts."""
    [item] = _items(_row(DARK_ZERO_PIXEL_CHECK, 0.4, failed=True, definition_version=1))
    assert "about 40% of the pixels" in item.label


def test_several_faults_make_one_item() -> None:
    """Each fault is named once."""
    [item] = _items(
        _row(DARK_ZERO_PIXEL_CHECK, 0.4, failed=True), _row(BIAS_ZERO_PIXEL_CHECK, 0.3, failed=True)
    )
    assert "dark frames lost" in item.label and "bias frames lost" in item.label


def test_only_the_newest_row_of_the_present_version_counts() -> None:
    """A newer good row, or an outdated bad one, gives no item."""
    count = _row(FLAT_FRAME_COUNT_METRIC, 20.0)
    bad = _row(FLAT_NOISE_FRACTION_METRIC, 0.01)
    good = _row(FLAT_NOISE_FRACTION_METRIC, 0.001, measured_at=MEASURED_AT.replace(day=2))
    assert _items(count, good, bad) == []
    assert _items(count, _row(FLAT_NOISE_FRACTION_METRIC, 0.01, definition_version=99)) == []


def test_a_stack_of_one_exposure_length_belongs_to_the_setting_with_it() -> None:
    """Its id names the length. One that fits no setting stays unplaced."""
    group = [("60", SETTING), ("5", None)]
    for seconds, setting in group:
        subject = f"/lib/stacks/lights/M 81/stack.fits#group-1-{seconds}s"
        [item] = _items(
            _row(FLAT_NOISE_FRACTION_METRIC, 0.01, subject=subject),
            _row(FLAT_FRAME_COUNT_METRIC, 20.0, subject=subject),
        )
        assert item.capture_setting == setting


def test_the_flat_that_limits_a_stack_comes_first() -> None:
    """The other problems follow by name."""
    items = _items(
        _row(FLAT_NOISE_IN_APERTURE_METRIC, 2.0),
        _row(EMPTY_APERTURE_NOISE_METRIC, 10.0),
        _row(FLAT_FRAME_COUNT_METRIC, 20.0),
        _row(FLAT_NOISE_FRACTION_METRIC, 0.01),
        _row(DARK_ZERO_PIXEL_CHECK, 0.4, failed=True),
        dark=SimpleNamespace(**{**vars(DARK), "gain": 0}),
    )
    assert [item.rule for item in items] == list(CHECKLIST_PURPOSES)


def test_an_unreadable_calibration_library_is_no_gap() -> None:
    """Nothing is asked for when the darks and flats cannot be listed."""

    def fail(_settings: list) -> None:
        """Fail like a library that is busy.

        Raises
        ------
        StorageError
            Always.
        """
        raise StorageError("busy")

    library = SimpleNamespace(
        quality=SimpleNamespace(records=SimpleNamespace(query=_query_of(STACK_ROWS))),
        equipment=equipment_of("Scope"),
        calibration=SimpleNamespace(match=fail),
    )
    assert CalibrationChecklist(library).items_for(TARGET) == []


def test_a_flat_taken_with_no_filter_does_not_fit_luminance_frames() -> None:
    """The two are different light paths."""
    [item] = _items(flat=SimpleNamespace(**{**vars(FLAT), "filter": "None"}))

    assert item.rule == "calibration_gap"
