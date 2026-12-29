"""Purpose: `ProcessingPipelines`, the processing sub-API, by pipeline.

Description: ``Astrometrics.processing`` holds one object for each pipeline:

* ``stacking`` (`StackingPipeline`, in `_processing_stacking.py`): stack a
  target's frames, predict a stack, summarize one, find a stack by its
  observatory configuration.
* ``enhancement`` (`EnhancementPipeline`, in `_processing_preview.py`): make
  a stack's preview picture, list the objects its stretch can protect.
* ``astrometry``, ``photometry``, ``spectroscopy`` and ``asteroids`` (in
  `_processing_analysis.py`): the analysis pipelines.

There is no call that runs them all: a script, and the app's Analyze Target
button, call each pipeline in turn (stacking, enhancement, astrometry,
photometry, spectroscopy). A stack chooses its darks, biases and flats from
the calibration library, `astrometrics.calibration`, which the root object
builds once and shares with this sub-API. Quality reads start at
`astrometrics.quality`.

Each method is a thin wrapper of one owner function in `pipelines/`, which
its docstring names. A method raises an error from
`astrometricslib.exceptions` when a request cannot be met, and returns a
typed result otherwise.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.api._processing_analysis import (
    AsteroidPipeline,
    AstrometryPipeline,
    PhotometryPipeline,
    SpectroscopyPipeline,
)
from astrometricslib.api._processing_preview import EnhancementPipeline
from astrometricslib.api._processing_stacking import StackingPipeline
from astrometricslib.api.calibration import CalibrationCatalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.processing_results import RunResult
from astrometricslib.models.target import Stack, Target
from astrometricslib.pipelines.shared.api_arguments import resolve_target
from astrometricslib.pipelines.shared.unsaved_library import read_run_stack, read_run_stars

if TYPE_CHECKING:
    from astrometricslib.api.targets import TargetCatalog


__all__ = ["ProcessingPipelines"]

# A result is a plain record, so it is told here how to read the library.
RunResult._read_stars = read_run_stars
RunResult._read_stack = read_run_stack


class ProcessingPipelines:
    """The pipelines: stacking, enhancement and the analysis pipelines.

    Stacking takes a `Target`; turn an id into one with ``targets.get(id)``.
    Every other pipeline takes a stack, one of ``target.stacks``. A stack that
    is not in the library, or a frame choice that matches nothing, raises
    `NotFoundError`.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    storage : `AbstractCatalogAccess`
        The database the library reads and writes. The analysis pipelines
        record stars in it.
    targets : `TargetCatalog`, optional
        The target catalog, which saves a target after a stack. One is built
        from ``storage`` when omitted.
    calibration : `CalibrationCatalog`, optional
        The calibration library to share (``astrometrics.calibration``). The
        stack chooses its darks, biases and flats from it. One is built when
        omitted.
    drivers : `Drivers`, optional
        The plate solver, stacking program and SIMBAD driver to use. Any
        left out is the built-in one (Astrometry.net, Siril, astroquery).

    Attributes
    ----------
    stacking : `StackingPipeline`
        Stack frames, check them first, and measure a camera's noise.
    enhancement : `EnhancementPipeline`
        Make a stack's preview picture.
    astrometry : `AstrometryPipeline`
        Plate solve stacks and images; name their stars.
    photometry : `PhotometryPipeline`
        Measure star brightness across frames.
    spectroscopy : `SpectroscopyPipeline`
        Extract the spectra of spectral stacks.
    asteroids : `AsteroidPipeline`
        The experimental search for moving objects.
    """

    def __init__(
        self,
        config: AppConfiguration,
        storage: AbstractCatalogAccess,
        *,
        targets: TargetCatalog | None = None,
        calibration: CalibrationCatalog | None = None,
        drivers: Drivers | None = None,
    ) -> None:
        self._config = config
        self._storage = storage
        self._drivers = drivers or Drivers()
        self._target_catalog = targets
        self._calibration = calibration or CalibrationCatalog(config, storage)
        self.stacking = StackingPipeline(self)
        self.enhancement = EnhancementPipeline(self)
        self.astrometry = AstrometryPipeline(self)
        self.photometry = PhotometryPipeline(self)
        self.spectroscopy = SpectroscopyPipeline(self)
        self.asteroids = AsteroidPipeline(self)

    @property
    def _targets(self) -> TargetCatalog:
        """The target catalog, built from the storage when first needed.

        Returns
        -------
        targets : `TargetCatalog`
            The shared target catalog.
        """
        if self._target_catalog is None:
            from astrometricslib.api.targets import TargetCatalog

            self._target_catalog = TargetCatalog(self._config, self._storage)
        return self._target_catalog

    def _resolve(self, target: str | Target) -> Target:
        """Turn a target name into the `Target` it names, for the scripts.

        Returns
        -------
        target : `Target`
            The target.
        """
        if isinstance(target, Target):
            return target
        return resolve_target(self._targets, target)

    def _owner_of(self, stack: Stack) -> tuple[Target, Stack]:
        """Find the target of a stack, and the library's record of the stack.

        Parameters
        ----------
        stack : `Stack`
            The stack a run was given.

        Returns
        -------
        target, stack : `tuple` [`Target`, `Stack`]
            The target and its own entry for the stack.
        """
        from astrometricslib.pipelines.shared.stack_entries import owner_of_stack

        return owner_of_stack(self._targets, stack)

    def _run_unsaved(
        self,
        stack: Stack | None,
        run: Callable[[ProcessingPipelines, Stack | None], RunResult],
        *,
        target_id: str = "",
    ) -> RunResult:
        """Do a run on a temporary copy of the library (``save=False``).

        Owner: astrometricslib.pipelines.shared.unsaved_library.unsaved_library

        Parameters
        ----------
        stack : `Stack` or `None`
            The stack the run works on. `None` for stacking.
        run : `Callable`
            Does the run, given the pipelines of the copy and the copy's own
            entry for the stack.
        target_id : `str`, optional
            The target, for the job. Needed without a stack.

        Returns
        -------
        result : `RunResult`
            The run's result. Its ``notes`` also give each check that failed:
            the library holds no checks of this job.
        """
        from astrometricslib._internal.drivers.catalog_access import CatalogAccess
        from astrometricslib.foundation.jobs.runner import registered_job
        from astrometricslib.pipelines.shared.job_history import get_job_checks
        from astrometricslib.pipelines.shared.stack_entries import check_stack
        from astrometricslib.pipelines.shared.unsaved_library import bring_stack, unsaved_library

        # Recorded before the copy, which can take a while, so the run can be
        # followed and stopped from the start.
        if stack is not None:
            target_id = check_stack(stack).target_id
        with registered_job(job_type="diagnostics", target_id=target_id or "diagnostics") as job:
            job.mark("running", 0, message="Copying the library")
            with unsaved_library(self._config, stack) as config:
                pipelines = ProcessingPipelines(config, CatalogAccess(config), drivers=self._drivers)
                result = run(pipelines, None if stack is None else bring_stack(pipelines._targets, stack))
                failed = [
                    f"{check.name}: {check.reason}"
                    for check in (get_job_checks(config, result.job.id) if result.job.id else ())
                    if check.outcome == "failed"
                ]
                return result.model_copy(update={"notes": [*result.notes, *failed]})

    def _save_of(self, target: Target) -> Callable[[], None]:
        """Give the call that saves one target after a run.

        Parameters
        ----------
        target : `Target`
            The target the run works on.

        Returns
        -------
        save : `Callable`
            Saves the target. The target catalog is built when first called.
        """
        from astrometricslib.pipelines.shared.target_records import save_run_target

        return lambda: save_run_target(self._targets, target)

    def _job_slot(self) -> AbstractContextManager:
        """Take one of the shared job slots (stacking and analysis share them).

        Returns
        -------
        slot : `AbstractContextManager`
            Enter to wait for a free slot, then hold it while the work runs.
        """
        from astrometricslib.foundation.storage.process_locks import acquire_resource_slot

        return acquire_resource_slot(self._config, "job", self._config.get_max_concurrent_jobs())
