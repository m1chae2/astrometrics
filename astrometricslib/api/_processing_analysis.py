"""Purpose: The analysis pipelines of the processing sub-API.

Description: Four objects, one per analysis pipeline, each reached from
``Astrometrics.processing``:

* `AstrometryPipeline` (``processing.astrometry``): plate solve a target's
  stack, record its stars and name the detected ones (`run`; the names are
  read from the stack entry's ``field_stars``), and solve one
  image in memory (`solve`).
* `PhotometryPipeline` (``processing.photometry``): measure star brightness
  across a target's frames (`run`).
* `SpectroscopyPipeline` (``processing.spectroscopy``): extract the spectra
  of a spectral stack (`run`) and follow them across the raw frames
  (`record_variation`).
* `AsteroidPipeline` (``processing.asteroids``): the experimental search
  for moving objects (`run`).

There is no call that runs every pipeline: a script, and the app's Analyze
Target button, call each pipeline in turn. Astrometry is the core layer:
photometry and spectroscopy only read its plate solution and never run it.
Without a current solution on the stack they are skipped, with the reason
``needs astrometry: ...``, so run ``processing.astrometry.run(target, stack)``
first. Every run names its stack: ``stack`` has no default. (Until
issue 182 they ran astrometry themselves when its result was missing or out
of date.) Every run records a job. Each method is a thin wrapper of one
owner function, which it names.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from astrometricslib.api._target_frames import _check_target
from astrometricslib.models.plate_solution import PlateSolution
from astrometricslib.models.processing_results import ProcessTargetResult
from astrometricslib.models.target import Target
from astrometricslib.pipelines.pipeline_runs import StackChoice
from astrometricslib.pipelines.shared.frame_choice import FrameChoice

if TYPE_CHECKING:
    from astrometricslib.api.processing import ProcessingPipelines

__all__ = ["AsteroidPipeline", "AstrometryPipeline", "PhotometryPipeline", "SpectroscopyPipeline"]


@dataclass
class _Pipeline:
    """The shared part of the analysis pipeline objects.

    Parameters
    ----------
    _pipelines : `ProcessingPipelines`
        The processing sub-API the pipeline belongs to.
    """

    _pipelines: ProcessingPipelines


class AstrometryPipeline(_Pipeline):
    """Plate solve stacks and images, and name their stars."""

    def run(self, target: Target, stack: StackChoice, force: bool = False) -> ProcessTargetResult:
        """Plate solve a target's stack, record its stars and name them.

        The run solves the stack, saves the solution in the stack's header
        (never a pointing read from the header), records the stars and, as its
        last step, names the stack's detected stars from Gaia and SIMBAD. The
        names are saved beside the stack and read from the stack entry in
        ``target.stacks`` (its ``field_stars`` and ``wcs``). A single
        frame, or a stack with no plate solution, is not named; the result
        says why. A naming failure leaves the run's own result in place,
        with a note in ``results["astrometry"]["identification"]``.

        Each stack keeps its own astrometry summary
        (``stack.quality.astrometry``), so a run replaces the summary of the
        stack it solved and leaves every other stack's as it was. Save the
        target afterwards with ``targets.update(target)``.

        Without ``force``, a stack nothing has changed on is skipped: the
        names are current, SIMBAD answered and no Gaia tile was missing last
        time, the pipeline versions are the current ones and the stack has
        its astrometry summary. The result then holds a
        ``"skipped"`` entry with the reason, and nothing is written.

        Owner: astrometricslib.pipelines.pipeline_runs.run_astrometry

        Parameters
        ----------
        target : `Target`
            The target.
        stack : `StackConfigurationResult` or `str`
            The stack to solve: one of ``target.stacks``, or the path of a
            stack or image.
        force : `bool`, optional
            Run even when the stack's names are current. `False` by default.

        Returns
        -------
        result : `ProcessTargetResult`
            The astrometry result under ``results["astrometry"]`` (or a
            ``"skipped"`` entry and its reason in ``stages_skipped``) and the
            target's quality summaries afterwards.
        """
        from astrometricslib.pipelines.pipeline_runs import run_astrometry

        pipelines = self._pipelines
        return run_astrometry(
            _check_target(target),
            stack,
            force,
            storage=pipelines._storage,
            config=pipelines._config,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )

    def solve(self, path: str) -> PlateSolution | None:
        """Work out where on the sky an image points, from its stars.

        Plate solving matches the pattern of stars in the image against a
        star catalog. The result is a World Coordinate System (WCS): the
        mapping from each pixel to a sky position. Nothing is written.

        Owner:
            astrometricslib.pipelines.astrometry.processing.star_identifier.solve_image

        Parameters
        ----------
        path : `str`
            The FITS file to solve.

        Returns
        -------
        solution : `PlateSolution` or `None`
            Fields: ``path``, ``ra_deg`` and ``dec_deg`` (the image center,
            ICRS degrees), ``pixel_scale_arcsec``, ``rotation_deg`` (where the
            image's +y axis points, degrees from north toward east),
            ``width``, ``height`` and ``wcs_header`` (the sky map's header
            cards; ``astropy.wcs.WCS(solution.wcs_header)`` rebuilds the
            mapping). `None` when the image cannot be read or too few stars
            are found to try a solve. When a solve is tried and the star
            pattern cannot be matched, `PlateSolveFailedError` is raised.
        """
        from astrometricslib.pipelines.astrometry.processing.star_identifier import solve_image

        return solve_image(path, config=self._pipelines._config, drivers=self._pipelines._drivers)


class PhotometryPipeline(_Pipeline):
    """Measure star brightness across a target's frames."""

    def run(
        self, target: Target, stack: StackChoice, frames: FrameChoice | None = None
    ) -> ProcessTargetResult:
        """Measure the brightness of a target's stars, night by night.

        Photometry names its stars with the stack's plate solution. It reads
        astrometry's result on the stack and never runs astrometry: run
        ``processing.astrometry.run(target, stack)`` first. When the
        stack's solution is missing, older than the stack, or the stack could
        not be solved, photometry is skipped, not failed:
        ``results["photometry"]`` is ``{"status": "skipped", ...}`` and
        ``stages_skipped["photometry"]`` holds the reason ``needs
        astrometry: <why>; run processing.astrometry.run(target, stack)
        first``,
        which the job also lists as a warning. (Until issue 182 this call
        ran astrometry itself first.) Only frames of one camera and one optic
        are measured: those of the analyzed stack. The result replaces the
        target's saved photometry summary, which stays on the target (it
        combines frames over many nights) and lists the stack the run named
        in its ``stacks_used``. Save the target afterwards with
        ``targets.update(target)``.

        Owner: astrometricslib.pipelines.pipeline_runs.run_photometry

        Parameters
        ----------
        target : `Target`
            The target.
        stack : `StackConfigurationResult` or `str`
            The stack to analyze: one of ``target.stacks``, or the path of an
            image astrometry solved when the target has no stack. Its plate
            solution must already be there.
        frames : `FrameChoice`, optional
            The frames to measure, such as
            ``targets.frames.query(target, filter_name="V")``. Frames of more
            than one camera or optic are refused, with each group and its
            count. Left out, the frames of the analyzed stack's camera and
            optic.

        Returns
        -------
        result : `ProcessTargetResult`
            The photometry result under ``results["photometry"]``, or the
            skipped entry and its reason in ``stages_skipped``.
            ``prerequisites_run`` stays empty.
        """
        from astrometricslib.pipelines.pipeline_runs import run_photometry

        pipelines = self._pipelines
        return run_photometry(
            _check_target(target),
            frames,
            stack=stack,
            storage=pipelines._storage,
            config=pipelines._config,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )


class SpectroscopyPipeline(_Pipeline):
    """Extract spectra from spectral stacks and follow them across frames."""

    def run(self, target: Target, stack: StackChoice, *, max_stars: int | None = None) -> ProcessTargetResult:
        """Extract and classify the spectra of a target's spectral stack.

        Spectroscopy takes its field center and star names from a plate
        solution and never runs astrometry. The solution is the target's
        solved imaging stack's of the same camera and optic, else the
        spectral stack's own when ``processing.astrometry.run(target,
        spectral_stack)`` has solved it. The summary is kept on the spectral
        stack (``stack.quality.spectroscopy``). With neither, spectroscopy is
        skipped, not failed: ``stages_skipped["spectroscopy"]`` holds the
        reason ``needs astrometry: <why>; run ... first``, which the job
        also lists as a warning. (Until issue 182 this call ran astrometry
        on the imaging stack first.) A target with no spectral data is
        skipped, with a ``{"status": "skipped", ...}`` entry, not an error.
        Save the target afterwards with ``targets.update(target)``.

        Owner: astrometricslib.pipelines.pipeline_runs.run_spectroscopy

        Parameters
        ----------
        target : `Target`
            The target.
        stack : `StackConfigurationResult` or `str`
            The spectral stack, one of ``target.stacks``, or its path (or a
            raw spectral frame).
        max_stars : `int`, optional
            The most stars to process, brightest first, at least 1. Left
            out, every usable identified star.

        Returns
        -------
        result : `ProcessTargetResult`
            The spectroscopy result under ``results["spectroscopy"]``, or
            the skipped entry and its reason in ``stages_skipped``.
        """
        from astrometricslib.pipelines.pipeline_runs import run_spectroscopy

        pipelines = self._pipelines
        return run_spectroscopy(
            _check_target(target),
            stack,
            max_stars=max_stars,
            storage=pipelines._storage,
            config=pipelines._config,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )

    def record_variation(self, target: Target, frames: FrameChoice | None = None) -> ProcessTargetResult:
        """Follow each star's spectrum across a target's raw spectral frames.

        One observing night at a time; a night with fewer than two frames is
        skipped, with the reason in the result. Spectroscopy runs first, on
        the newest spectral stack, when that stack's result is missing or
        older than the stack; when it has no plate solution to read, both
        are skipped with the reason ``needs spectroscopy: needs astrometry:
        ...``. The summary stays on the target, in
        ``quality.spectroscopy_variation``, and lists the newest spectral
        stack as the stack used. The stack's spectra stay as they are.

        Owner:
            astrometricslib.pipelines.pipeline_runs.record_spectral_variation

        Parameters
        ----------
        target : `Target`
            The target.
        frames : `FrameChoice`, optional
            The raw spectral frames to follow, such as
            ``targets.frames.query(target, filter_name="SPEC")``. Left out,
            the spectral frames of the analyzed camera.

        Returns
        -------
        result : `ProcessTargetResult`
            The result under ``results["spectral_variation"]``.
        """
        from astrometricslib.pipelines.pipeline_runs import record_spectral_variation

        pipelines = self._pipelines
        return record_spectral_variation(
            _check_target(target),
            frames,
            storage=pipelines._storage,
            config=pipelines._config,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )


class AsteroidPipeline(_Pipeline):
    """Search a target's frames for moving objects (experimental)."""

    def run(self, target: Target, stack: StackChoice) -> ProcessTargetResult:
        """Search a target's stack and frames for asteroids.

        The search is experimental: its false-positive rate is not measured
        on real data, so a person should check what it finds. It needs a
        stack.

        Owner: astrometricslib.pipelines.pipeline_runs.run_asteroid_search

        Parameters
        ----------
        target : `Target`
            The target.
        stack : `StackConfigurationResult` or `str`
            The stack to search: one of ``target.stacks``, or the path of its
            stacked file.

        Returns
        -------
        result : `ProcessTargetResult`
            The search's result under ``results["asteroids"]``.
        """
        from astrometricslib.pipelines.pipeline_runs import run_asteroid_search

        pipelines = self._pipelines
        return run_asteroid_search(
            _check_target(target),
            stack,
            storage=pipelines._storage,
            config=pipelines._config,
            measured_at=datetime.now(UTC),
        )
