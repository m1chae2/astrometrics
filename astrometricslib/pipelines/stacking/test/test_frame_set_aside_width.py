"""Tests for the wide-stars rule of the set-aside step.

A frame whose star width is far above the typical width of the target's
frames (same camera, optic and filter, every session) is set aside. Each test
builds its own made-up frame records and measurements, so no FITS data is
read. The limit itself was derived from stored measurements (see STK-65 in
`validation/stacking.md`).
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
    find_frames_to_set_aside,
    judge_batch,
    judge_batch_with_notes,
    typical_star_width,
)

NIGHT_SECONDS = 86400.0
"""Time between two made-up sessions, well over the session gap."""


def make_frame(
    path: Path | str, timestamp: float, camera: str = "Camera A", filter_name: str = "Luminance"
) -> SimpleNamespace:
    """Build a stand-in frame record with the fields the step reads.

    Returns
    -------
    frame : `SimpleNamespace`
        A frame with ``path``, ``timestamp``, ``camera``, ``filter``,
        ``exposure_s``, ``gain`` and ``focal_length_mm``.
    """
    return SimpleNamespace(
        path=str(path),
        timestamp=timestamp,
        camera=camera,
        filter=SimpleNamespace(value=filter_name),
        exposure_s=120.0,
        role="LIGHT",
        gain=100,
        focal_length_mm=405.0,
    )


def make_measurement(path: Path | str, width: float | None, stars: int = 3400) -> dict[str, Any]:
    """Build the measurement dictionary of one round, clear frame.

    Returns
    -------
    measurement : `dict`
        ``path``, ``star_count``, ``star_elongation``, ``star_width_px`` and
        ``sky_median_adu``.
    """
    return {
        "path": str(path),
        "star_count": stars,
        "star_elongation": 1.05,
        "star_width_px": width,
        "sky_median_adu": 1400.0,
    }


def width_batch(widths: list[float | None]) -> list[dict[str, Any]]:
    """Build the measurements of one session with the given star widths.

    Returns
    -------
    measurements : `list` [`dict`]
        One entry per width, in order.
    """
    return [make_measurement(f"frame_{index:03d}.fits", width) for index, width in enumerate(widths)]


def sessions(
    tmp_path: Path, widths_by_session: list[list[float]], camera: str = "Camera A"
) -> tuple[list, dict]:
    """Build frames and measurements for several sessions, one per night.

    Returns
    -------
    frames : `list`
        Frame records, a night apart per session.
    measurements : `dict` [`str`, `dict`]
        The measurement of each frame, by path.
    """
    frames = []
    measurements = {}
    for night, widths in enumerate(widths_by_session):
        for index, width in enumerate(widths):
            frame = make_frame(
                tmp_path / f"n{night}_f{index:02d}.fits", night * NIGHT_SECONDS + 120.0 * index, camera
            )
            frames.append(frame)
            measurements[frame.path] = make_measurement(frame.path, width)
    return frames, measurements


def moved_names(report: frame_set_aside.SetAsideReport) -> set[str]:
    """Name the frames a report would move.

    Returns
    -------
    names : `set` [`str`]
        The file names.
    """
    return {Path(decision.path).name for decision in report.moved}


def test_a_blurry_night_among_sharp_nights_is_set_aside(tmp_path: Path) -> None:
    """Eight frames of twice the usual width move beside 20 sharp ones."""
    sharp = [2.0 + 0.02 * index for index in range(20)]
    blurry = [4.0 + 0.1 * index for index in range(8)]
    frames, measurements = sessions(tmp_path, [sharp, blurry])

    report = find_frames_to_set_aside(frames, measure=lambda path: dict(measurements[path]))

    assert moved_names(report) == {f"n1_f{index:02d}.fits" for index in range(8)}
    assert {decision.kind for decision in report.moved} == {"out_of_focus"}
    assert all([finding.rule for finding in decision.findings] == ["wide_stars"] for decision in report.moved)


def test_the_reason_gives_the_width_the_typical_width_and_the_limit() -> None:
    """The reason names the frame's width, the typical width and the limit."""
    measurements = width_batch([2.0] * 11 + [4.0])

    decisions = judge_batch(measurements)

    assert [decision.path for decision in decisions] == ["frame_011.fits"]
    assert decisions[0].reason == "Stars wide: 4.00 px against a typical 2.00 px, limit 3.20 px"


def test_a_uniformly_soft_night_alone_loses_no_frame(tmp_path: Path) -> None:
    """A session soft all through is its own comparison, so none moves."""
    soft = [6.0 + 0.05 * index for index in range(30)]
    frames, measurements = sessions(tmp_path, [soft])

    report = find_frames_to_set_aside(frames, measure=lambda path: dict(measurements[path]))

    assert report.moved == []


def test_soft_nights_that_agree_with_each_other_lose_no_frame(tmp_path: Path) -> None:
    """Several soft nights, none sharper than the others, all stay."""
    frames, measurements = sessions(
        tmp_path, [[5.0 + 0.1 * index for index in range(10)], [5.5 + 0.1 * index for index in range(10)]]
    )

    report = find_frames_to_set_aside(frames, measure=lambda path: dict(measurements[path]))

    assert report.moved == []


def test_a_single_wide_frame_in_one_session_is_set_aside(tmp_path: Path) -> None:
    """In one session, a frame far wider than its neighbours moves."""
    frames, measurements = sessions(tmp_path, [[2.0] * 11 + [3.6]])

    report = find_frames_to_set_aside(frames, measure=lambda path: dict(measurements[path]))

    assert moved_names(report) == {"n0_f11.fits"}


def test_another_camera_is_not_the_comparison_set(tmp_path: Path) -> None:
    """Sharp frames of another camera do not blur this camera's night."""
    sharp_frames, sharp_measurements = sessions(tmp_path / "a", [[2.0] * 20], camera="Camera B")
    soft_frames, soft_measurements = sessions(tmp_path / "b", [[5.0] * 10], camera="Camera A")
    measurements = {**sharp_measurements, **soft_measurements}

    report = find_frames_to_set_aside(
        [*sharp_frames, *soft_frames], measure=lambda path: dict(measurements[path])
    )

    assert report.moved == []


def test_a_batch_too_small_to_judge_is_left_alone(tmp_path: Path) -> None:
    """Five wide frames are too few to judge, with or without the rule."""
    sharp = [2.0] * 20
    wide = [6.0] * 5
    frames, measurements = sessions(tmp_path, [sharp, wide])

    report = find_frames_to_set_aside(frames, measure=lambda path: dict(measurements[path]))

    assert report.moved == []
    assert report.batches_too_small == 1


def test_fewer_than_eight_known_widths_give_no_typical_width() -> None:
    """The typical width needs the same fewest frames as the other rules."""
    assert typical_star_width([2.0] * 7 + [None] * 5) is None
    assert typical_star_width([2.0] * 8 + [None]) == pytest.approx(2.0)


def test_a_batch_with_too_few_widths_is_not_judged_for_width_and_says_so() -> None:
    """Missing widths are noted, and a wide frame among them is not moved."""
    measurements = width_batch([2.0] * 5 + [None] * 6 + [9.0])

    decisions, notes = judge_batch_with_notes(measurements)

    assert decisions == []
    assert any("6 of 12 frames have no star width" in note for note in notes)


def test_a_batch_with_no_width_key_is_not_judged_for_width_and_adds_no_note() -> None:
    """A measurement made without widths (the older shape) raises no note."""
    measurements = [
        {key: value for key, value in m.items() if key != "star_width_px"} for m in width_batch([2.0] * 12)
    ]

    decisions, notes = judge_batch_with_notes(measurements)

    assert decisions == []
    assert not any("star width" in note for note in notes)


def test_a_batch_too_small_to_judge_is_not_judged_for_width() -> None:
    """Fewer frames than the minimum are left alone, however wide they are."""
    assert judge_batch(width_batch([2.0] * 6 + [9.0])) == []


def test_a_frame_that_is_wide_and_trailed_lists_both_rules() -> None:
    """The frame's findings keep the order of the rules, trailed first."""
    measurements = width_batch([2.0] * 11 + [4.0])
    measurements[11]["star_elongation"] = 1.9

    decisions = judge_batch(measurements)

    assert [finding.rule for finding in decisions[0].findings] == ["trailed", "wide_stars"]
    assert decisions[0].reason.startswith("Stars trailed: elongation 1.90, limit 1.32; Stars wide: 4.00 px")


def test_a_frame_that_is_wide_and_trailed_is_stored_as_trailed() -> None:
    """The first rule decides the kind, and the trailed rule is tried first."""
    measurements = width_batch([2.0] * 11 + [4.0])
    measurements[11]["star_elongation"] = 1.9

    decisions = judge_batch(measurements)

    assert decisions[0].kind == "trailed"
    assert "Stars wide" in decisions[0].reason


def test_an_out_of_focus_kind_reads_back_from_its_action_text() -> None:
    """The stored action text of an out-of-focus frame reads back its kind."""
    text = frame_set_aside.set_aside_action_text("out_of_focus", "Stars wide: 4.00 px")

    assert frame_set_aside.parse_set_aside_action(text) == ("out_of_focus", "Stars wide: 4.00 px")


def test_an_old_stored_kind_still_reads_back() -> None:
    """A record written before the out-of-focus kind keeps its old kind."""
    text = frame_set_aside.set_aside_action_text("trailed", "Stars wide: 4.00 px")

    assert frame_set_aside.parse_set_aside_action(text) == ("trailed", "Stars wide: 4.00 px")


def test_a_wide_frame_with_few_stars_is_one_decision_with_both_reasons() -> None:
    """Cloud and wide stars on one frame give one decision, not two."""
    measurements = width_batch([2.0] * 11 + [4.0])
    measurements[11]["star_count"] = 900
    measurements[11]["sky_median_adu"] = 3500.0

    decisions = judge_batch(measurements)

    assert len(decisions) == 1
    assert [finding.rule for finding in decisions[0].findings] == ["wide_stars", "few_stars"]
    assert decisions[0].kind == "out_of_focus"


def test_a_frame_just_under_the_limit_stays() -> None:
    """A width at 1.55 times the typical stays; at 1.65 times it moves."""
    ratio = frame_set_aside.WIDTH_OUTLIER_RATIO.default
    assert 1.55 < ratio < 1.65
    assert judge_batch(width_batch([2.0] * 11 + [3.1])) == []
    assert len(judge_batch(width_batch([2.0] * 11 + [3.3]))) == 1


def test_the_warning_counts_wide_stars_in_words() -> None:
    """A batch with many wide frames warns in words."""
    measurements = width_batch([2.0] * 8 + [4.0] * 3)

    decisions = judge_batch(measurements)

    assert frame_set_aside.describe_many_set_aside(decisions, len(measurements)) == (
        "3 of 11 frames set aside: 3 wide stars"
    )


def test_the_measurer_reads_the_stored_width_beside_the_stored_elongation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A frame with stored rows is not fitted again; its width is stored."""
    path = "/library/lights/T/T_Light_001.fits"
    subject = frame_set_aside.frame_subject_id(path, "T")
    monkeypatch.setattr(frame_set_aside, "stored_star_elongations", lambda target_id: {subject: 1.1})
    monkeypatch.setattr(frame_set_aside, "stored_star_widths", lambda target_id: {subject: 2.4})
    monkeypatch.setattr(
        frame_set_aside.raw_frame_check, "measure_raw_frame", lambda frame_path: {"camera": "X"}
    )
    monkeypatch.setattr(
        frame_set_aside,
        "measure_star_profile_planes",
        lambda *_: pytest.fail("a stored frame must not be fitted again"),
    )

    measurement = frame_set_aside.make_set_aside_measurer("T")(path)

    assert measurement["star_width_px"] == pytest.approx(2.4)
    assert measurement["star_elongation"] == pytest.approx(1.1)
    assert measurement["elongation_source"] == "stored"


def test_the_measurer_takes_the_width_of_the_fit_it_makes(monkeypatch: pytest.MonkeyPatch) -> None:
    """A frame with no stored rows gets its width from the planes it fits."""
    results = [
        ("R", SimpleNamespace(elongation=1.1, width_px=2.0), ""),
        ("G", SimpleNamespace(elongation=1.2, width_px=2.6), ""),
        ("B", SimpleNamespace(elongation=1.3, width_px=3.0), ""),
    ]
    monkeypatch.setattr(frame_set_aside, "stored_star_elongations", lambda target_id: {})
    monkeypatch.setattr(frame_set_aside, "stored_star_widths", lambda target_id: {})
    monkeypatch.setattr(
        frame_set_aside.raw_frame_check, "measure_raw_frame", lambda frame_path: {"camera": "X"}
    )
    monkeypatch.setattr(frame_set_aside, "measure_star_profile_planes", lambda *_: results)

    measurement = frame_set_aside.make_set_aside_measurer("T")("/library/lights/T/T_Light_002.fits")

    assert measurement["star_width_px"] == pytest.approx(2.6)
    assert measurement["elongation_source"] == "measured"
