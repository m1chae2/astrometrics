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
  of a spectral stack (`run`), and look at the spectrum in one frame
  (`check_frame`).
* `AsteroidPipeline` (``processing.asteroids``): the experimental search
  for moving objects (`run`).

There is no call that runs every pipeline: a script, and the app's Analyze
Target button, call each pipeline in turn. Astrometry is the core layer:
photometry and spectroscopy only read its plate solution and never run it.
Without a current solution and star identification on the stack they are
skipped, with the reason ``needs astrometry on the current stack: ...`` (and
``needs astrometry: ...`` for a spectral stack with no solution at all), so
run ``processing.astrometry.run(stack)`` first.
Every run takes the stack it works on, one of ``target.stacks``. Every run
records a job, saves its own results (unless it is called with
``save=False``) and returns a `RunResult`. Each
method is a thin wrapper of one owner function, which it names.
"""

import copy
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from astrometricslib.api._target_frames import _check_target
from astrometricslib.models.plate_solution import PlateSolution
from astrometricslib.models.processing_results import RunResult
from astrometricslib.models.quality.spectral_frame_check import SpectralFrameCheck
from astrometricslib.models.target import Stack, Target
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

    def run(self, stack: Stack, *, force: bool = False, save: bool = True) -> RunResult:
        """Plate solve a target's stack, record its stars and name them.

        The run solves the stack, saves the solution in the stack's header
        (never a pointing read from the header), records the stars and, as its
        last step, names the stack's detected stars from Gaia and SIMBAD. The
        names are saved beside the stack and read from the stack entry in
        ``target.stacks`` (its ``field_stars`` and ``wcs``). A stack with no
        plate solution is not named; the result says why. A naming failure
        leaves the run's own result in place, with a line in
        ``result.notes``.

        Each stack keeps its own result, so a run replaces that of the stack
        it solved and leaves every other stack's as it was. It fills in the
        ``matched_star_count`` and ``position_rms_arcsec`` of the stack's
        ``quality``. The run saves its own results.

        Without ``force``, a stack nothing has changed on is skipped: the
        names are current, SIMBAD answered and no Gaia tile was missing last
        time, the pipeline versions are the current ones and the stack has
        its astrometry summary. The result then says ``"skipped"`` with the
        reason, and nothing new is written.

        Owner: astrometricslib.pipelines.pipeline_runs.run_astrometry

        Parameters
        ----------
        stack : `Stack`
            The stack to solve, one of ``target.stacks``. For an image that
            is no stack, use `solve`.
        force : `bool`, optional
            Run even when the stack's names are current. `False` by default.
        save : `bool`, optional
            `False` does the same work and saves nothing: the library, its
            files and ``stack`` stay as they were. It also works while the
            app or another program is using the library, and on a stack made
            with ``save=False``, which a run that saves refuses. The work is
            always done, as with ``force``. See the notes.

        Returns
        -------
        result : `RunResult`
            The job, the outcome and the stack. Read the solution and the
            stars from ``result.stack``.

        Notes
        -----
        With ``save=False`` the run works on a temporary copy of the library,
        which needs free disk space for its database and the target's stacks.
        ``result.stack`` is the copy of the stack, and the files the run made
        are beside it. They are removed when the program that made them ends,
        so copy what you want to keep. ``result.notes`` lists the checks that
        failed.
        """
        from astrometricslib.pipelines.pipeline_runs import run_astrometry

        pipelines = self._pipelines
        if not save:
            return pipelines._run_unsaved(
                stack, lambda copied, stack: copied.astrometry.run(stack, force=True)
            )
        target, stack = pipelines._owner_of(stack)
        return run_astrometry(
            target,
            stack,
            force,
            storage=pipelines._storage,
            save=pipelines._save_of(target),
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
        self, stack: Stack, frames: FrameChoice | None = None, *, force: bool = False, save: bool = True
    ) -> RunResult:
        """Measure the brightness of a target's stars, night by night.

        Each frame is calibrated before it is measured: the dark (or the
        bias) is subtracted and the frame divided by the flat, with the
        calibration frames stacking would choose. A frame with no matching
        dark or flat is measured without it, which the job lists as a
        warning, and a night without a flat is not compared with nights that
        have one.

        Photometry takes its star list and the names from the stack's
        astrometry result (its identification file), and every frame's sky map
        from the stack's registration. It never runs astrometry: run
        ``processing.astrometry.run(stack)`` first. When the stack's
        astrometry is missing, older than the stack, has no star
        identification, or the stack could not be solved, photometry is
        skipped, not failed: ``result.outcome`` is ``"skipped"`` and
        ``result.reason`` is ``needs astrometry on the current stack:
        <why>; run processing.astrometry.run(stack) first``, which
        the job also lists as a warning. Only
        frames of one camera and one optic are measured: those of the analyzed
        stack, and not the frames the stack set aside. Every star of the stack
        is measured, but only the stars whose light curve reaches a
        signal-to-noise of 250 in an exposure group are saved. A run replaces
        the target's saved light curves. The run saves its own results. It
        replaces only the points of the frames it measures, so a run of
        another camera keeps them.

        Without ``force``, a run with nothing new to do is skipped: the
        stack, its plate solution, the frames, the settings, the camera
        profile and the pipeline version are the same as last time, the saved
        light curves are still there, and nothing was missing that a new run
        could get. The result then says ``"skipped"`` with the reason, and
        nothing new is written.

        Owner: astrometricslib.pipelines.pipeline_runs.run_photometry

        Parameters
        ----------
        stack : `Stack`
            The stack to analyze, one of ``target.stacks``. Its astrometry
            result must already be there and current.
        frames : `FrameChoice`, optional
            The frames to measure, such as
            ``targets.frames.query(target, filter="V")``. Frames of more
            than one camera or optic are refused, with each group and its
            count. Left out, the frames of the analyzed stack's camera and
            optic.
        force : `bool`, optional
            Run even when the result is up to date. `False` by default.
        save : `bool`, optional
            `False` does the same work and saves nothing: the library, its
            files and ``stack`` stay as they were. It also works while the
            app or another program is using the library, and on a stack made
            with ``save=False``, which a run that saves refuses. The work is
            always done, as with ``force``. See the notes.

        Returns
        -------
        result : `RunResult`
            The job, the outcome and the stack. Read the light curves, each
            with its ``quality``, from ``astrometrics.stars``. What the run
            checked is in ``jobs.get_checks(result.job)``.

        Notes
        -----
        With ``save=False`` the run works on a temporary copy of the library,
        which needs free disk space for its database and the target's stacks.
        ``result.stack`` is the copy of the stack, and the files the run made
        are beside it. They are removed when the program that made them ends,
        so copy what you want to keep. ``result.notes`` lists the checks that
        failed.
        The new light curves are in ``result.stars``, because
        ``astrometrics.stars`` reads the library.
        """
        from astrometricslib.pipelines.pipeline_runs import run_photometry

        pipelines = self._pipelines
        if not save:
            if frames is not None:
                frames = copy.deepcopy(frames)
            return pipelines._run_unsaved(
                stack, lambda copied, stack: copied.photometry.run(stack, frames, force=True)
            )
        target, stack = pipelines._owner_of(stack)
        return run_photometry(
            target,
            frames,
            stack=stack,
            force=force,
            storage=pipelines._storage,
            save=pipelines._save_of(target),
            config=pipelines._config,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )


class SpectroscopyPipeline(_Pipeline):
    """Extract spectra from spectral stacks, and look at one frame."""

    def run(self, stack: Stack, *, force: bool = False, save: bool = True) -> RunResult:
        """Extract and classify the spectra of a target's spectral stack.

        Spectroscopy takes its field center and star names from a plate
        solution and the star identification of the same stack, and never
        runs astrometry. The stack is the target's solved imaging stack of
        the same camera and optic, else the spectral stack itself when
        ``processing.astrometry.run(spectral_stack)`` has solved it.
        When the stack it reads has no solution, or
        its astrometry result or identification is missing or older than the
        stack, spectroscopy is skipped, not failed:
        ``result.reason`` holds ``needs
        astrometry on the current stack: <why>; run ... first`` (``needs
        astrometry: <why>; run ... first`` when there is no solution at
        all), which the job also lists as a warning. (Until issue 182 this
        call ran astrometry on the imaging stack first.) A target with no
        spectral data is skipped, not an error. The run saves its own
        results.

        Without ``force``, a run with nothing new to do is skipped: the
        spectral stack, the plate solution it reads, the settings, the camera
        profile, the equipment correction and the pipeline version are the
        same as last time, the saved spectra are still there, and no catalog
        failed to answer. The result then says ``"skipped"``
        with the reason, and nothing new is written.

        Owner: astrometricslib.pipelines.pipeline_runs.run_spectroscopy

        Parameters
        ----------
        stack : `Stack`
            The spectral stack, one of ``target.stacks``.
        force : `bool`, optional
            Run even when the result is up to date. `False` by default.
        save : `bool`, optional
            `False` does the same work and saves nothing: the library, its
            files and ``stack`` stay as they were. It also works while the
            app or another program is using the library, and on a stack made
            with ``save=False``, which a run that saves refuses. The work is
            always done, as with ``force``. See the notes.

        Returns
        -------
        result : `RunResult`
            The job, the outcome and the stack. Read the spectra, each with
            its ``quality``, from ``astrometrics.stars``. What the run
            checked is in ``jobs.get_checks(result.job)``.

        Notes
        -----
        With ``save=False`` the run works on a temporary copy of the library,
        which needs free disk space for its database and the target's stacks.
        ``result.stack`` is the copy of the stack, and the files the run made
        are beside it. They are removed when the program that made them ends,
        so copy what you want to keep. ``result.notes`` lists the checks that
        failed.
        The new spectra are in ``result.stars``, because
        ``astrometrics.stars`` reads the library.
        """
        from astrometricslib.pipelines.pipeline_runs import run_spectroscopy

        pipelines = self._pipelines
        if not save:
            return pipelines._run_unsaved(
                stack, lambda copied, stack: copied.spectroscopy.run(stack, force=True)
            )
        target, stack = pipelines._owner_of(stack)
        return run_spectroscopy(
            target,
            stack,
            force=force,
            storage=pipelines._storage,
            save=pipelines._save_of(target),
            config=pipelines._config,
            drivers=pipelines._drivers,
            measured_at=datetime.now(UTC),
        )

    def check_frame(self, target: Target, path: str) -> SpectralFrameCheck:
        """Look at the brightest spectrum of a frame taken through a grating.

        Owner:
            astrometricslib.pipelines.spectroscopy.frame_check.check_spectral_frame

        Nothing is stored. The brightest star's dot and the tilt of its
        spectrum are found as the spectroscopy pipeline finds them, with the
        settings of the frame's camera. It takes a few seconds for a new
        frame; a frame read before is answered at once while the program
        runs.

        Parameters
        ----------
        target : `Target`
            The target.
        path : `str`
            One of the target's spectral frames.

        Returns
        -------
        check : `SpectralFrameCheck`
            Fields: ``brightness_percent`` (the brightest part of the
            spectrum, in percent of the camera's limit), ``width_px`` (its
            full width at half maximum across the spectrum) and ``drift_px``
            (how far the star has moved since the first frame of the session
            that shows it; only the first few frames are looked at). Each is
            `None` when it could not be measured; the brightness also when
            the spectrum runs off the frame. All are for a frame without
            a spectrum, and for one whose brightest dot cannot be the star:
            no spectrum is where one must be, or the dot lies on a streak.

        Notes
        -----
        Raises `NotFoundError` if the frame file does not exist.
        """
        from astrometricslib.pipelines.spectroscopy.frame_check import check_spectral_frame

        return check_spectral_frame(_check_target(target), path, self._pipelines._drivers)


class AsteroidPipeline(_Pipeline):
    """Search a target's frames for moving objects (experimental)."""

    def run(self, stack: Stack, *, force: bool = False, save: bool = True) -> RunResult:
        """Search a target's stack and frames for asteroids.

        The search is experimental: its false-positive rate is not measured
        on real data, so a person should check what it finds. It needs a
        stack.

        Without ``force``, a run with nothing new to do is skipped: the
        stack, the frames, the settings, the camera profile and the pipeline
        version are the same as for the saved search, and the database of
        known asteroids answered. The result then says ``"skipped"`` with the
        reason, and nothing new is written.

        Owner: astrometricslib.pipelines.pipeline_runs.run_asteroid_search

        Parameters
        ----------
        stack : `Stack`
            The stack to search, one of ``target.stacks``.
        force : `bool`, optional
            Run even when the result is up to date. `False` by default.
        save : `bool`, optional
            `False` does the same work and saves nothing: the library, its
            files and ``stack`` stay as they were. It also works while the
            app or another program is using the library, and on a stack made
            with ``save=False``, which a run that saves refuses. The work is
            always done, as with ``force``. See the notes.

        Returns
        -------
        result : `RunResult`
            The job, the outcome and the stack. Read what was found from
            ``stack.asteroids``.

        Notes
        -----
        With ``save=False`` the run works on a temporary copy of the library,
        which needs free disk space for its database and the target's stacks.
        ``result.stack`` is the copy of the stack, and the files the run made
        are beside it. They are removed when the program that made them ends,
        so copy what you want to keep. ``result.notes`` lists the checks that
        failed.
        """
        from astrometricslib.pipelines.pipeline_runs import run_asteroid_search

        pipelines = self._pipelines
        if not save:
            return pipelines._run_unsaved(
                stack, lambda copied, stack: copied.asteroids.run(stack, force=True)
            )
        target, stack = pipelines._owner_of(stack)
        return run_asteroid_search(
            target,
            stack,
            force=force,
            storage=pipelines._storage,
            save=pipelines._save_of(target),
            config=pipelines._config,
            measured_at=datetime.now(UTC),
        )
