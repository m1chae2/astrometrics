"""Purpose: Test the signal and exposure chart: ``processing:stacking_gain``.

Description: The method gives the chart of one stack from stored numbers, or
why there is none. The science library is a stand-in. Its forecast follows the
plain square-root law (four times the exposure halves the noise), which is easy
to check by hand and is not the library's own rule. With it, one more hour
gains less than 5% from 35122 seconds of exposure on.
"""

import math
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib import FilterType, Target
from astrometricslib.models.target import FrameCapture, FrameRecord
from backend.public_interface import RPC_METHODS
from backend.routers.rpc_router import HEAVY_METHODS, rpc_registry
from backend.services.processing.stacking_gain_service import StackingGainService, _share_of_most_now
from backend.tests.equipment_stand_in import make_configuration

MADE = datetime(2026, 11, 25, 3, 18, tzinfo=UTC)


class _Library:
    """A stand-in library with one target and one stack of it.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where the stack file and the frame files are made.
    lengths : `list` [`float`], optional
        The exposure of each frame in the stack, in seconds.
    noise_over_predicted : `float` or `None`, optional
        The stack's noise over its predicted noise.
    color : `bool`, optional
        Make the stack file a color picture.
    stack_filter : `str`, optional
        The stack's filter.
    configuration_id : `str` or `None`, optional
        The stack's setup.
    """

    def __init__(
        self,
        folder: Path,
        *,
        lengths: list[float] | None = None,
        noise_over_predicted: float | None = 1.1,
        color: bool = False,
        stack_filter: str = "Luminance",
        configuration_id: str | None = "main",
    ) -> None:
        lengths = [120.0] * 94 if lengths is None else lengths
        lights = folder / "lights" / "M 81" / "Scope" / "Camera"
        lights.mkdir(parents=True)
        self.frames = []
        for number, length in enumerate(lengths):
            path = lights / f"light_{number:03d}.fits"
            capture = FrameCapture(
                exposure_s=length, gain=100, offset=10, binning=1, filter=FilterType(stack_filter)
            )
            self.frames.append(
                FrameRecord(path=str(path), configuration_id=configuration_id, capture=capture)
            )
        stacks = folder / "stacks" / "lights" / "M 81"
        stacks.mkdir(parents=True)
        self.stack_path = str(stacks / "M_81_L_Stacked.fits")
        shape = (3, 4, 4) if color else (4, 4)
        fits.PrimaryHDU(np.zeros(shape, dtype=np.float32)).writeto(self.stack_path)
        self.stack = SimpleNamespace(
            stacked_image=self.stack_path,
            configuration_id=configuration_id,
            filter=stack_filter,
            created_at=MADE,
            job_id=None,
            frames_stacked=len(lengths),
            exposure_s=math.fsum(lengths),
            quality=SimpleNamespace(noise_over_predicted=noise_over_predicted),
        )
        self.target = Target(id="M 81")
        self.target.frames = self.frames
        self.has_forecast = True

        # The stored measurements that say which frames are in the stack.
        def row(subject_id: str) -> SimpleNamespace:
            return SimpleNamespace(run_id="run-1", subject=SimpleNamespace(subject_id=subject_id))

        def query(*, metric: str, level: str, target: Any) -> SimpleNamespace:
            if level == "stack":
                return SimpleNamespace(items=[row("M 81/M_81_L_Stacked.fits")])
            return SimpleNamespace(
                items=[row(f"M 81/Scope/Camera/{Path(frame.path).name}") for frame in self.frames]
            )

        self.quality = SimpleNamespace(records=SimpleNamespace(query=query))
        self.targets = SimpleNamespace(get=lambda target_id: self._target_with_stack())
        self.equipment = SimpleNamespace(
            query=lambda: [make_configuration("main", "ZWO ASI 533MM Pro", 405.0)], get_default=lambda: None
        )
        self.processing = SimpleNamespace(
            stacking=SimpleNamespace(check_frames=self._check_frames, predict_signal_to_noise=self._predict)
        )

    def _target_with_stack(self) -> Any:
        """Give the target with its frames and its stack.

        Returns
        -------
        target : `SimpleNamespace`
            The parts of a `Target` the service reads.
        """
        return SimpleNamespace(id="M 81", frames=self.target.frames, stacks=[self.stack])

    def _now_s(self) -> float:
        """Add up the exposure of the stack's frames.

        Returns
        -------
        exposure_s : `float`
            In seconds.
        """
        return math.fsum(frame.capture.exposure_s for frame in self.frames)

    def _check_frames(self, target: Any, *, planned: Any) -> SimpleNamespace:
        """Forecast with the square-root law.

        Returns
        -------
        check : `SimpleNamespace`
            With a ``forecast``, or `None` there when there is none.
        """
        if not self.has_forecast:
            return SimpleNamespace(forecast=None)
        now = self._now_s()
        after = now + planned.count * planned.exposure_s
        helps: bool | None = math.sqrt((after + 3600.0) / after) - 1.0 >= 0.05
        if self.stack.quality.noise_over_predicted is None and helps:
            helps = None
        return SimpleNamespace(
            forecast=SimpleNamespace(
                noise_ratio=math.sqrt(now / after), exposure_s=after, more_time_helps=helps
            )
        )

    def _predict(self, target: Any, exposures_s: list[float], **_: Any) -> list[float] | None:
        """Predict with the square-root law.

        Returns
        -------
        ratios : `list` [`float`] or `None`
            For each exposure, over today's stack.
        """
        if not self.has_forecast:
            return None
        return [math.sqrt(exposure_s / self._now_s()) for exposure_s in exposures_s]


def _gain(library: _Library) -> Any:
    """Read the chart of the stand-in's stack.

    Returns
    -------
    gain : `StackingGain`
        The answer.
    """
    return StackingGainService(library).get_stacking_gain("M 81", library.stack_path)


def test_the_method_is_declared_routed_and_the_only_one() -> None:
    """The read is public and runs in the heavy lane. Nothing measures."""
    assert "processing:stacking_gain" in RPC_METHODS
    assert "processing:measure_stacking_gain" not in RPC_METHODS
    assert rpc_registry._handlers["processing:stacking_gain"] == (
        "stacking_gain_service",
        "get_stacking_gain",
    )
    assert "processing:stacking_gain" in HEAVY_METHODS


@pytest.mark.parametrize(
    ("noise_over_predicted", "percent"),
    [(1.771007, 83), (1.309741, 65), (3.078395, 95), (1.048120, 30)],
)
def test_today_is_this_share_of_the_most_possible(noise_over_predicted: float, percent: int) -> None:
    """The stored ratios of M 1, NGC 2403, M 27 and M 42."""
    assert round(100 * _share_of_most_now(noise_over_predicted)) == percent


@pytest.mark.parametrize("noise_over_predicted", [None, 1.0, 0.9])
def test_without_noise_that_stays_there_is_no_limit(noise_over_predicted: float | None) -> None:
    """A stack at or under its predicted noise has nothing that stays."""
    assert _share_of_most_now(noise_over_predicted) is None


def test_the_chart_counts_in_percent_of_the_most_possible(tmp_path: Path) -> None:
    """The level line, the two marks with their percent and the reach."""
    library = _Library(tmp_path)

    gain = _gain(library)

    chart = gain.chart
    assert gain.reason == ""
    assert chart is not None
    share = math.sqrt(1.0 - 1.0 / 1.1**2)
    assert (chart.y_label, chart.y_suffix) == ("Share of the most possible", "%")
    assert (chart.most_possible, chart.most_possible_label) == (100.0, "Most possible")
    assert chart.x_label == "Frames stacked (120 s each)"
    assert chart.now.frames == pytest.approx(94.0)
    assert chart.now.signal_to_noise == pytest.approx(100 * share)
    assert chart.now_label == "Now 42%"
    # 199 more frames of 120 s are the fewest past 35122 s.
    assert chart.exposure_target is not None
    assert chart.exposure_target.frames == pytest.approx(293.0)
    assert chart.exposure_target.signal_to_noise == pytest.approx(100 * share * math.sqrt(293 / 94))
    assert chart.exposure_target_label == "Target 74%"
    assert chart.x_max == pytest.approx(1.15 * 293)
    # The curve runs from one frame to the end of the chart.
    assert chart.forecast[0].frames == pytest.approx(1.0)
    assert chart.forecast[0].signal_to_noise == pytest.approx(100 * share * math.sqrt(1 / 94))
    assert chart.forecast[-1].frames == pytest.approx(chart.x_max)
    assert chart.curve_label == ""


def test_a_stack_past_its_target_has_the_mark_left_of_today(tmp_path: Path) -> None:
    """The target is marked from where an hour stopped helping."""
    library = _Library(tmp_path, lengths=[120.0] * 334)

    chart = _gain(library).chart

    assert chart is not None
    # 41 frames fewer than today's 334 is the least exposure past 35122 s.
    assert chart.exposure_target is not None
    assert chart.exposure_target.frames == pytest.approx(293.0)
    assert (chart.now_label, chart.exposure_target_label) == ("Now 42%", "Target 39%")
    assert chart.x_max == pytest.approx(2.5 * 334)


def test_without_a_known_floor_today_is_one_and_the_numbers_are_at_best(tmp_path: Path) -> None:
    """No level line and no percent. The far target is still on the chart."""
    library = _Library(tmp_path, lengths=[300.0] * 6, noise_over_predicted=None)

    chart = _gain(library).chart

    assert chart is not None
    assert (chart.most_possible, chart.most_possible_label, chart.y_suffix) == (None, "", "")
    assert chart.y_label == "Signal/noise (today = 1)"
    assert chart.curve_label == "At best"
    assert (chart.now_label, chart.exposure_target_label) == ("Now", "Target")
    assert chart.now.signal_to_noise == pytest.approx(1.0)
    assert chart.exposure_target is not None
    assert chart.exposure_target.frames == pytest.approx(118.0)
    assert chart.x_max == pytest.approx(1.15 * 118)


def test_a_floor_of_nothing_has_no_limit_and_is_not_at_best(tmp_path: Path) -> None:
    """The ratio is known and not above 1."""
    chart = _gain(_Library(tmp_path, noise_over_predicted=0.95)).chart

    assert chart is not None
    assert chart.most_possible is None
    assert chart.curve_label == ""


def test_stacks_of_mixed_exposure_count_in_the_length_that_holds_most(tmp_path: Path) -> None:
    """The x axis says so."""
    chart = _gain(_Library(tmp_path, lengths=[600.0] * 7 + [300.0] * 18)).chart

    assert chart is not None
    assert chart.x_label == "Exposure, in 300 s frames"
    assert chart.now.frames == pytest.approx(32.0)


@pytest.mark.parametrize("change", [{"color": True}, {"stack_filter": "Star Analyzer 200"}])
def test_color_stacks_and_spectra_show_nothing(tmp_path: Path, change: dict[str, Any]) -> None:
    """There is no reason and no chart."""
    gain = _gain(_Library(tmp_path, **change))

    assert (gain.reason, gain.chart) == ("", None)


def test_a_file_that_is_no_stack_of_the_target_shows_nothing(tmp_path: Path) -> None:
    """The screen asked about a file that was replaced meanwhile."""
    library = _Library(tmp_path)

    gain = StackingGainService(library).get_stacking_gain("M 81", str(tmp_path / "other.fits"))

    assert (gain.reason, gain.chart) == ("", None)


def test_a_stack_without_what_the_forecast_needs_says_why(tmp_path: Path) -> None:
    """One sentence and no chart, without a setup or a known exposure."""
    gain = _gain(_Library(tmp_path / "a", configuration_id=None))
    assert gain.chart is None
    assert gain.reason.startswith("This stack does not say which equipment and filter made it.")

    library = _Library(tmp_path / "b")
    library.has_forecast = False
    gain = _gain(library)
    assert gain.chart is None
    assert gain.reason.startswith("The exposure time of this stack is not known.")
