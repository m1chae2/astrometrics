"""Purpose: Unit tests for AnalysisOrchestrator's analysis routing.

Description: Verifies how run_analysis routes frames by type and how each
chosen stage reaches its own library pipeline call
(``processing.astrometry.run``, ``photometry.run``, ``spectroscopy.run`` and
``spectroscopy.record_variation``). Raw spectral frames now go through the
spectroscopy stage; the per-frame work (the spectral variation
stage) lives in the library, and its tests are in
astrometricslib/pipelines/spectroscopy/test/test_spectral_variation.py.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib import FrameRecord, Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from astrometricslib.jobs import JobStore
from astrometricslib.models.target import StackConfigurationResult
from backend.services.analysis import analysis_orchestrator
from backend.services.analysis.analysis_orchestrator import AnalysisOrchestrator
from backend.services.processing.job_service import JobService


def _make_orchestrator(astrometrics: MagicMock | None = None) -> AnalysisOrchestrator:
    return AnalysisOrchestrator(
        config_service=MagicMock(),
        stellar_service=MagicMock(),
        target_service=MagicMock(),
        notification_service=MagicMock(),
        job_service=None,
        astrometrics=astrometrics or MagicMock(),
    )


def _make_session(session_id: str, frame_paths: list[str]) -> SimpleNamespace:
    return SimpleNamespace(id=session_id, frame_paths=frame_paths)


class TestStartAnalysisTaskClassification:
    """Verify _start_analysis_task routes paths by real FrameRecord.filter."""

    def _make_orchestrator_with_target(self, target: Target) -> AnalysisOrchestrator:
        orchestrator = _make_orchestrator()
        orchestrator._target_service.get_targets.return_value = target
        orchestrator._run_photometry_analysis = MagicMock(return_value={"status": "finished"})
        orchestrator._run_chosen_stages = MagicMock(return_value={"status": "finished"})
        return orchestrator

    def test_routes_light_frame_to_photometry_via_frame_record_filter(self) -> None:
        """Verify a Luminance-filter frame routes to photometry only."""
        light_frame = FrameRecord(path="/lib/light.fits", role="LIGHT", filter="Luminance")
        target = Target(id="ClassifyLightTarget", frames=[light_frame])
        orchestrator = self._make_orchestrator_with_target(target)

        orchestrator._start_analysis_task("job1", "ClassifyLightTarget", ["/lib/light.fits"], None)

        orchestrator._run_photometry_analysis.assert_called_once()
        assert orchestrator._run_photometry_analysis.call_args.args[2] == ["/lib/light.fits"]
        orchestrator._run_chosen_stages.assert_not_called()

    def test_routes_spec_frame_to_spectroscopy_via_frame_record_filter(self) -> None:
        """Verify a SPEC-filter frame routes to spectroscopy only."""
        spec_frame = FrameRecord(path="/lib/spec.fits", role="LIGHT", filter="SPEC")
        target = Target(id="ClassifySpecTarget", frames=[spec_frame])
        orchestrator = self._make_orchestrator_with_target(target)

        orchestrator._start_analysis_task("job1", "ClassifySpecTarget", ["/lib/spec.fits"], None)

        orchestrator._run_chosen_stages.assert_called_once()
        assert orchestrator._run_chosen_stages.call_args.args[2] == ["/lib/spec.fits"]
        assert orchestrator._run_chosen_stages.call_args.args[4] == ["spectroscopy"]
        orchestrator._run_photometry_analysis.assert_not_called()

    def test_mixed_batch_runs_both_and_returns_combined_result(self) -> None:
        """Verify a mixed-type batch runs both handlers and merges results."""
        light_frame = FrameRecord(path="/lib/light.fits", role="LIGHT", filter="Luminance")
        spec_frame = FrameRecord(path="/lib/spec.fits", role="LIGHT", filter="SPEC")
        target = Target(id="ClassifyMixedTarget", frames=[light_frame, spec_frame])
        orchestrator = self._make_orchestrator_with_target(target)

        result = orchestrator._start_analysis_task(
            "job1", "ClassifyMixedTarget", ["/lib/light.fits", "/lib/spec.fits"], None
        )

        orchestrator._run_photometry_analysis.assert_called_once()
        assert orchestrator._run_photometry_analysis.call_args.args[2] == ["/lib/light.fits"]
        orchestrator._run_chosen_stages.assert_called_once()
        assert orchestrator._run_chosen_stages.call_args.args[2] == ["/lib/spec.fits"]

        assert "photometry" in result
        assert "spectroscopy" in result

    def test_unmatched_path_falls_back_to_explicit_filter_name(self) -> None:
        """Verify an unmatched path falls back to the explicit filter_name."""
        target = Target(id="ClassifyUnmatchedTarget", frames=[])
        orchestrator = self._make_orchestrator_with_target(target)

        orchestrator._start_analysis_task("job1", "ClassifyUnmatchedTarget", ["/tmp/unmatched.fits"], "SPEC")

        orchestrator._run_chosen_stages.assert_called_once()
        orchestrator._run_photometry_analysis.assert_not_called()

    def test_unmatched_frame_with_spectral_filter_header_is_spectroscopy(self) -> None:
        """Verify a spectral FILTER card sends an ad hoc frame to spectra."""
        target = Target(id="ClassifyHeaderTarget", frames=[])
        orchestrator = self._make_orchestrator_with_target(target)
        orchestrator.astrometrics.targets.frames.get_header.return_value = {"FILTER": "Star Analyzer 200"}

        orchestrator._start_analysis_task("job1", "ClassifyHeaderTarget", ["/tmp/adhoc.fits"], "ALL")

        orchestrator.astrometrics.targets.frames.get_header.assert_called_once_with("/tmp/adhoc.fits")
        orchestrator._run_chosen_stages.assert_called_once()
        orchestrator._run_photometry_analysis.assert_not_called()

    def test_unreadable_header_is_logged_and_the_frame_stays_light(self) -> None:
        """Verify a header read error is caught; the frame stays a light."""
        target = Target(id="ClassifyBadHeaderTarget", frames=[])
        orchestrator = self._make_orchestrator_with_target(target)
        orchestrator.astrometrics.targets.frames.get_header.side_effect = OSError("cut off")

        orchestrator._start_analysis_task("job1", "ClassifyBadHeaderTarget", ["/tmp/adhoc.fits"], "ALL")

        orchestrator._run_chosen_stages.assert_not_called()
        orchestrator._run_photometry_analysis.assert_called_once()


class TestAnalysisFailures:
    """Verify analysis failures raise, and failed jobs report as data."""

    def test_no_paths_for_spectroscopy_raises_invalid_argument(self) -> None:
        """An empty spectroscopy batch raises InvalidArgumentError."""
        orchestrator = _make_orchestrator()
        orchestrator._target_service.get_targets.return_value = None

        with pytest.raises(InvalidArgumentError, match="No image files"):
            orchestrator._start_analysis_task("job1", "EmptyTarget", [], None, type="spectroscopy")

    def test_failed_job_reports_failed_status_with_message(self) -> None:
        """A failed job in the job table reads back as status "failed"."""
        orchestrator = _make_orchestrator()
        orchestrator._job_service = MagicMock()
        orchestrator._job_service.get_jobs_for_target.return_value = [
            SimpleNamespace(id="job9", status="failed", message="Plate solve failed")
        ]

        result = orchestrator.get_analysis_results("FailedTarget")

        assert result == {"status": "failed", "jobId": "job9", "error": "Plate solve failed"}


class TestResultSurvivesRestart:
    """Verify the finished summary is read back from the job store."""

    def _make_job_service(self, tmp_path: Path) -> JobService:
        """Build a real job service on a throwaway database.

        Returns
        -------
        job_service : `JobService`
            A job service backed by a database under `tmp_path`.
        """
        return JobService(JobStore(str(tmp_path / "jobs.db")))

    def _make_orchestrator_with(self, job_service: JobService) -> AnalysisOrchestrator:
        """Build an orchestrator that shares the given job service.

        Returns
        -------
        orchestrator : `AnalysisOrchestrator`
            An orchestrator with no in-memory futures.
        """
        orchestrator = _make_orchestrator()
        orchestrator._job_service = job_service
        return orchestrator

    def test_summary_is_returned_by_a_new_orchestrator(self, tmp_path: Path) -> None:
        """A second orchestrator on the same job store returns the summary."""
        job_service = self._make_job_service(tmp_path)
        summary = {
            "status": "finished",
            "totalImages": 12,
            "rejectedCount": 7,
            "rejectedFiles": ["/lib/a.fits"],
            "variableCandidates": [{"starId": 3, "score": 1.5}],
        }
        first = self._make_orchestrator_with(job_service)
        job = job_service.create_job(target_id="M 31", job_type="analysis", log_file=None)
        first._store_job_result(job.id, summary)
        job_service.update_job(job.id, status="completed", progress=100.0)

        restarted = self._make_orchestrator_with(job_service)

        assert restarted.get_analysis_results("M 31") == summary

    def test_job_without_stored_summary_reports_finished(self, tmp_path: Path) -> None:
        """A completed job with no saved summary still answers."""
        job_service = self._make_job_service(tmp_path)
        job = job_service.create_job(target_id="M 31", job_type="analysis", log_file=None)
        job_service.update_job(job.id, status="completed", progress=100.0)

        result = self._make_orchestrator_with(job_service).get_analysis_results("M 31")

        assert result == {"status": "finished", "jobId": job.id}


class TestChosenStages:
    """Verify the `stages` argument of `run_analysis` and its worker."""

    def _make_setup(
        self, target: Target, outcome: SimpleNamespace
    ) -> tuple[AnalysisOrchestrator, SimpleNamespace]:
        """Build an orchestrator whose library pipeline calls are recorded.

        Returns
        -------
        orchestrator : `AnalysisOrchestrator`
            The orchestrator, with a job service that records updates.
        pipelines : `SimpleNamespace`
            The recorded pipeline calls (``astrometry.run``,
            ``photometry.run``, ``spectroscopy.run``,
            ``spectroscopy.record_variation``), each answering ``outcome``.
        """
        pipelines = SimpleNamespace(
            astrometry=SimpleNamespace(run=MagicMock(return_value=outcome)),
            photometry=SimpleNamespace(run=MagicMock(return_value=outcome)),
            spectroscopy=SimpleNamespace(
                run=MagicMock(return_value=outcome), record_variation=MagicMock(return_value=outcome)
            ),
        )
        frames = SimpleNamespace(
            query=lambda subject, filter_name=None: [
                frame for frame in subject.frames if not frame.is_spectral
            ]
        )
        astrometrics = SimpleNamespace(
            processing=pipelines,
            targets=SimpleNamespace(frames=frames),
            observatories=SimpleNamespace(configurations=SimpleNamespace(get_default=lambda: None)),
        )
        orchestrator = _make_orchestrator(astrometrics=astrometrics)
        orchestrator._job_service = MagicMock()
        # The worker writes to the job's log file, so give it no path to write.
        orchestrator._job_service.get_job.return_value.log_file_path = None
        orchestrator._target_service.get_targets.return_value = target
        return orchestrator, pipelines

    @staticmethod
    def _outcome(**fields: object) -> SimpleNamespace:
        """Build a stand-in for the library's answer.

        Returns
        -------
        outcome : `SimpleNamespace`
            An answer with nothing run unless the fields say otherwise.
        """
        values = {"stages_run": [], "prerequisites_run": [], "stages_skipped": {}, "results": {}}
        values.update(fields)
        return SimpleNamespace(**values)

    def test_unknown_or_empty_stages_are_refused_before_a_job_starts(self) -> None:
        """Verify a bad stage name raises and no job is submitted."""
        orchestrator = _make_orchestrator()
        orchestrator._submit_job = MagicMock()

        with pytest.raises(InvalidArgumentError, match="asteroids"):
            orchestrator.run_analysis("M 57", [], stages=["photometry", "asteroids"])
        with pytest.raises(InvalidArgumentError):
            orchestrator.run_analysis("M 57", [], stages=[])

        orchestrator._submit_job.assert_not_called()

    def test_stages_are_kept_once_in_running_order(self) -> None:
        """Verify the checked list is deduplicated and ordered."""
        checked = AnalysisOrchestrator._checked_stages([
            "spectral_variation",
            "spectroscopy",
            "astrometry",
            "spectroscopy",
        ])

        assert checked == ["astrometry", "spectroscopy", "spectral_variation"]
        assert AnalysisOrchestrator._checked_stages(None) is None

    @staticmethod
    def _submitting_orchestrator(target: Target | None) -> AnalysisOrchestrator:
        """Build an orchestrator that records the job it would submit.

        Parameters
        ----------
        target : `Target` or `None`
            The target the target service answers with.

        Returns
        -------
        orchestrator : `AnalysisOrchestrator`
            The orchestrator, with ``_submit_job`` recorded.
        """
        orchestrator = _make_orchestrator()
        orchestrator._job_service = MagicMock()
        orchestrator._job_service.get_jobs_for_target.return_value = []
        orchestrator._submit_job = MagicMock(return_value="job1")
        orchestrator._config_service.get_logs_path.return_value = Path("/tmp")
        orchestrator._target_service.get_targets.return_value = target
        return orchestrator

    @staticmethod
    def _target_with_stacks(tmp_path: Path, imaging: bool, spectral: bool) -> Target:
        """Build a target with an imaging stack, a spectral stack, both, none.

        Returns
        -------
        target : `Target`
            The target, whose stack files exist in ``tmp_path``.
        """
        target = Target(id="M 57")
        if imaging:
            (tmp_path / "M_57_L.fits").write_bytes(b"")
            target.stacks.append(
                StackConfigurationResult(
                    configuration_key="main", stacked_image=str(tmp_path / "M_57_L.fits")
                )
            )
        if spectral:
            (tmp_path / "M_57_SPEC.fits").write_bytes(b"")
            target.stacks.append(
                StackConfigurationResult(
                    configuration_key="spectral",
                    filter="Star Analyzer 200",
                    stacked_image=str(tmp_path / "M_57_SPEC.fits"),
                )
            )
        return target

    @staticmethod
    def _stand_in_with_stacks(tmp_path: Path, spectral_too: bool = True) -> SimpleNamespace:
        """Build a target stand-in with an image stack and a spectral stack.

        Returns
        -------
        target : `SimpleNamespace`
            The stand-in, with ``stacks`` in the order image, spectrum. The
            files exist in ``tmp_path``.
        """
        stacks = []
        for name, filter_name in (("M_57_L.fits", "Luminance"), ("M_57_SPEC.fits", "Star Analyzer 200")):
            if filter_name == "Star Analyzer 200" and not spectral_too:
                continue
            (tmp_path / name).write_bytes(b"")
            stacks.append(
                SimpleNamespace(
                    configuration_key="ZWO@405mm",
                    configuration_id=None,
                    filter=filter_name,
                    stacked_image=str(tmp_path / name),
                    quality=SimpleNamespace(stacking=None),
                )
            )
        return SimpleNamespace(
            id="M 57",
            stacks=stacks,
        )

    def test_chosen_stages_reach_the_worker(self) -> None:
        """Verify `stages` reaches the job; sent files alone choose by kind."""
        orchestrator = self._submitting_orchestrator(None)

        reply = orchestrator.run_analysis("M 57", ["/lib/a.fits"], stages=["spectroscopy", "photometry"])
        orchestrator.run_analysis("M 57", ["/lib/a.fits"])

        assert orchestrator._submit_job.call_args_list[0].args[-2] == ["photometry", "spectroscopy"]
        assert reply["stages"] == ["photometry", "spectroscopy"]
        assert orchestrator._submit_job.call_args_list[1].args[-2] is None

    @pytest.mark.parametrize(
        ("imaging", "spectral", "files", "expected"),
        [
            (True, True, ["/lib/a.fits"], ["photometry", "spectroscopy"]),
            (True, True, [], ["photometry", "spectroscopy"]),
            (True, False, [], ["photometry"]),
            (False, True, [], ["spectroscopy"]),
            (True, False, ["/lib/a.fits"], None),
        ],
    )
    def test_the_backend_chooses_the_stages_when_none_are_given(
        self, tmp_path: Path, imaging: bool, spectral: bool, files: list[str], expected: list[str] | None
    ) -> None:
        """Verify the button's choice: both stacks, else the one stack sent."""
        orchestrator = self._submitting_orchestrator(self._target_with_stacks(tmp_path, imaging, spectral))

        reply = orchestrator.run_analysis("M 57", files)

        assert orchestrator._submit_job.call_args.args[-2] == expected
        assert reply["stages"] == expected

    def test_no_stack_and_no_files_is_refused(self, tmp_path: Path) -> None:
        """Verify a target with nothing to analyze is refused before a job."""
        orchestrator = self._submitting_orchestrator(self._target_with_stacks(tmp_path, False, False))

        with pytest.raises(NotFoundError, match="no stack to analyze"):
            orchestrator.run_analysis("M 57", [])

        orchestrator._submit_job.assert_not_called()

    def test_a_stage_with_nothing_to_work_on_is_refused(self, tmp_path: Path) -> None:
        """Verify spectroscopy with no spectral stack or files is refused."""
        orchestrator = self._submitting_orchestrator(self._target_with_stacks(tmp_path, True, False))

        with pytest.raises(NotFoundError, match="spectroscopy"):
            orchestrator.run_analysis("M 57", [], stages=["spectroscopy"])
        with pytest.raises(NotFoundError, match="spectral_variation"):
            orchestrator.run_analysis("M 57", [], stages=["spectral_variation"])

        orchestrator._submit_job.assert_not_called()

    def test_a_chosen_camera_and_optic_reach_the_worker(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify the stack of that camera and optic reaches the job."""
        target = self._target_with_stacks(tmp_path, True, True)
        orchestrator = self._submitting_orchestrator(target)
        found = MagicMock(
            return_value=SimpleNamespace(
                configuration_key="Nikon DSLR DSC D5300@300mm",
                camera="Nikon DSLR DSC D5300",
                focal_length_mm=300.0,
                stacked_image=str(tmp_path / "M_57_Nikon_300.fits"),
            )
        )
        monkeypatch.setattr(analysis_orchestrator, "stack_for_equipment", found)

        reply = orchestrator.run_analysis("M 57", [], camera_id="D5300", focal_length_mm=300.0)
        orchestrator.run_analysis("M 57", [], stages=["photometry"])

        found.assert_called_once_with(orchestrator.astrometrics, target, "D5300", 300.0)
        assert orchestrator._submit_job.call_args_list[0].args[-1] == {
            "stack_path": str(tmp_path / "M_57_Nikon_300.fits")
        }
        # Another camera has no spectral stack: the choice is photometry.
        assert orchestrator._submit_job.call_args_list[0].args[-2] == ["photometry"]
        assert reply["configuration"] == "Nikon DSLR DSC D5300@300mm"
        assert orchestrator._submit_job.call_args_list[1].args[-1] == {}

    def test_a_spectral_stage_for_another_camera_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify spectral stacks belong to the main configuration only."""
        orchestrator = self._submitting_orchestrator(self._target_with_stacks(tmp_path, True, True))
        monkeypatch.setattr(
            analysis_orchestrator,
            "stack_for_equipment",
            lambda *_arguments: SimpleNamespace(
                configuration_key="Nikon DSLR DSC D5300@300mm",
                camera="Nikon DSLR DSC D5300",
                focal_length_mm=300.0,
                stacked_image=str(tmp_path / "M_57_Nikon_300.fits"),
            ),
        )

        with pytest.raises(InvalidArgumentError, match="image stack"):
            orchestrator.run_analysis("M 57", [], stages=["spectroscopy"], camera_id="Nikon")

        orchestrator._submit_job.assert_not_called()

    def test_a_named_stack_reaches_the_worker(self, tmp_path: Path) -> None:
        """Verify ``stack_path`` pins that stack and its kind for the job."""
        target = self._stand_in_with_stacks(tmp_path)
        orchestrator = self._submitting_orchestrator(target)
        imaging, spectral = (stack.stacked_image for stack in target.stacks)

        reply = orchestrator.run_analysis("M 57", [], stack_path=imaging)
        orchestrator.run_analysis("M 57", [], stack_path=spectral)

        calls = orchestrator._submit_job.call_args_list
        assert calls[0].args[-1] == {"stack_path": imaging}
        assert calls[0].args[-2] == ["photometry"]
        assert reply["configuration"] == "ZWO@405mm"
        assert calls[1].args[-1] == {"stack_path": spectral, "spectral": True}
        assert calls[1].args[-2] == ["spectroscopy"]

    def test_a_path_that_is_no_stack_is_refused_with_the_stacks(self, tmp_path: Path) -> None:
        """Verify an unknown ``stack_path`` is refused with the stacks."""
        orchestrator = self._submitting_orchestrator(self._stand_in_with_stacks(tmp_path, spectral_too=False))

        with pytest.raises(InvalidArgumentError, match=r"not a stack of 'M 57'.*ZWO@405mm Luminance"):
            orchestrator.run_analysis("M 57", [], stack_path=str(tmp_path / "other.fits"))

        orchestrator._submit_job.assert_not_called()

    def test_a_stage_of_the_wrong_kind_for_the_named_stack_is_refused(self, tmp_path: Path) -> None:
        """Verify a stage of the wrong kind for the named stack is refused."""
        target = self._stand_in_with_stacks(tmp_path)
        orchestrator = self._submitting_orchestrator(target)
        imaging, spectral = (stack.stacked_image for stack in target.stacks)

        with pytest.raises(InvalidArgumentError, match="photometry needs an image stack"):
            orchestrator.run_analysis("M 57", [], stages=["photometry"], stack_path=spectral)
        with pytest.raises(InvalidArgumentError, match="spectroscopy needs a spectral stack"):
            orchestrator.run_analysis("M 57", [], stages=["spectroscopy"], stack_path=imaging)

        orchestrator._submit_job.assert_not_called()

    def test_a_named_spectral_stack_reaches_the_library(self) -> None:
        """Verify the library is given the named spectral stack."""
        target = Target(id="M 27", frames=[])
        orchestrator, pipelines = self._make_setup(target, self._outcome())

        orchestrator._run_chosen_stages(
            "job1",
            "M 27",
            [],
            None,
            ["astrometry", "spectroscopy"],
            {"stack_path": "/lib/spec_stack.fits", "spectral": True},
        )

        pipelines.astrometry.run.assert_called_once_with(target, "/lib/spec_stack.fits", force=False)
        assert pipelines.spectroscopy.run.call_args.args[:2] == (target, "/lib/spec_stack.fits")

    def test_another_configurations_stack_reaches_the_library(self) -> None:
        """Verify the pipelines are given that camera and optic's stack."""
        frame = FrameRecord(path="/lib/nikon.fits", role="LIGHT", filter="Luminance")
        target = Target(id="M 27", frames=[frame])
        orchestrator, pipelines = self._make_setup(target, self._outcome())

        orchestrator._run_chosen_stages(
            "job1",
            "M 27",
            ["/lib/nikon.fits"],
            None,
            ["astrometry", "photometry"],
            {"stack_path": "/lib/nikon_stack.fits"},
        )

        pipelines.astrometry.run.assert_called_once_with(target, "/lib/nikon_stack.fits", force=False)
        pipelines.photometry.run.assert_called_once_with(target, "/lib/nikon_stack.fits", None)

    def test_a_target_with_stacks_uses_them_and_ignores_the_sent_files(self, tmp_path: Path) -> None:
        """Verify stacks win over sent files; spectroscopy keeps its limit."""
        imaging_stack = tmp_path / "stack.fits"
        spectral_stack = tmp_path / "spec_stack.fits"
        imaging_stack.write_bytes(b"")
        spectral_stack.write_bytes(b"")
        target = Target(
            id="HasStacksTarget",
            stacks=[
                StackConfigurationResult(configuration_key="main", stacked_image=str(imaging_stack)),
                StackConfigurationResult(
                    configuration_key="main", filter="Star Analyzer 200", stacked_image=str(spectral_stack)
                ),
            ],
            frames=[FrameRecord(path="/lib/spec.fits", role="LIGHT", filter="SPEC")],
        )
        orchestrator, pipelines = self._make_setup(
            target, self._outcome(stages_run=["astrometry", "spectroscopy"], prerequisites_run=["astrometry"])
        )

        result = orchestrator._run_chosen_stages(
            "job1", "HasStacksTarget", ["/lib/light.fits", "/lib/spec.fits"], "L", ["spectroscopy"]
        )

        pipelines.spectroscopy.run.assert_called_once_with(target, str(spectral_stack), max_stars=10)
        pipelines.astrometry.run.assert_not_called()
        assert result["prerequisitesRun"] == ["astrometry"]
        assert result["message"] == ("Astrometry \u2192 Spectroscopy")
        orchestrator._job_service.update_job.assert_any_call("job1", status_message=result["message"])

    def test_a_target_without_stacks_uses_the_sent_files(self) -> None:
        """Verify the sent files stand in for the stacks the target lacks."""
        target = Target(
            id="NoStacksTarget",
            frames=[
                FrameRecord(path="/lib/light.fits", role="LIGHT", filter="Luminance"),
                FrameRecord(path="/lib/spec.fits", role="LIGHT", filter="SPEC"),
            ],
        )
        orchestrator, pipelines = self._make_setup(target, self._outcome())

        orchestrator._run_chosen_stages(
            "job1",
            "NoStacksTarget",
            ["/lib/spec.fits", "/lib/light.fits"],
            "L",
            ["astrometry", "spectroscopy"],
        )

        pipelines.astrometry.run.assert_called_once_with(target, "/lib/light.fits", force=False)
        pipelines.spectroscopy.run.assert_called_once_with(target, "/lib/spec.fits", max_stars=None)

    def test_skipped_stages_are_reported_with_their_reasons(self) -> None:
        """Verify the job message and result name each skipped stage.

        Photometry asked for alone never runs astrometry; the library's skip
        sentence reaches the result in full and the message in short.
        """
        reason = "needs astrometry: its result is missing; run processing.astrometry.run(target, stack) first"
        target = Target(id="SkippedTarget")
        orchestrator, _pipelines = self._make_setup(
            target,
            self._outcome(
                stages_skipped={"photometry": reason},
                results={"photometry": {"status": "skipped", "reason": reason}},
            ),
        )

        result = orchestrator._run_chosen_stages("job1", "SkippedTarget", [], "L", ["photometry"])

        assert result["stagesSkipped"] == {"photometry": reason}
        assert result["message"] == "Photometry (skipped: needs astrometry)"
        assert result["results"] == {"photometry": "skipped"}

    def test_spectral_variation_follows_the_sent_raw_spectral_frames(self) -> None:
        """Verify the sent raw spectral frames become the stage's frames."""
        spec_a = FrameRecord(path="/lib/a.fits", role="LIGHT", filter="SPEC")
        spec_b = FrameRecord(path="/lib/b.fits", role="LIGHT", filter="SPEC")
        target = Target(id="VariationTarget", frames=[spec_a, spec_b])
        orchestrator, pipelines = self._make_setup(target, self._outcome(stages_run=["spectral_variation"]))

        orchestrator._run_chosen_stages(
            "job1", "VariationTarget", ["/lib/b.fits"], "SPEC", ["spectral_variation"]
        )

        pipelines.spectroscopy.record_variation.assert_called_once_with(target, [spec_b])

    def test_a_skipped_spectral_variation_reason_is_in_the_message(self) -> None:
        """Verify a stage skipped for too few frames says why."""
        target = Target(id="FewFramesTarget")
        orchestrator, _pipelines = self._make_setup(
            target,
            self._outcome(
                stages_run=["spectral_variation"],
                results={
                    "spectral_variation": {
                        "status": "skipped",
                        "reason": "no session has 2 or more raw spectral frames",
                    }
                },
            ),
        )

        result = orchestrator._run_chosen_stages(
            "job1", "FewFramesTarget", [], "SPEC", ["spectral_variation"]
        )

        assert result["message"] == "Spectral Variation (skipped)"

    def test_the_worker_routes_chosen_stages_to_the_library_call(self) -> None:
        """Verify `_start_analysis_task` takes the `stages` path when given."""
        target = Target(id="RoutedTarget")
        orchestrator, pipelines = self._make_setup(target, self._outcome(stages_run=["astrometry"]))
        orchestrator._run_photometry_analysis = MagicMock()

        orchestrator._start_analysis_task("job1", "RoutedTarget", [], "L", "photometry", ["astrometry"])

        pipelines.astrometry.run.assert_called_once()
        orchestrator._run_photometry_analysis.assert_not_called()


class TestRecordedSteps:
    """Verify a chosen-stages run records its steps on the job."""

    def test_an_added_prerequisite_is_recorded_while_running_and_after(self, tmp_path: Path) -> None:
        """Save the request first, then the prerequisites and the outcome."""
        job_service = JobService(JobStore(str(tmp_path / "jobs.db")))
        job = job_service.create_job(target_id="M 31", job_type="analysis", log_file=None)
        seen_while_running: list[dict] = []

        def run(target: object, *arguments: object, **options: object) -> SimpleNamespace:
            """Stand in for the library, noting the record before it answers.

            Returns
            -------
            outcome : `SimpleNamespace`
                An answer where astrometry was added and both stages ran.
            """
            seen_while_running.append(job_service.get_job(job.id).input_metrics["steps"])
            return SimpleNamespace(
                stages_run=["astrometry", "photometry"],
                prerequisites_run=["astrometry"],
                stages_skipped={},
                results={},
            )

        astrometrics = SimpleNamespace(
            processing=SimpleNamespace(photometry=SimpleNamespace(run=run)),
            observatories=SimpleNamespace(configurations=SimpleNamespace(get_default=lambda: None)),
        )
        orchestrator = _make_orchestrator(astrometrics=astrometrics)
        orchestrator._job_service = job_service
        orchestrator._target_service.get_targets.return_value = Target(id="M 31")

        orchestrator._run_chosen_stages(job.id, "M 31", [], None, ["photometry"])

        assert seen_while_running[0]["requested"] == ["photometry"]
        assert "finished" not in seen_while_running[0]
        final = job_service.get_job(job.id).input_metrics["steps"]
        assert final["run"] == ["astrometry", "photometry"]
        assert final["prerequisites"] == ["astrometry"]
        assert final["skipped"] == {}
        assert final["finished"] is True

    def test_a_skipped_stage_is_recorded_with_its_reason(self, tmp_path: Path) -> None:
        """List a skipped stage as skipped, not as run."""
        job_service = JobService(JobStore(str(tmp_path / "jobs.db")))
        job = job_service.create_job(target_id="M 31", job_type="analysis", log_file=None)
        outcome = SimpleNamespace(
            stages_run=[],
            prerequisites_run=[],
            stages_skipped={"photometry": "needs astrometry: no stack"},
            results={"photometry": {"status": "skipped", "reason": "needs astrometry: no stack"}},
        )
        astrometrics = SimpleNamespace(
            processing=SimpleNamespace(photometry=SimpleNamespace(run=MagicMock(return_value=outcome))),
            observatories=SimpleNamespace(configurations=SimpleNamespace(get_default=lambda: None)),
        )
        orchestrator = _make_orchestrator(astrometrics=astrometrics)
        orchestrator._job_service = job_service
        orchestrator._target_service.get_targets.return_value = Target(id="M 31")

        orchestrator._run_chosen_stages(job.id, "M 31", [], None, ["photometry"])

        final = job_service.get_job(job.id).input_metrics["steps"]
        assert final["run"] == []
        assert final["skipped"] == {"photometry": "needs astrometry: no stack"}


class TestCancelAnalysis:
    """Verify cancelling an analysis job stops it and marks it cancelled."""

    def test_cancel_while_waiting_for_a_slot_ends_the_job_as_cancelled(self, tmp_path: Path) -> None:
        """A job queued for a slot gives up and is cancelled, not failed."""
        import threading
        import time

        from astrometricslib.foundation.storage.process_locks import acquire_resource_slot

        slot_held = threading.Event()
        release_slot = threading.Event()

        def hold_the_only_slot() -> None:
            """Hold the only slot, in a thread of its own, until released."""
            with acquire_resource_slot(None, "cancel_analysis_test", 1):
                slot_held.set()
                release_slot.wait(30)

        holder = threading.Thread(target=hold_the_only_slot)
        holder.start()
        assert slot_held.wait(10)

        orchestrator = _make_orchestrator()
        orchestrator._job_service = JobService(JobStore(str(tmp_path / "jobs.db")))

        def wait_for_slot(*_arguments: object) -> dict:
            """Queue for the slot the way the analysis does.

            Returns
            -------
            result : `dict`
                Never reached while the slot is held.
            """
            with acquire_resource_slot(None, "cancel_analysis_test", 1, poll_interval_seconds=0.05):
                return {"status": "finished"}

        orchestrator._run_analysis_task_body = wait_for_slot  # type: ignore[method-assign]
        job_id = orchestrator._submit_job(
            "M 52", "analysis", orchestrator._start_analysis_task, ["f.fits"], None
        )
        end = time.monotonic() + 10
        while job_id not in orchestrator._analysis_abandonments:
            assert time.monotonic() < end, "the job never started"
            time.sleep(0.02)

        answer = orchestrator.cancel_analysis("M 52")

        orchestrator._jobs[job_id]["future"].result(timeout=10)
        release_slot.set()
        holder.join(10)
        record = orchestrator._job_service.get_job(job_id)
        assert answer["cancelled"] is True
        assert record.status == "cancelled"
        assert record.message == "Cancelled by user"
        assert job_id not in orchestrator._analysis_abandonments
