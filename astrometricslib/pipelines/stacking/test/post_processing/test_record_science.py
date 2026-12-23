"""Tests for the measurements of the expected noise and the flat.

Each builder must emit every metric it declares, mark estimated and unmeasured
inputs honestly, and give a reason for every value it cannot store. The
joining code (`compute_expected_noise`, `compute_stack_science`) is tested
with a fake store, camera profile and diagnostics, including its failure
paths: no failure may stop a stack or drop the other rows.
"""

from datetime import UTC, datetime
from typing import Any

import pytest

from astrometricslib.models.camera_profile import ProvenancedValue, ProvenanceKind, ValueProvenance
from astrometricslib.models.quality.measurement import (
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.quality.frame_measurement import frame_subject_id
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.stacking.post_processing.expected_noise import (
    ExpectedNoise,
    ExpectedNoiseOutcome,
)
from astrometricslib.pipelines.stacking.post_processing.flat_noise_contribution import (
    FlatNoiseContribution,
    FlatNoiseOutcome,
)
from astrometricslib.pipelines.stacking.post_processing.record_science import (
    CLIPPED_EXPOSURE_GROUPS_REASON,
    SPECTRAL_STACK_REASON,
    compute_expected_noise,
    compute_stack_science,
    expected_noise_measurements,
    flat_noise_measurements,
    science_measurements,
)
from astrometricslib.pipelines.stacking.post_processing.stack_membership import (
    StackMember,
    StackMembership,
)
from astrometricslib.pipelines.stacking.post_processing.stack_noise import StackNoiseOutcome

CONTEXT = PipelineRunContext(
    "M 99", "stacking", "1.3.0", "job-1", "job-1", datetime(2026, 10, 22, tzinfo=UTC)
)
SUBJECT = QualitySubject(level=SubjectLevel.STACK, subjectId="M 99/stack.fits", targetId="M 99")


def _expected(assumed_reason: str = "") -> ExpectedNoiseOutcome:
    """Build an expected-noise result.

    Parameters
    ----------
    assumed_reason : `str`, optional
        Why the numbers are assumed.

    Returns
    -------
    outcome : `ExpectedNoiseOutcome`
        A result for two frames.
    """
    return ExpectedNoiseOutcome(ExpectedNoise(1e-4, 5e-5, 1.1e-4, 59.4, 1 / 65535, 2, 0.006, assumed_reason))


def test_the_expected_noise_stores_one_row_and_never_the_ratio() -> None:
    """One row: the noise the frames predict."""
    (row,) = expected_noise_measurements(_expected(), CONTEXT, SUBJECT)
    assert row.metric == "stacking.expected_empty_aperture_noise_stack_unit"
    assert row.status == MeasurementStatus.MEASURED and row.sample_count == 2
    assert row.reason == ""


def test_an_assumed_gain_or_sky_makes_every_expected_row_assumed() -> None:
    """The reason names what is assumed."""
    rows = expected_noise_measurements(_expected("the gain is assumed"), CONTEXT, SUBJECT)
    assert all(
        row.status == MeasurementStatus.ASSUMED and row.reason == "the gain is assumed" for row in rows
    )


def test_no_expected_noise_gives_not_measured_rows_with_the_reason() -> None:
    """Every row says why there is no number."""
    rows = expected_noise_measurements(
        ExpectedNoiseOutcome(None, "no stored sky measurement"), CONTEXT, SUBJECT
    )
    assert len(rows) == 1
    assert all(
        row.status == MeasurementStatus.NOT_MEASURED and row.reason == "no stored sky measurement"
        for row in rows
    )


def test_the_flat_row_holds_the_flats_noise_in_an_aperture() -> None:
    """One row, in the units of the stack's noise."""
    outcome = FlatNoiseOutcome(FlatNoiseContribution(0.004, 3e-5, 0.006))
    (row,) = flat_noise_measurements(outcome, CONTEXT, SUBJECT)
    assert row.metric == "stacking.flat_noise_in_aperture_stack_unit"
    assert row.value == pytest.approx(3e-5)


def test_a_stack_without_flats_gives_a_not_measured_flat_row() -> None:
    """The reason names the missing flats."""
    outcome = FlatNoiseOutcome(None, "the stack used no flat frames")
    (row,) = flat_noise_measurements(outcome, CONTEXT, SUBJECT)
    assert row.status == MeasurementStatus.NOT_MEASURED
    assert row.reason == "the stack used no flat frames"


CHECKED_RANGE = 80.0


def _by_metric(rows: list[QualityMeasurement]) -> dict[str, QualityMeasurement]:
    """Index rows by metric name.

    Parameters
    ----------
    rows : `list` of `QualityMeasurement`
        One group's rows.

    Returns
    -------
    index : `dict`
        The rows by metric name.
    """
    return {row.metric: row for row in rows}


def test_without_science_every_value_is_not_measured() -> None:
    """A caller that gathered nothing still gets a row for each metric."""
    rows = science_measurements(None, CONTEXT, SUBJECT)
    # The expected noise, the measured noise over it, and the flat's noise.
    assert [row.status for row in rows] == [MeasurementStatus.NOT_MEASURED] * 3


class _FakeStore:
    """A quality store that answers from a list and counts the questions."""

    def __init__(self, rows: list[QualityMeasurement], fail: bool = False) -> None:
        """Hold the rows to answer with.

        Parameters
        ----------
        rows : `list` of `QualityMeasurement`
            The rows `query` returns.
        fail : `bool`, optional
            Whether `query` raises.
        """
        self.rows = rows
        self.fail = fail
        self.queries = 0

    def query(self, **_keywords: Any) -> list[QualityMeasurement]:
        """Answer a query.

        Returns
        -------
        rows : `list` of `QualityMeasurement`
            The rows given at construction.

        Raises
        ------
        OSError
            When the store was made to fail.
        """
        self.queries += 1
        if self.fail:
            raise OSError("database is locked")
        return self.rows


def _sky_rows(paths: list[str], rate: float = 2.0) -> list[QualityMeasurement]:
    """Build a stored sky rate row for each frame path.

    Parameters
    ----------
    paths : `list` [`str`]
        The frame paths.
    rate : `float`, optional
        The sky rate in electrons per second per pixel.

    Returns
    -------
    rows : `list` of `QualityMeasurement`
        One measured row for each frame, as the measurement job stores it.
    """
    return [
        QualityMeasurement(
            metric="frame.sky_rate_e_per_s_per_px",
            definitionVersion=1,
            subject=QualitySubject(
                level=SubjectLevel.FRAME, subjectId=frame_subject_id(path, "M 99"), targetId="M 99"
            ),
            status=MeasurementStatus.MEASURED,
            value=rate,
            origin="measured",
            pipelineVersion="1",
            runId="r",
            measuredAt=datetime(2026, 10, 1, tzinfo=UTC),
        )
        for path in paths
    ]


def _membership(membership_reason: str = "") -> StackMembership:
    """Build a stack of two 60 s frames with equal weights.

    Parameters
    ----------
    membership_reason : `str`, optional
        Why the member list is uncertain.

    Returns
    -------
    membership : `StackMembership`
        The members.
    """
    frames = [make_frame(path=f"/frames/{name}.fits", exposure_s=60.0, camera="Fake Cam") for name in "ab"]
    return StackMembership(
        tuple(StackMember(frame, 1.0) for frame in frames), membership_reason=membership_reason
    )


def _measured(value: float) -> ProvenancedValue:
    """Build a measured camera profile number.

    Parameters
    ----------
    value : `float`
        The number.

    Returns
    -------
    number : `ProvenancedValue`
        The number, marked as measured.
    """
    return ProvenancedValue(value=value, provenance=ValueProvenance(kind=ProvenanceKind.MEASURED, source="t"))


@pytest.fixture
def fake_profiles(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Replace the camera profile lookup with a fake one.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The patcher.

    Returns
    -------
    configurations : `list`
        The ``configuration`` argument of every profile lookup.
    """
    seen: list[object] = []

    def resolve(camera: object, configuration: object = None) -> str:
        """Record the configuration and return a stand-in profile.

        Returns
        -------
        profile : `str`
            A stand-in.
        """
        seen.append(configuration)
        return "profile"

    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.resolve_camera_profile", resolve
    )
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.look_up_frame_sensor_noise",
        lambda _profile, _frame, **_keywords: (_measured(0.8), _measured(3.8), ""),
    )
    return seen


def test_the_expected_noise_joins_the_stored_sky_with_the_profile_and_uses_the_given_store(
    fake_profiles: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two measured frames give a measured result from the given store."""
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.QualityStore.from_configuration",
        lambda _configuration: pytest.fail("a second store was opened"),
    )
    store = _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"]))
    configuration = object()
    outcome = compute_expected_noise(_membership(), "", "M 99", configuration, store=store)
    assert outcome.result is not None
    assert outcome.result.assumed_reason == ""
    assert outcome.result.frame_count == 2
    # 2 e-/s/px x 60 s = 120 e-; gain 0.8 e-/ADU -> 150 ADU in every frame.
    assert outcome.result.predicted_sky_level == pytest.approx(150.0 / 65535.0)
    assert store.queries == 1
    assert fake_profiles == [configuration, configuration]


def test_a_spectral_stack_gets_no_expected_noise() -> None:
    """A spectral stack's measured noise is not stored, nor is this."""
    outcome = compute_expected_noise(_membership(), "", "M 99", is_spectral=True)
    assert outcome.result is None
    assert outcome.reason == SPECTRAL_STACK_REASON


def _group_entry(paths: list[str], **overrides: Any) -> dict[str, Any]:
    """Build one ``exposure_group_weights`` entry in the stacker's shape.

    Parameters
    ----------
    paths : `list` [`str`]
        The group's frame paths.
    **overrides : `Any`
        Entry values to replace.

    Returns
    -------
    entry : `dict`
        A 60 s group with weight 4, gain 1 and a sky of 2 per second.
    """
    entry: dict[str, Any] = {
        "paths": paths,
        "weight": 4.0,
        "frame_count": len(paths),
        "exposure_s": 60.0,
        "frame_noise_counts": 3.0,
        "gain": 1.0,
        "gain_measured": True,
        "sky_level_per_second": 2.0e-4,
        "stack_weight": None,
        "holds_folded_frames": False,
    }
    entry.update(overrides)
    return entry


def test_a_clipped_stack_gets_no_expected_noise_even_with_one_group() -> None:
    """A non-empty clipped list refuses the prediction, group or not."""
    for diagnostics in (
        {"clipped_exposure_groups": [60.0]},
        {"clipped_exposure_groups": [60.0], "exposure_group_weights": [_group_entry(["a"])]},
    ):
        outcome = compute_expected_noise(_membership(), "", "M 99", diagnostics=diagnostics)
        assert outcome.result is None
        assert outcome.reason == CLIPPED_EXPOSURE_GROUPS_REASON
    rows = expected_noise_measurements(outcome, CONTEXT, SUBJECT)
    assert all(row.status == MeasurementStatus.NOT_MEASURED and row.reason for row in rows)


def test_a_group_stack_with_known_weights_gets_the_group_prediction(fake_profiles: list[object]) -> None:
    """One group, gain 1: the noise equals the plain single-group result."""
    store = _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"]))
    diagnostics = {"exposure_group_weights": [_group_entry(["/frames/a.fits", "/frames/b.fits"], weight=8.0)]}
    membership = StackMembership(tuple(StackMember(member.frame, 4.0) for member in _membership().members))
    group = compute_expected_noise(membership, "", "M 99", store=store, diagnostics=diagnostics)
    plain = compute_expected_noise(_membership(), "", "M 99", store=store)
    assert group.result is not None and plain.result is not None
    assert group.result.sky_noise == pytest.approx(plain.result.sky_noise)
    assert group.result.read_noise == pytest.approx(plain.result.read_noise)
    # The reference sky per second (2e-4) times the mean exposure (60 s).
    assert group.result.predicted_sky_level == pytest.approx(2.0e-4 * 60.0)


def test_group_stack_with_unknown_weights_gives_the_membership_reason(fake_profiles: list[object]) -> None:
    """Unknown weights are not measured, with the membership's reason."""
    frames = _membership().members
    membership = StackMembership(
        tuple(StackMember(member.frame, None) for member in frames),
        weights_reason="the 60 s exposure group holds folded frames of another exposure length",
    )
    diagnostics = {"exposure_group_weights": [_group_entry(["/frames/a.fits", "/frames/b.fits"])]}
    outcome = compute_expected_noise(
        membership,
        "",
        "M 99",
        store=_FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"])),
        diagnostics=diagnostics,
    )
    assert outcome.result is None
    assert outcome.reason == membership.weights_reason


def test_a_group_entry_without_its_facts_or_a_member_in_no_group_gives_a_reason(
    fake_profiles: list[object],
) -> None:
    """A missing fact or an unplaced member is never guessed."""
    store = _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"]))
    membership = StackMembership(tuple(StackMember(member.frame, 1.0) for member in _membership().members))
    bare = {"exposure_group_weights": [{"paths": ["/frames/a.fits", "/frames/b.fits"], "weight": 1.0}]}
    assert "lacks" in compute_expected_noise(membership, "", "M 99", store=store, diagnostics=bare).reason
    unplaced = {"exposure_group_weights": [_group_entry(["/frames/a.fits"])]}
    outcome = compute_expected_noise(membership, "", "M 99", store=store, diagnostics=unplaced)
    assert outcome.result is None
    assert "no combined exposure group" in outcome.reason


def test_an_uncertain_member_list_makes_the_expected_noise_assumed(fake_profiles: list[object]) -> None:
    """Siril stacked fewer frames than candidates: the rows say so."""
    reason = "Siril stacked 1 of 2 candidate frames"
    store = _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"]))
    outcome = compute_expected_noise(_membership(reason), "", "M 99", store=store)
    assert outcome.result is not None
    assert reason in outcome.result.assumed_reason
    rows = expected_noise_measurements(outcome, CONTEXT, SUBJECT)
    assert all(row.status == MeasurementStatus.ASSUMED and reason in row.reason for row in rows)


def test_missing_members_and_missing_sky_rows_give_a_reason(fake_profiles: list[object]) -> None:
    """No members or a missing sky rate gives a reason, not a default."""
    assert compute_expected_noise(None, "members unknown", "M 99").reason == "members unknown"
    store = _FakeStore(_sky_rows(["/frames/a.fits"]))
    outcome = compute_expected_noise(_membership(), "", "M 99", store=store)
    assert outcome.result is None
    assert "quality.frames.record" in outcome.reason


def test_a_store_that_fails_gives_a_reason_and_does_not_raise(fake_profiles: list[object]) -> None:
    """A locked database must not stop a stack or a subset run."""
    outcome = compute_expected_noise(_membership(), "", "M 99", store=_FakeStore([], fail=True))
    assert outcome.result is None
    assert "could not be read" in outcome.reason


def test_a_profile_lookup_that_fails_gives_a_reason_and_does_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A camera profile error becomes a reason, never an exception."""

    def broken(*_arguments: object, **_keywords: object) -> None:
        """Fail like a profile that cannot be parsed.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("bad profile")

    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.resolve_camera_profile", broken
    )
    store = _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"]))
    outcome = compute_expected_noise(_membership(), "", "M 99", store=store)
    assert outcome.result is None
    assert "ValueError" in outcome.reason


def test_the_stack_science_takes_the_sky_level_from_the_noise_step_without_reading_the_file(
    fake_profiles: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The noise step read the plane once; the stack is not read again."""
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.measure_stack_sky_level",
        lambda _path: pytest.fail("the stack was read a second time"),
    )
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.QualityStore.from_configuration",
        lambda _configuration: _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"])),
    )
    science = compute_stack_science(
        "/nowhere/stack.fits",
        0.004,
        1.5,
        _membership(),
        "",
        "M 99",
        {},
        noise=StackNoiseOutcome(None, "no solution", stack_sky_level=0.006),
    )
    assert science.expected_noise.result is not None
    assert science.flat_noise.result is not None
    assert science.flat_noise.result.sky_level == pytest.approx(0.006)


def test_a_stack_the_noise_step_did_not_read_has_its_sky_level_read_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A spectral stack skips the noise step, so the sampled reader is used."""
    reads: list[str] = []
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.measure_stack_sky_level",
        lambda path: reads.append(path) or 0.007,
    )
    science = compute_stack_science(
        "/nowhere/stack.fits", None, None, None, "no members", "M 99", {}, is_spectral=True
    )
    assert reads == ["/nowhere/stack.fits"]
    assert science.expected_noise.reason == SPECTRAL_STACK_REASON


def test_a_failing_flat_step_does_not_drop_the_other_rows(
    fake_profiles: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error in the flat's noise keeps the expected noise."""

    def broken(*_arguments: object) -> None:
        """Fail like a kernel size that cannot be worked out.

        Raises
        ------
        OverflowError
            Always.
        """
        raise OverflowError("cannot convert float infinity to integer")

    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.flat_noise_contribution", broken
    )
    monkeypatch.setattr(
        "astrometricslib.pipelines.stacking.post_processing.record_science.QualityStore.from_configuration",
        lambda _configuration: _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"])),
    )
    science = compute_stack_science(
        "/nowhere/stack.fits",
        0.004,
        1.5,
        _membership(),
        "",
        "M 99",
        {},
        noise=StackNoiseOutcome(None, "x", stack_sky_level=0.006),
    )
    assert science.flat_noise.result is None
    assert "OverflowError" in science.flat_noise.reason
    assert science.expected_noise.result is not None


def test_a_non_finite_blur_width_loses_no_row() -> None:
    """A NaN blur width (it used to raise) loses only the flat row."""
    science = compute_stack_science(
        "/nowhere/stack.fits",
        0.004,
        float("nan"),
        None,
        "no members",
        "M 99",
        {},
        noise=StackNoiseOutcome(None, "x", stack_sky_level=0.006),
    )
    assert science.flat_noise.result is None
    assert "blur width" in science.flat_noise.reason
    assert len(science_measurements(science, CONTEXT, SUBJECT)) == 3


def test_a_folded_member_scale_raises_the_group_noise(fake_profiles: list[object]) -> None:
    """A member's exposure scale reaches the group prediction."""
    store = _FakeStore(_sky_rows(["/frames/a.fits", "/frames/b.fits"]))
    diagnostics = {"exposure_group_weights": [_group_entry(["/frames/a.fits", "/frames/b.fits"], weight=8.0)]}
    frames = _membership().members
    unscaled = StackMembership(tuple(StackMember(member.frame, 4.0) for member in frames))
    scaled = StackMembership(
        tuple(
            StackMember(member.frame, 4.0, exposure_scale=scale)
            for member, scale in zip(frames, (1.0, 2.0), strict=True)
        )
    )
    plain = compute_expected_noise(unscaled, "", "M 99", store=store, diagnostics=diagnostics)
    folded = compute_expected_noise(scaled, "", "M 99", store=store, diagnostics=diagnostics)
    assert plain.result is not None and folded.result is not None
    assert folded.result.read_noise > plain.result.read_noise
    # Two frames with weight 1/2 each: the variance share is (1 + 4) / 4
    # with k = 1 and 2, against (1 + 1) / 4 with k = 1 and 1.
    assert folded.result.read_noise / plain.result.read_noise == pytest.approx((5.0 / 2.0) ** 0.5)
