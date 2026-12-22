"""Purpose: Unit tests for the driver interfaces and the Siril stacking driver.

Description: The stacking pipeline talks to an engine through
`StackingDriver`.
These tests check the settings and result objects, that the Siril adapter
passes the settings to the driver and returns the driver's diagnostics in the
result, and that the pipeline's runner works with an engine that is not Siril
at all, and that each driver interface is abstract and implemented.
"""

from collections.abc import Callable
from dataclasses import fields
from pathlib import Path
from typing import Any, cast

import pytest

from astrometricslib._internal.drivers.interfaces.stacking_driver import (
    PipelineSteps,
    StackRunResult,
    StackSettings,
)
from astrometricslib._internal.drivers.siril.stacking.stacking_driver import SirilStackingDriver
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking.stack_runner import run_stack


class FakeSirilDriver:
    """A stand-in for `ImageProcessing` that records its call."""

    siril_executable = "siril-not-installed"

    def __init__(self) -> None:
        """Start with no calls and empty diagnostics."""
        self.calls: list[dict[str, Any]] = []
        self.last_run_diagnostics: dict[str, Any] = {"num_lights": 3}

    def process_target(self, request: Any) -> str:
        """Record the request's fields and return a path.

        Returns
        -------
        path : `str`
            A made-up stack path.
        """
        self.calls.append({item.name: getattr(request, item.name) for item in fields(request)})
        return "/stacks/M_42_L_Stacked.fits"


class OtherEngine:
    """A stacking engine that is not Siril. It writes a small FITS file."""

    name = "OtherStacker"

    def __init__(self, directory: Path) -> None:
        """Remember where to write stacks."""
        self.directory = directory
        self.batches: list[tuple[int, str | None]] = []
        self.steps: list[PipelineSteps | None] = []

    def version(self) -> str | None:
        """Report a made-up version.

        Returns
        -------
        version : `str`
            The version.
        """
        return "9.9"

    def read_stack_artifacts(self, stacked_path: str) -> dict[str, Any]:
        """Report one frame's registration and a rejected share.

        Returns
        -------
        artifacts : `dict`
            Made-up values.
        """
        return {"registration_frames": [{"dx": 0.0}], "rejected_pixel_fraction": 0.02}

    def stack_batch(
        self,
        frames: list[Any],
        target_id: str,
        output_file: str,
        log_file: str | None,
        is_spectral: bool,
        settings: StackSettings,
        registration: str | None = None,
        job_id: str | None = None,
        steps: PipelineSteps | None = None,
    ) -> StackRunResult:
        """Write a stack and report it.

        Returns
        -------
        result : `StackRunResult`
            A stack of constant pixels.
        """
        import numpy as np
        from astropy.io import fits

        self.batches.append((len(frames), registration))
        self.steps.append(steps)
        path = self.directory / output_file
        fits.writeto(path, np.full((20, 20), 5.0, dtype=np.float32), overwrite=True)
        return StackRunResult(str(path), {"num_lights": len(frames)}, self.name, self.version())


def test_settings_list_only_the_options_that_were_given() -> None:
    """`as_options` leaves out the settings that are `None`."""
    options = StackSettings(rejection_sigma=(3.0, 3.0), generate_rejmap=True).as_options()
    assert options == {"rejection_sigma": (3.0, 3.0), "generate_rejmap": True}


def test_the_siril_adapter_passes_settings_and_returns_diagnostics() -> None:
    """Settings reach `process_target`; diagnostics come back in the result."""
    driver = FakeSirilDriver()
    engine = SirilStackingDriver(driver)
    result = engine.stack_batch(
        [{"path": "a.fits"}],
        "M 42",
        "M_42_L_Stacked.fits",
        None,
        False,
        StackSettings(filter_wfwhm="90%"),
        registration="relaxed",
    )
    assert result.stacked_path == "/stacks/M_42_L_Stacked.fits"
    assert result.diagnostics == {"num_lights": 3}
    assert result.engine_name == "Siril"
    call = driver.calls[0]
    assert call["filter_wfwhm"] == "90%"
    assert call["spectral_star_detection"] == "relaxed"
    assert call["is_spectral"] is False


def test_the_adapter_leaves_registration_out_when_not_given() -> None:
    """No registration name leaves ``spectral_star_detection`` default."""
    driver = FakeSirilDriver()
    SirilStackingDriver(driver).stack_batch([], "M 42", "out.fits", None, False, StackSettings())
    assert driver.calls[0]["spectral_star_detection"] == "standard"


def test_the_runner_works_with_an_engine_that_is_not_siril(tmp_path: Path) -> None:
    """The runner needs only the engine contract, and records the engine."""
    engine = OtherEngine(tmp_path)
    frames = [make_frame(path="a.fits", exposure_s="30"), make_frame(path="b.fits", exposure_s="30")]
    path, diagnostics = run_stack(engine, frames, "M 42", "M_42_L_Stacked.fits", None, False)
    assert path == str(tmp_path / "M_42_L_Stacked.fits")
    assert engine.batches == [(2, None)]
    assert diagnostics["stacking_engine"] == "OtherStacker"
    assert diagnostics["stacking_engine_version"] == "9.9"
    assert diagnostics["rejected_pixel_fraction"] == pytest.approx(0.02)
    assert diagnostics["registration_frames"] == [{"dx": 0.0}]


def test_the_runner_hands_the_engine_the_pipelines_own_steps(tmp_path: Path) -> None:
    """The engine gets the pipeline's flat assessment and frame alignment."""
    from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import assess_flats
    from astrometricslib.pipelines.stacking.processing.spectral_frame_alignment import (
        align_calibrated_frames,
    )

    engine = OtherEngine(tmp_path)
    run_stack(
        engine, [make_frame(path="a.fits", exposure_s="30")], "M 42", "M_42_L_Stacked.fits", None, False
    )
    steps = engine.steps[0]
    assert steps is not None
    assert steps.assess_flats is assess_flats
    assert steps.align_frames is align_calibrated_frames


def test_the_adapter_passes_the_pipeline_steps_to_siril() -> None:
    """`SirilStackingDriver` forwards the steps to `process_target`."""
    driver = FakeSirilDriver()
    steps = PipelineSteps()
    SirilStackingDriver(driver).stack_batch([], "M 42", "out.fits", None, False, StackSettings(), steps=steps)
    assert driver.calls[0]["steps"] is steps


def test_the_job_id_reaches_the_engine() -> None:
    """A tracked job's id is passed through to `process_target`."""
    driver = FakeSirilDriver()
    SirilStackingDriver(driver).stack_batch(
        [], "M 42", "out.fits", None, False, StackSettings(), job_id="job-7"
    )
    assert driver.calls[0]["job_id"] == "job-7"


def test_the_driver_interfaces_cannot_be_built_without_their_methods() -> None:
    """Each driver interface is an abstract base class."""
    import pytest

    from astrometricslib._internal.drivers.interfaces import PlateSolveDriver, SimbadDriver, StackingDriver

    for interface in (StackingDriver, PlateSolveDriver, SimbadDriver):
        build = cast("Callable[[], object]", interface)
        with pytest.raises(TypeError):
            build()


def test_the_concrete_drivers_implement_their_interfaces() -> None:
    """Each concrete driver implements its interface."""
    from astrometricslib._internal.drivers.astroquery_simbad_driver import AstroquerySimbadDriver
    from astrometricslib._internal.drivers.interfaces import PlateSolveDriver, SimbadDriver, StackingDriver
    from astrometricslib._internal.drivers.siril.astrometry.solve_driver import SirilPlateSolveDriver

    assert issubclass(SirilStackingDriver, StackingDriver)
    assert issubclass(SirilPlateSolveDriver, PlateSolveDriver)
    assert issubclass(AstroquerySimbadDriver, SimbadDriver)


def test_open_in_viewer_launches_siril_with_the_session_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Siril driver opens the file with the session's Siril command."""
    launches: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "astrometricslib._internal.drivers.siril.core.session.launch_siril_gui",
        lambda siril_executable, file_path: launches.append((siril_executable, file_path)),
    )

    SirilStackingDriver(session=FakeSirilDriver()).open_in_viewer("/stacks/M_42_L_Stacked.fits")

    assert launches == [("siril-not-installed", "/stacks/M_42_L_Stacked.fits")]


def test_launch_siril_gui_starts_the_program_detached_and_logs_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Siril starts detached beside the file; a start failure is not raised."""
    from astrometricslib._internal.drivers.siril.core import session

    calls: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(session.subprocess, "Popen", lambda args, **kwargs: calls.append((args, kwargs)))

    session.launch_siril_gui("flatpak run org.siril.Siril", "/stacks/M 42/stack.fits")

    args, kwargs = calls[0]
    assert args == ["flatpak", "run", "org.siril.Siril", "/stacks/M 42/stack.fits"]
    assert kwargs["cwd"] == "/stacks/M 42"
    assert kwargs["start_new_session"] is True

    def fail(args: list[str], **kwargs: Any) -> None:
        """Pretend the program is not installed.

        Raises
        ------
        FileNotFoundError
            Always.
        """
        raise FileNotFoundError("no siril")

    monkeypatch.setattr(session.subprocess, "Popen", fail)
    session.launch_siril_gui("siril", "/stacks/stack.fits")
