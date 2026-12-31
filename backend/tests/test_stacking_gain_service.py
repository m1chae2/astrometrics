"""Purpose: Test "Do more frames help?": the stacking gain RPC methods.

Description: ``processing:stacking_gain`` gives the sentence and the chart of
one stack from stored numbers, and ``processing:measure_stacking_gain`` runs
the measurement as a job whose curve is kept in the app's data folder. The
science library is a stand-in. Its forecast follows the plain square-root law
(four times the exposure halves the noise), which is easy to check by hand and
is not the library's own rule. With it, one more hour gains less than 5% from
35122 seconds of exposure on.
"""

import math
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.foundation import config as config_loader
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.jobs.store import JobStore
from astrometricslib.jobs import raise_if_abandoned
from astrometricslib.models.target import FrameCapture, FrameRecord
from backend.public_interface import RPC_METHODS
from backend.routers.rpc_router import HEAVY_METHODS, rpc_registry
from backend.services.processing import stacking_gain_service
from backend.services.processing.image_processing_service import ImageProcessingService
from backend.services.processing.job_service import JobService
from backend.services.processing.stacking_gain_service import (
    StackingGainService,
    is_measurement_job_running,
)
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
        noise_over_predicted: float | None = 1.25,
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
            path.write_bytes(b"")
            capture = FrameCapture(exposure_s=length, gain=100, offset=10, binning=1)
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
        self.measure: Callable[[], Any] = self._curve
        self.measured_frames: list[FrameRecord] = []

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
            stacking=SimpleNamespace(
                check_frames=self._check_frames,
                predict_signal_to_noise=self._predict,
                measure_noise_curve=self._measure,
            )
        )

    def _target_with_stack(self) -> Any:
        """Give the target with its frames and its stack.

        Returns
        -------
        target : `SimpleNamespace`
            The parts of a `Target` the service reads.
        """
        return SimpleNamespace(id="M 81", frames=self.target.frames, stacks=[self.stack])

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

    def _now_s(self) -> float:
        """Add up the exposure of the stack's frames.

        Returns
        -------
        exposure_s : `float`
            In seconds.
        """
        return math.fsum(frame.capture.exposure_s for frame in self.frames)

    def _measure(self, target: Any, *, frames: list[FrameRecord]) -> Any:
        """Note the frames and measure.

        Returns
        -------
        curve : `Any`
            What `measure` gives.
        """
        self.measured_frames = frames
        return self.measure()

    def _curve(self) -> SimpleNamespace:
        """Give a measured curve of three points, up to every frame.

        Returns
        -------
        curve : `SimpleNamespace`
            The parts of a `NoiseCurve`.
        """
        total = math.fsum(frame.capture.exposure_s for frame in self.frames)
        points = [
            {"frame_count": 23, "exposure_s": total / 4, "relative_signal_to_noise": 1.0},
            {"frame_count": 47, "exposure_s": total / 2, "relative_signal_to_noise": 1.4},
            {"frame_count": 94, "exposure_s": total, "relative_signal_to_noise": 2.0},
        ]
        for number, point in enumerate(points):
            point["relative_signal_to_noise_err"] = None if number == 0 else 0.1
        notes = ["No flat frames fit these frames."]
        return SimpleNamespace(
            points=[SimpleNamespace(model_dump=lambda point=point: dict(point)) for point in points],
            notes=notes,
            last_doubling_gain=2.0 / 1.4 - 1.0,
            last_doubling_gain_err=0.02,
            # A job keeps its result as plain data, as of the library's model.
            model_dump=lambda **_: {"points": points, "notes": notes},
        )


@pytest.fixture
def job_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[JobStore]:
    """Keep job records and job logs in the test's own folder.

    Yields
    ------
    store : `JobStore`
        The job list the jobs of the test are recorded in.
    """
    (tmp_path / "logs").mkdir()
    (tmp_path / "library").mkdir()
    configuration = AppConfiguration()
    configuration.update_config({"Image Library": {"path": str(tmp_path / "library")}})
    monkeypatch.setattr(configuration, "get_logs_path", lambda: tmp_path / "logs")
    monkeypatch.setattr(config_loader, "get_configuration", lambda: configuration)
    yield JobStore(configuration.get_logs_db_path())


def _service(library: _Library, folder: Path, **options: Any) -> StackingGainService:
    """Make the service over a stand-in library.

    Returns
    -------
    service : `StackingGainService`
        The service, which keeps curves in ``folder``.
    """
    return StackingGainService(library, folder, **options)


def _wait_until(condition: Callable[[], bool]) -> None:
    """Wait up to ten seconds for something a thread does."""
    for _ in range(200):
        if condition():
            return
        threading.Event().wait(0.05)
    pytest.fail("the work did not finish")


def test_the_methods_are_declared_and_routed() -> None:
    """Both methods are public, and the read runs in the heavy lane."""
    assert "processing:stacking_gain" in RPC_METHODS
    assert "processing:measure_stacking_gain" in RPC_METHODS
    assert rpc_registry._handlers["processing:stacking_gain"] == (
        "stacking_gain_service",
        "get_stacking_gain",
    )
    assert rpc_registry._handlers["processing:measure_stacking_gain"] == (
        "stacking_gain_service",
        "measure_stacking_gain",
    )
    assert "processing:stacking_gain" in HEAVY_METHODS


def test_the_chart_marks_now_and_where_an_hour_stops_being_worth_it(tmp_path: Path) -> None:
    """The marks, the sentence and the reach of the chart."""
    library = _Library(tmp_path)

    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)

    chart = gain.chart
    assert chart is not None
    assert chart.now.frames == pytest.approx(94.0)
    assert chart.now.signal_to_noise == pytest.approx(1.0)
    # 199 more frames of 120 s are the fewest past 35122 s.
    assert chart.worth_it is not None
    assert chart.worth_it.frames == pytest.approx(94.0 + 199)
    assert chart.worth_it.signal_to_noise == pytest.approx(math.sqrt(293 / 94))
    assert chart.x_max == pytest.approx(1.1 * 293)
    assert chart.x_label == "Frames stacked (120 s each)"
    assert gain.sentence == (
        "One more hour makes faint stars 15% clearer. About 6 h 38 min more is worth it."
    )
    # The forecast runs from one frame to the end of the chart.
    assert chart.forecast[0].frames == pytest.approx(1.0)
    assert chart.forecast[0].signal_to_noise == pytest.approx(math.sqrt(1 / 94))
    assert chart.forecast[-1].frames == pytest.approx(chart.x_max)
    # The ideal line starts at nothing and passes 1.25 times today at today.
    assert chart.ideal[0].signal_to_noise == pytest.approx(0.0)
    last = chart.ideal[-1]
    assert last.signal_to_noise == pytest.approx(1.25 * math.sqrt(last.frames / 94))
    assert chart.measured == []
    assert gain.measured_sentence == ""
    assert gain.can_measure is True


def test_an_already_passed_point_is_marked_left_of_today(tmp_path: Path) -> None:
    """More time barely helps, and the chart shows from where."""
    library = _Library(tmp_path, lengths=[120.0] * 334)

    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)

    assert gain.sentence == "More time barely helps now: one more hour makes faint stars only 4% clearer."
    assert gain.chart is not None
    # 41 frames fewer than today's 334 is the least exposure past 35122 s.
    assert gain.chart.worth_it is not None
    assert gain.chart.worth_it.frames == pytest.approx(293.0)
    assert gain.chart.worth_it.signal_to_noise == pytest.approx(math.sqrt(293 / 334))
    assert gain.chart.x_max == pytest.approx(2.5 * 334)


def test_without_a_noise_ratio_the_numbers_are_the_best_case(tmp_path: Path) -> None:
    """There is no ideal line to draw apart from the forecast."""
    library = _Library(tmp_path, lengths=[300.0] * 6, noise_over_predicted=None)

    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)

    assert gain.sentence == (
        "At best, one more hour makes faint stars 73% clearer. About 9 h 20 min more is then worth it."
    )
    assert gain.chart is not None
    assert gain.chart.ideal == []
    assert gain.chart.forecast_label == "Forecast, at best"
    # The point is far past five times today's frames, so it has no mark.
    assert gain.chart.worth_it is None
    assert gain.chart.x_max == pytest.approx(5 * 6)


def test_stacks_of_mixed_exposure_count_in_the_length_that_holds_most(tmp_path: Path) -> None:
    """The x axis says so, and the largest group of frames can be measured."""
    library = _Library(tmp_path, lengths=[600.0] * 7 + [300.0] * 18)

    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)

    assert gain.chart is not None
    assert gain.chart.x_label == "Exposure, in 300 s frames"
    assert gain.chart.now.frames == pytest.approx(32.0)
    assert gain.can_measure is True


def test_fewer_than_four_frames_of_one_setting_cannot_be_measured(tmp_path: Path) -> None:
    """The library needs four frames that share their camera settings."""
    library = _Library(tmp_path, lengths=[600.0, 300.0, 300.0, 300.0])
    service = _service(library, tmp_path)

    assert service.get_stacking_gain("M 81", library.stack_path).can_measure is False
    with pytest.raises(InvalidArgumentError, match="cannot be measured"):
        service.measure_stacking_gain("M 81", library.stack_path)


@pytest.mark.parametrize("change", [{"color": True}, {"stack_filter": "Star Analyzer 200"}])
def test_color_stacks_and_spectra_show_nothing(tmp_path: Path, change: dict[str, Any]) -> None:
    """There is no sentence and no chart."""
    library = _Library(tmp_path, **change)

    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)

    assert (gain.sentence, gain.chart, gain.can_measure) == ("", None, False)


def test_a_file_that_is_no_stack_of_the_target_shows_nothing(tmp_path: Path) -> None:
    """The screen asked about a file that was replaced meanwhile."""
    library = _Library(tmp_path)

    gain = _service(library, tmp_path).get_stacking_gain("M 81", str(tmp_path / "other.fits"))

    assert (gain.sentence, gain.chart) == ("", None)


def test_a_stack_without_what_the_forecast_needs_says_why(tmp_path: Path) -> None:
    """One sentence and no chart, without a setup or a known exposure."""
    library = _Library(tmp_path / "a", configuration_id=None)
    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)
    assert gain.chart is None
    assert gain.sentence.startswith("This stack does not say which equipment and filter made it.")

    library = _Library(tmp_path / "b")
    library.has_forecast = False
    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)
    assert gain.chart is None
    assert gain.sentence.startswith("The exposure time of this stack is not known.")


def test_a_curve_measured_for_another_stack_is_not_shown(tmp_path: Path) -> None:
    """A restack changes when the stack was made, so its old curve is gone."""
    library = _Library(tmp_path)
    service = _service(library, tmp_path)
    stored = {"points": [point.model_dump() for point in library._curve().points], "notes": []}
    service._curves.write(stacking_gain_service._identity("M 81", library.stack), stored)

    measured = service.get_stacking_gain("M 81", library.stack_path)
    library.stack.created_at = datetime(2026, 12, 1, tzinfo=UTC)
    restacked = service.get_stacking_gain("M 81", library.stack_path)

    assert measured.chart is not None
    assert restacked.chart is not None
    # The last point holds every frame, so it sits at today: 1.
    assert [point.signal_to_noise for point in measured.chart.measured] == pytest.approx([0.5, 0.7, 1.0])
    assert [point.frames for point in measured.chart.measured] == pytest.approx([23.5, 47.0, 94.0])
    assert [point.error for point in measured.chart.measured] == [None, 0.05, 0.05]
    assert measured.can_measure is False
    assert restacked.chart.measured == []
    assert restacked.can_measure is True


def test_a_curve_of_part_of_the_stack_sits_on_the_forecast_at_its_exposure(tmp_path: Path) -> None:
    """Half the frames lined up: the curve ends at half the exposure."""
    library = _Library(tmp_path)
    service = _service(library, tmp_path)
    half = [point.model_dump() for point in library._curve().points][:2]
    identity = stacking_gain_service._identity("M 81", library.stack)
    service._curves.write(identity, {"points": half, "notes": []})

    gain = service.get_stacking_gain("M 81", library.stack_path)

    assert gain.chart is not None
    assert gain.chart.measured[-1].frames == pytest.approx(47.0)
    assert gain.chart.measured[-1].signal_to_noise == pytest.approx(math.sqrt(0.5))
    assert gain.can_measure is False


@pytest.mark.parametrize(("measured_gain", "says_less"), [(0.1, True), (0.4, False)])
def test_a_measurement_clearly_under_the_forecast_says_so(
    tmp_path: Path, measured_gain: float, says_less: bool
) -> None:
    """The last doubling is compared with the forecast's, error included."""
    library = _Library(tmp_path)
    service = _service(library, tmp_path)
    stored = {
        "points": [point.model_dump() for point in library._curve().points],
        "notes": [],
        "last_doubling_gain": measured_gain,
        "last_doubling_gain_err": 0.02,
    }
    service._curves.write(stacking_gain_service._identity("M 81", library.stack), stored)

    gain = service.get_stacking_gain("M 81", library.stack_path)

    # The square-root law forecasts 41% for the last doubling.
    less = "The measurement shows less gain from more frames than the forecast."
    assert gain.measured_sentence == (less if says_less else "")


def test_a_damaged_file_of_curves_reads_as_none(tmp_path: Path) -> None:
    """A curve can be measured again, so a damaged file is not an error."""
    library = _Library(tmp_path)
    (tmp_path / stacking_gain_service.MEASUREMENT_FILE_NAME).write_text("{")

    gain = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)

    assert gain.chart is not None
    assert gain.chart.measured == []


def test_a_measurement_runs_as_a_job_and_its_curve_is_kept(tmp_path: Path, job_store: JobStore) -> None:
    """The job's life: running, then finished with a kept curve."""
    library = _Library(tmp_path)
    finish = threading.Event()
    library.measure = lambda: finish.wait(timeout=10) and library._curve()
    service = _service(library, tmp_path, wait_seconds=0.05)

    reply = service.measure_stacking_gain("M 81", library.stack_path)

    assert reply.status == "running"
    assert reply.job_id
    while_running = service.get_stacking_gain("M 81", library.stack_path)
    assert while_running.running_job_id == reply.job_id
    assert while_running.can_measure is False
    # A second click follows the job that runs.
    assert service.measure_stacking_gain("M 81", library.stack_path).job_id == reply.job_id
    finish.set()
    _wait_until(lambda: job_store.get_job(reply.job_id).status == "completed")
    _wait_until(lambda: not is_measurement_job_running(reply.job_id))

    job = job_store.get_job(reply.job_id)
    assert (job.job_type, job.target_id) == ("diagnostics", "M 81")
    assert job.message == "Measured how more frames help"
    _wait_until(lambda: "result" in (job_store.get_job(reply.job_id).output_metrics or {}))
    # The frames of the stack, and no others, were measured.
    assert library.measured_frames == library.frames
    after = service.get_stacking_gain("M 81", library.stack_path)
    assert after.chart is not None
    assert len(after.chart.measured) == 3
    assert after.notes == ["No flat frames fit these frames."]
    assert after.running_job_id is None
    # A new service, as after a restart, still has the curve.
    again = _service(library, tmp_path).get_stacking_gain("M 81", library.stack_path)
    assert again.chart is not None
    assert len(again.chart.measured) == 3


def test_cancel_stops_a_measurement_and_keeps_nothing(tmp_path: Path, job_store: JobStore) -> None:
    """``processing:cancel`` with the job id gives up on the measurement."""
    library = _Library(tmp_path)

    def wait_for_cancel() -> Any:
        """Wait as the library does between its steps.

        Returns
        -------
        curve : `Any`
            Never returns: the cancel stops it.
        """
        for _ in range(200):
            raise_if_abandoned()
            threading.Event().wait(0.05)
        return library._curve()

    library.measure = wait_for_cancel
    service = _service(library, tmp_path, wait_seconds=0.05)
    reply = service.measure_stacking_gain("M 81", library.stack_path)
    processing = ImageProcessingService(
        processing_api=MagicMock(),
        target_service=MagicMock(),
        config_service=MagicMock(get_logs_path=lambda: tmp_path / "logs"),
        job_service=JobService(job_store, logs_folder=tmp_path / "logs"),
    )

    assert processing.cancel_processing_jobs("M 81", job_id="another")["status"] == "none"
    assert processing.cancel_processing_jobs("M 81", job_id=reply.job_id)["status"] == "cancelled"

    _wait_until(lambda: not is_measurement_job_running(reply.job_id))
    assert job_store.get_job(reply.job_id).status == "cancelled"
    after = service.get_stacking_gain("M 81", library.stack_path)
    assert after.chart is not None
    assert after.chart.measured == []
