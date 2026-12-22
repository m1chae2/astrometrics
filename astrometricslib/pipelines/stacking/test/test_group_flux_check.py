"""Purpose: Unit tests for the group normalization and the stack flux check.

Description: A group whose raw frames are mostly zero is stacked with a
shift-only normalization, and a group stack that did not keep the light of
its own frames is left out or warned about, with the reason in the logs, the
group summary and the job's notice rows. Frames are small synthetic FITS
files; Siril is not started.
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.models.quality.quality_summary import (
    ExposureGroupSummary,
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking import stack_runner
from astrometricslib.pipelines.stacking.post_processing.exposure_group_report import build_group_summary
from astrometricslib.pipelines.stacking.processing.group_flux_check import (
    choose_group_normalization,
    describe_group_too_empty_to_line_up,
    judge_stack_flux_ratio,
    measure_stack_flux_ratio,
)

SIZE = 200
TRAIL_ADU = 20000.0


def trail_image(peak: float, zero_sky: bool) -> np.ndarray:
    """Draw a bright horizontal trail on a sky of 0 or 100 counts.

    Returns
    -------
    image : `numpy.ndarray`
        A ``SIZE`` square float64 image in counts.
    """
    image = np.zeros((SIZE, SIZE)) if zero_sky else np.full((SIZE, SIZE), 100.0)
    image[100, 20:180] += peak
    return image


def write_frames(folder: Path, count: int, zero_sky: bool) -> list[dict[str, str]]:
    """Write frames that share a trail.

    Returns
    -------
    frames : `list` [`dict`]
        The frames, as dictionaries with a ``path``.
    """
    frames = []
    for index in range(count):
        path = folder / f"frame_{index}.fits"
        fits.PrimaryHDU(trail_image(TRAIL_ADU, zero_sky).astype(np.float32)).writeto(path)
        frames.append(make_frame(path=str(path)))
    return frames


def test_a_zero_dominated_group_is_stacked_with_add(tmp_path: Path) -> None:
    """Frames that are mostly zero take the shift-only normalization."""
    mode, fraction = choose_group_normalization(write_frames(tmp_path, 4, zero_sky=True))

    assert mode == "add"
    assert fraction is not None and fraction > 0.9


def test_a_group_with_a_sky_keeps_addscale(tmp_path: Path) -> None:
    """A frame with real sky keeps the default."""
    mode, fraction = choose_group_normalization(write_frames(tmp_path, 4, zero_sky=False))

    assert mode == "addscale"
    assert fraction == pytest.approx(0.0)


def test_a_group_whose_frames_cannot_be_read_keeps_addscale(tmp_path: Path) -> None:
    """Missing files do not stop the stack."""
    mode, fraction = choose_group_normalization([make_frame(path=str(tmp_path / "missing.fits"))])

    assert mode == "addscale"
    assert fraction is None


def test_a_stack_that_kept_its_light_has_a_ratio_near_one(tmp_path: Path) -> None:
    """The stack is in units of full scale, the frames in counts."""
    frames = write_frames(tmp_path, 4, zero_sky=True)

    ratio = measure_stack_flux_ratio(frames, trail_image(TRAIL_ADU, True) / 65535.0)
    dim = measure_stack_flux_ratio(frames, trail_image(0.04 * TRAIL_ADU, True) / 65535.0)

    assert ratio == pytest.approx(1.0, rel=0.01)
    assert dim is not None and dim < 0.1


def test_the_verdict_follows_the_two_ranges() -> None:
    """Outside 0.5 to 2 is left out; outside 0.75 to 1.5 is a warning."""
    assert judge_stack_flux_ratio(None).left_out is False
    assert judge_stack_flux_ratio(0.04).left_out
    assert judge_stack_flux_ratio(2.4).left_out
    borderline = judge_stack_flux_ratio(0.6)
    assert (
        not borderline.left_out
        and borderline.warning is not None
        and "1.7 times dimmer" in borderline.warning
    )
    assert judge_stack_flux_ratio(1.7).warning is not None
    healthy = judge_stack_flux_ratio(1.0)
    assert not healthy.left_out and healthy.warning is None


def make_results(tmp_path: Path, trail_scales: list[float]) -> list[stack_runner.GroupResult]:
    """Make stacked groups holding the given share of their frames' light.

    Returns
    -------
    results : `list` [`GroupResult`]
        One group per scale, each with its own frames.
    """
    results = []
    for index, scale in enumerate(trail_scales):
        folder = tmp_path / f"group_{index}"
        folder.mkdir()
        frames = write_frames(folder, 3, zero_sky=True)
        results.append(
            stack_runner.GroupResult(
                group=SimpleNamespace(frames=frames),
                path=f"group_{index}.fits",
                diagnostics={},
                summary_index=index,
                exposure_s=0.1 * (index + 1),
                count=3,
                image=(trail_image(scale * TRAIL_ADU, True) / 65535.0).astype(np.float32),
            )
        )
    return results


def test_a_dim_stack_is_left_out_and_a_borderline_one_is_warned_about(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The dim group is left out; the borderline one keeps a warning."""
    results = make_results(tmp_path, [1.0, 0.03, 0.6])

    with caplog.at_level("WARNING"):
        stack_runner._screen_stack_flux(results, "Vega")

    assert [result.left_out_reason is not None for result in results] == [False, True, False]
    assert (
        results[1].left_out_reason is not None
        and "times dimmer than its own frames" in results[1].left_out_reason
    )
    assert results[2].left_out_reason is None
    assert (
        results[2].stack_flux_warning is not None
        and "1.7 times dimmer than its own frames" in results[2].stack_flux_warning
    )
    assert results[0].stack_flux_warning is None
    messages = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert any("0.2 s exposure group of 'Vega' was left out" in message for message in messages)
    assert any("0.3 s exposure group of 'Vega' was kept" in message for message in messages)

    summaries = [
        build_group_summary(
            result.exposure_s,
            result.group.frames,
            {"images_stacked": 3},
            [],
            left_out_reason=result.left_out_reason,
            stack_flux_ratio=result.stack_flux_ratio,
            stack_flux_warning=result.stack_flux_warning,
        )
        for result in results
    ]
    assert summaries[1]["left_out_reason"] == results[1].left_out_reason
    assert summaries[2]["stack_flux_warning"] == results[2].stack_flux_warning
    assert summaries[2]["stack_flux_ratio"] == pytest.approx(0.6, rel=0.02)


def test_the_sentences_are_plain_and_name_the_direction() -> None:
    """A dim stack reads dimmer, a bright one brighter."""
    from astrometricslib.pipelines.stacking.processing.group_flux_check import (
        describe_flux_lost_group,
        describe_flux_warning,
    )

    assert describe_flux_lost_group(0.03) == (
        "was left out: its stacked image is 33 times dimmer than its own frames, "
        "so something went wrong while stacking it"
    )
    assert "2.5 times brighter than its own frames" in describe_flux_lost_group(2.5)
    assert (
        describe_flux_warning(1.7)
        == "was kept, but its stacked image is 1.7 times brighter than its own frames"
    )


def test_every_group_failing_keeps_all_of_them_with_warnings(tmp_path: Path) -> None:
    """Leaving out every group would leave no stack, so none is left out."""
    results = make_results(tmp_path, [0.03, 0.04])

    stack_runner._screen_stack_flux(results, "Albireo")

    assert all(result.left_out_reason is None for result in results)
    assert all(
        result.stack_flux_warning and "none could be left out" in result.stack_flux_warning
        for result in results
    )


def test_the_flux_warning_becomes_a_notice_row_in_the_jobs_warnings() -> None:
    """A kept group with a flux warning gets a notice row."""
    from astrometricslib.pipelines.shared.quality.test.test_notices import _context
    from astrometricslib.pipelines.stacking.post_processing.record_quality import (
        stacking_notice_measurements,
    )

    summary = StackQualitySummary(
        targetId="Vega",
        stackingMetrics=StackingPipelineQualityMetrics(isSpectral=True, framesSubmitted=20, framesStacked=10),
    )
    summary.stacking_metrics.exposure_groups = [
        ExposureGroupSummary(
            exposureS=0.05,
            framesSubmitted=10,
            framesStacked=10,
            darkApplied=True,
            stackFluxRatio=0.6,
            stackFluxWarning="was kept, but its stacked image is 1.7 times dimmer than its own frames",
        ),
        ExposureGroupSummary(
            exposureS=0.25,
            framesSubmitted=10,
            framesStacked=0,
            darkApplied=True,
            leftOutReason="was left out: its stacked image is 33 times dimmer than its own frames",
        ),
    ]

    rows = stacking_notice_measurements(summary, _context("stacking"), "Vega_Stacked.fits")

    metrics = sorted(row.metric for row in rows)
    assert "stacking.notice_exposure_group_flux_drift" in metrics
    assert "stacking.notice_exposure_group_left_out" in metrics
    drift = next(row for row in rows if row.metric.endswith("flux_drift"))
    assert "0.05 s exposure group was kept" in drift.reason


def test_a_group_too_empty_to_line_up_is_skipped_with_a_plain_reason() -> None:
    """Above 93.2% zeros a group is skipped; below it, or unread, it is not."""
    assert describe_group_too_empty_to_line_up(None) is None
    assert describe_group_too_empty_to_line_up(0.9309) is None
    assert describe_group_too_empty_to_line_up(0.9335) is not None
    reason = describe_group_too_empty_to_line_up(0.944)
    assert reason is not None and "94.4% of its pixels are clipped at zero" in reason
