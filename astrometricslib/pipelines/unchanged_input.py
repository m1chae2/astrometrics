"""Purpose: Say whether an analysis run would only repeat its saved result.

Description: `processing.photometry.run`, `processing.spectroscopy.run` and
`processing.asteroids.run` skip a run on unchanged input, unless
``force=True``. Astrometry, stacking and enhancement have their own rules.

A run that does its work keeps a short fingerprint of everything its result
depends on in ``resolved_parameters`` of its own quality summary, under
`INPUTS_KEY`: the stack file, the plate solution, the frames, the settings,
the camera profile, the pipeline version and, for spectroscopy, the equipment
correction in force. It also keeps how much it
saved (`OUTPUTS_KEY`). A later run is skipped only when all of this is the same
and the saved results are still there.

A wrong skip is far worse than a run too many. So whenever something is
missing or cannot be read, the answer is "run". A result that a new run could
improve (a missing Gaia tile, a catalog that did not answer) is never treated
as complete.
"""

import hashlib
import json
import logging
import os
import sqlite3
from collections.abc import Sequence
from typing import Any

from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.offline import network_is_offline
from astrometricslib.models.quality.quality_summary import (
    ASTEROID_DETECTION_PIPELINE_VERSION,
    PHOTOMETRY_PIPELINE_VERSION,
    SPECTROSCOPY_PIPELINE_VERSION,
)
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.photometry.pre_processing.run_calibration import (
    choose_calibration_batches,
    describe_calibration_choice,
)
from astrometricslib.pipelines.pipeline_base import RERUN_REASON_KEY
from astrometricslib.pipelines.shared.analysis_configuration import (
    analysis_frames_and_configuration,
    analyzed_camera_name,
    stack_equipment,
)
from astrometricslib.pipelines.shared.applied_camera_profile import most_common_camera_name
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.shared.registration_record import registration_record_path
from astrometricslib.pipelines.shared.stack_entries import stack_entry_for_path
from astrometricslib.pipelines.shared.stack_sidecar import file_stamp
from astrometricslib.pipelines.shared.target_center_hint import resolve_spectral_stack_solution
from astrometricslib.pipelines.shared.target_sessions import derive_target_sessions
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.target_object_category import catalog_major_axis_arcmin, catalog_object_type

__all__ = [
    "INPUTS_KEY",
    "OUTPUTS_KEY",
    "AsteroidCheck",
    "PhotometryCheck",
    "SpectroscopyCheck",
    "StageCheck",
]

logger = logging.getLogger(__name__)

INPUTS_KEY = "inputs"
"""The ``resolved_parameters`` key of what the run's result depends on."""

OUTPUTS_KEY = "outputs"
"""The ``resolved_parameters`` key of how much the run saved."""

_SETTING_SECTION_PREFIXES = ("Observatory", "Processing", "Catalogs", "Spectroscopy")
"""The config sections whose settings can change a measured number."""

_SECTIONS_THAT_CHANGE_NO_RESULT = ("Processing.Parallelism",)
"""Sections under those names that only say how fast to work."""

_FRAME_FIELDS = {
    "path": True,
    "configuration_id": True,
    "capture": {
        "started_at",
        "exposure_s",
        "filter",
        "gain",
        "offset",
        "binning",
        "camera",
        "focal_length_mm",
        "sensor_temperature_c",
    },
    "pointing": {"airmass", "pier_side"},
}
"""The parts of a frame record that a measurement can depend on."""

_UNREADABLE = (AstrometricsError, AttributeError, OSError, sqlite3.Error, KeyError, *DATA_ERRORS)
"""What reading an input may raise. Any of them means: run."""


class _UnknownInputError(Exception):
    """Something the answer depends on is missing or cannot be read."""


def _digest(value: Any) -> str:
    """Reduce plain data to a short text that changes when the data does.

    Parameters
    ----------
    value : `Any`
        Plain data.

    Returns
    -------
    digest : `str`
        The fingerprint.
    """
    text = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def _file_digest(path: str) -> str:
    """Fingerprint a file the result depends on, by size and change time.

    Parameters
    ----------
    path : `str`
        The file.

    Returns
    -------
    digest : `str`
        The fingerprint.

    Raises
    ------
    _UnknownInputError
        If the file cannot be read.
    """
    stamp = file_stamp(path)
    if stamp is None:
        raise _UnknownInputError(f"{path} cannot be read")
    return _digest([os.path.realpath(path), stamp])


def _settings_digest(config: AppConfiguration) -> str:
    """Fingerprint the settings that can change a measured number.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    digest : `str`
        The fingerprint of every observatory, processing, catalog and
        spectroscopy section.
    """
    sections = {}
    for name in config.app_config.sections():
        if not name.startswith(_SETTING_SECTION_PREFIXES) or name in _SECTIONS_THAT_CHANGE_NO_RESULT:
            continue
        table = config.app_config[name]
        unwrap = getattr(table, "unwrap", None)
        sections[name] = unwrap() if callable(unwrap) else table
    return _digest(sections)


def _camera_digest(camera_name: str | None, config: AppConfiguration) -> str:
    """Fingerprint the camera profile a run reads.

    Parameters
    ----------
    camera_name : `str` or `None`
        The camera of the run.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    digest : `str`
        The fingerprint of the whole profile (the generic one for a camera
        that has none).
    """
    return _digest(resolve_camera_profile(camera_name, config).model_dump(mode="json"))


def _astrometry_digest(entry: Any) -> str:
    """Fingerprint the astrometry result of one stack.

    Parameters
    ----------
    entry : `Stack`
        The stack.

    Returns
    -------
    digest : `str`
        The fingerprint of the run that made the result.

    Raises
    ------
    _UnknownInputError
        If the stack has no astrometry result.
    """
    summary = entry._runs.astrometry
    if summary is None:
        raise _UnknownInputError("the stack has no astrometry result")
    return _digest([
        summary.created_at.isoformat(),
        summary.pipeline_version,
        summary.provenance_activity_id,
        summary.upstream_entity_id,
    ])


def _target_digest(target: Target) -> str:
    """Fingerprint what a run reads from the target record itself.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    digest : `str`
        The fingerprint of its name, position, type and size.
    """
    sky = target.sky
    return _digest([
        target.id,
        target.name,
        None if sky is None else float(sky.ra.deg),
        None if sky is None else float(sky.dec.deg),
        target.sky_unverified,
        catalog_object_type(target),
        catalog_major_axis_arcmin(target),
    ])


def _stack_facts(entry: Any, config: AppConfiguration) -> str:
    """Fingerprint what the library records about one stack's equipment.

    Parameters
    ----------
    entry : `Stack` or `None`
        The stack, or `None` for an image that is no stack of the target.
    config : `AppConfiguration`
        The settings, to read the stack's observatory configuration.

    Returns
    -------
    digest : `str`
        The fingerprint.
    """
    if entry is None:
        return _digest(None)
    equipment = stack_equipment(entry, config)
    return _digest([
        entry.configuration_id,
        None if equipment is None else [equipment.camera, equipment.focal_length_mm],
        entry.filter,
    ])


def _frames_digest(target: Target, frames: Sequence[FrameRecord], config: AppConfiguration) -> str:
    """Fingerprint the frames a run measures, and which are set aside.

    A frame the stacker moved into an `_excluded` folder is named, not read.

    Parameters
    ----------
    target : `Target`
        The target.
    frames : `Sequence` [`FrameRecord`]
        The frames.
    config : `AppConfiguration`
        The settings, for the frames folder.

    Returns
    -------
    digest : `str`
        The fingerprint.
    """
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
        find_frames_already_set_aside,
    )

    set_aside = {
        frame.path
        for frame in find_frames_already_set_aside(target.id, frames, str(config.get_frames_path()))
    }
    described = []
    for frame in sorted(frames, key=lambda record: record.path):
        if frame.path in set_aside:
            described.append([frame.path, "set aside"])
            continue
        values = frame.model_dump(mode="json", include=_FRAME_FIELDS)
        described.append([values, _file_digest(frame.path)])
    return _digest(described)


class StageCheck:
    """The up-to-date rule of one analysis stage, for one run.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`
        The stack the run is for.
    config : `AppConfiguration`
        The settings.
    storage : `AbstractCatalogAccess`
        The star catalog, to see that the saved results are still there.
    """

    stage: str
    """The stage, as `tasks.run_target_stages` names it."""

    label: str
    """What the skip sentence calls the result."""

    version: str
    """The pipeline version."""

    def __init__(self, target: Target, stack_path: str, *, config: AppConfiguration, storage: Any) -> None:
        """Keep what the check reads."""
        self.target = target
        self.stack_path = stack_path
        self.config = config
        self.storage = storage
        self._inputs: dict[str, str] | None = None

    def skip_reason(self) -> str | None:
        """Say why the run would only repeat the saved result.

        It also reads what the result depends on now, which `record` saves
        after a run.

        Returns
        -------
        reason : `str` or `None`
            The sentence for the skipped run, or `None` when the run must go
            on: something changed, is missing, cannot be read or could be
            done better.
        """
        try:
            self._inputs = self._read_inputs()
            if not self._is_up_to_date():
                return None
        except (_UnknownInputError, *_UNREADABLE):
            logger.debug("[%s] %s runs again.", self.target.id, self.stage, exc_info=True)
            return None
        return f"the {self.label} is already up to date"

    def record(self, job_id: str | None) -> None:
        """Keep what a finished run used and saved, on its summary.

        Nothing is kept when the job is not recorded or something could not be
        read, so the next run goes on.

        Parameters
        ----------
        job_id : `str` or `None`
            The job the run was made in.
        """
        summary = self._summary()
        if summary is None or self._inputs is None or not job_id:
            return
        if summary.provenance_activity_id not in (None, job_id):
            # The summary is an earlier run's: this run made none.
            return
        try:
            inputs = {**self._inputs, **self._inputs_after_run()}
            outputs = self._read_outputs(job_id)
        except (_UnknownInputError, *_UNREADABLE):
            logger.debug("[%s] The inputs of %s were not kept.", self.target.id, self.stage, exc_info=True)
            return
        rerun = self._rerun_reason_at_run_time(summary)
        if rerun:
            summary.resolved_parameters[RERUN_REASON_KEY] = rerun
        summary.resolved_parameters[INPUTS_KEY] = inputs
        summary.resolved_parameters[OUTPUTS_KEY] = {"job_id": job_id, **outputs}

    def _is_up_to_date(self) -> bool:
        """Compare the saved result with what a run would use now.

        Returns
        -------
        up_to_date : `bool`
            `True` when the saved result is complete and nothing changed.
        """
        summary = self._summary()
        if summary is None or summary.pipeline_version != self.version:
            return False
        saved = summary.resolved_parameters
        inputs, outputs = saved.get(INPUTS_KEY), saved.get(OUTPUTS_KEY)
        if not inputs or not outputs or saved.get(RERUN_REASON_KEY) or self._could_improve(summary):
            return False
        if inputs != {**(self._inputs or {}), **self._inputs_after_run()}:
            return False
        return self._read_outputs(outputs["job_id"]) == {
            key: value for key, value in outputs.items() if key != "job_id"
        }

    def _entry(self) -> Any:
        """Find the stack entry of the run.

        Returns
        -------
        entry : `Stack` or `None`
            The entry, or `None` for an image that is no stack of the target.
        """
        return stack_entry_for_path(self.target, self.stack_path)

    def _summary(self) -> Any:
        """Give the saved quality summary of the stage.

        Returns
        -------
        summary : `PipelineQualitySummaryBase` or `None`
            The summary, or `None` when there is none.
        """
        entry = self._entry()
        return None if entry is None else getattr(entry._runs, self.stage)

    def _common_inputs(self) -> dict[str, str]:
        """Read the dependencies every stage has.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            The stack file, the settings, the pipeline version and the target.
        """
        return {
            "pipeline_version": self.version,
            "stack_file": _file_digest(self.stack_path),
            "stack_equipment": _stack_facts(self._entry(), self.config),
            "settings": _settings_digest(self.config),
            "target": _target_digest(self.target),
        }

    def _read_inputs(self) -> dict[str, str]:
        """Read what a run would use now and does not change itself.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            A fingerprint of each dependency.
        """
        raise NotImplementedError

    def _inputs_after_run(self) -> dict[str, str]:
        """Read the dependencies a run may build itself, as they are now.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            Empty unless a stage has such a dependency.
        """
        return {}

    def _read_outputs(self, job_id: str) -> dict[str, int]:
        """Count what is saved now of one run's results.

        Parameters
        ----------
        job_id : `str`
            The run's job.

        Returns
        -------
        outputs : `dict` [`str`, `int`]
            The counts.
        """
        raise NotImplementedError

    def _could_improve(self, summary: Any) -> bool:
        """Say whether the saved result lacks something a new run could get.

        Parameters
        ----------
        summary : `PipelineQualitySummaryBase`
            The saved summary.

        Returns
        -------
        could_improve : `bool`
            `True` when the run should go on.
        """
        return False

    def _rerun_reason_at_run_time(self, summary: Any) -> str | None:
        """Say what about the moment of the run makes it worth repeating.

        Parameters
        ----------
        summary : `PipelineQualitySummaryBase`
            The new summary.

        Returns
        -------
        reason : `str` or `None`
            The reason, or `None`.
        """
        return None

    def _count_of_job(self, method: str, *arguments: str) -> int:
        """Ask the star catalog how many results of a job it holds.

        Parameters
        ----------
        method : `str`
            The catalog access method that counts them.
        *arguments : `str`
            Its arguments.

        Returns
        -------
        count : `int`
            The number.

        Raises
        ------
        _UnknownInputError
            If this catalog cannot answer.
        """
        count = getattr(self.storage, method)(*arguments)
        if not isinstance(count, int):
            raise _UnknownInputError(f"the star catalog cannot answer {method}")
        return count


class PhotometryCheck(StageCheck):
    """The up-to-date rule of photometry.

    A run of another camera keeps this stack's light curves, so it does not
    make this stack's result out of date.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`
        The image stack.
    frames : `list` [`FrameRecord`]
        The frames the run is given: the chosen ones, or those of the stack's
        camera and optic.
    **kwargs
        The arguments of `StageCheck`.
    """

    stage = "photometry"
    label = "photometry"
    version = PHOTOMETRY_PIPELINE_VERSION

    def __init__(self, target: Target, stack_path: str, frames: list[FrameRecord], **kwargs: Any) -> None:
        """Keep the frames too."""
        super().__init__(target, stack_path, **kwargs)
        self.frames = frames

    def _read_inputs(self) -> dict[str, str]:
        """Read the stack, its solution, the frames and the settings.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            A fingerprint of each dependency.

        Raises
        ------
        _UnknownInputError
            If there is no solved stack to read.
        """
        entry = self._entry()
        if entry is None:
            raise _UnknownInputError("the image is no stack of the target")
        _configuration, kept, _left_out = analysis_frames_and_configuration(
            self.target,
            "photometry",
            self.frames,
            self.stack_path,
            self.config,
            stack_path=self.stack_path,
        )
        measured = [frame for frame in kept or [] if not frame_is_spectral(frame)]
        record = registration_record_path(self.stack_path)
        batches = choose_calibration_batches(
            derive_target_sessions(self.target.id, measured),
            {frame.path: frame for frame in measured},
            CalibrationLibrary(app_config=self.config),
        )
        return {
            **self._common_inputs(),
            "astrometry": _astrometry_digest(entry),
            "registration": _digest(file_stamp(record)),
            "frames": _frames_digest(self.target, measured, self.config),
            "camera_profile": _camera_digest(most_common_camera_name(measured), self.config),
            "calibration": _digest(describe_calibration_choice(batches)),
        }

    def _is_up_to_date(self) -> bool:
        """Apply the shared rules, then the ones only photometry has.

        The summary must not be older than the stack or its astrometry, and
        the solution must still be readable.

        Returns
        -------
        up_to_date : `bool`
            `True` when the saved result can stand.
        """
        from astrometricslib.pipelines import tasks

        entry = self._entry()
        if entry is None or self._summary() is None or tasks._photometry_is_out_of_date(entry):
            return False
        options = {"astrometry": {"path": self.stack_path}}
        if tasks.missing_astrometry_reason(self.target, "photometry", options) is not None:
            return False
        return super()._is_up_to_date()

    def _read_outputs(self, job_id: str) -> dict[str, int]:
        """Count the stars that hold points this run made.

        Parameters
        ----------
        job_id : `str`
            The run's job.

        Returns
        -------
        outputs : `dict` [`str`, `int`]
            The number of stars.
        """
        return {"light_curves": self._count_of_job("count_light_curve_stars", self.target.id, job_id)}

    def _could_improve(self, summary: Any) -> bool:
        """Say whether the run measured no frame at all.

        Parameters
        ----------
        summary : `PhotometryQualitySummary`
            The saved summary.

        Returns
        -------
        could_improve : `bool`
            `True` when it measured no frame.
        """
        return not summary.photometry_metrics.frames_processed


class SpectroscopyCheck(StageCheck):
    """The up-to-date rule of spectroscopy.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`
        The spectral stack.
    **kwargs
        The arguments of `StageCheck`.
    """

    stage = "spectroscopy"
    label = "spectroscopy"
    version = SPECTROSCOPY_PIPELINE_VERSION

    def _camera_name(self) -> str:
        """Name the camera the run reads its settings for.

        Returns
        -------
        camera_name : `str`
            The camera of the stack, else of the default configuration.
        """
        from astrometricslib.utilities import ConfigLoader

        name = analyzed_camera_name(self.stack_path, self.target)
        return ConfigLoader.load_spectroscopy_config(app_config=None, camera_name=name).camera.name

    def _read_inputs(self) -> dict[str, str]:
        """Read the spectral stack, the solution it borrows and the settings.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            A fingerprint of each dependency.

        Raises
        ------
        _UnknownInputError
            If there is no solved stack to read.
        """
        solution = resolve_spectral_stack_solution(self.target, self.stack_path)
        solving = None if solution is None else stack_entry_for_path(self.target, solution.stack_path)
        if self._entry() is None or solving is None:
            raise _UnknownInputError("no stack with a plate solution to read")
        # Spectroscopy prefers a star's brightness from its photometry.
        photometry = solving._runs.photometry
        return {
            **self._common_inputs(),
            "solving_stack_file": _file_digest(str(solving.stacked_image)),
            "astrometry": _astrometry_digest(solving),
            "photometry": _digest(None if photometry is None else photometry.created_at.isoformat()),
            "camera_profile": _camera_digest(self._camera_name(), self.config),
            # A run has no star limit any more. The entry stays, so that a
            # result saved while there was one still counts as up to date.
            "max_stars": _digest(None),
        }

    def _inputs_after_run(self) -> dict[str, str]:
        """Read the equipment correction in force.

        A run may build a new one, so this is kept after the run.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            The stored response, line spread, correction and detection limits.
        """
        from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import EquipmentSetup
        from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
            store_for_catalog_access,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_rebuild import (
            setup_fingerprint,
            setup_key_for,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
            load_instrument_response,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
            load_line_spread_profile,
        )

        camera_name = self._camera_name()
        entry = self._entry()
        equipment = stack_equipment(entry, self.config)
        setup = EquipmentSetup(
            camera_name=camera_name,
            grating=str(entry.filter or ""),
            focal_length_mm=None if equipment is None else equipment.focal_length_mm,
        )
        response = load_instrument_response(camera_name)
        profile = load_line_spread_profile(camera_name)
        store = store_for_catalog_access(self.storage)
        shape = limits = None
        if store is not None:
            shape = store.current_shape(setup_key_for(setup))
            limits = store.current_detection_limits(setup_key_for(setup))
        return {
            "equipment_setup": setup_fingerprint(setup, response, profile),
            "equipment_correction": _digest(None if shape is None else shape.version),
            "detection_limits": _digest(None if limits is None else limits.version),
        }

    def _is_up_to_date(self) -> bool:
        """Apply the shared rules after the staleness and solution rules.

        Returns
        -------
        up_to_date : `bool`
            `True` when the saved result can stand.
        """
        from astrometricslib.pipelines import tasks

        if tasks.stage_staleness_reason(self.target, "spectroscopy", self.stack_path) is not None:
            return False
        options = {"spectroscopy": {"path": self.stack_path}}
        if tasks.missing_astrometry_reason(self.target, "spectroscopy", options) is not None:
            return False
        return super()._is_up_to_date()

    def _read_outputs(self, job_id: str) -> dict[str, int]:
        """Count the spectra this run made.

        Parameters
        ----------
        job_id : `str`
            The run's job.

        Returns
        -------
        outputs : `dict` [`str`, `int`]
            The number of spectra.
        """
        return {"spectra": self._count_of_job("count_spectra_of_job", job_id)}

    def _could_improve(self, summary: Any) -> bool:
        """Say whether a catalog did not answer during the run.

        Parameters
        ----------
        summary : `SpectroscopyQualitySummary`
            The saved summary.

        Returns
        -------
        could_improve : `bool`
            `True` when a lookup failed.
        """
        metrics = summary.spectroscopy_metrics
        return bool(metrics.reddening_lookup_failed_star_count)


class AsteroidCheck(StageCheck):
    """The up-to-date rule of the asteroid search.

    The search keeps its summary and its candidates on the stack it searched.
    """

    stage = "asteroids"
    label = "asteroid search"
    version = ASTEROID_DETECTION_PIPELINE_VERSION

    def _read_inputs(self) -> dict[str, str]:
        """Read the stack, its solution, the frames and the settings.

        Returns
        -------
        inputs : `dict` [`str`, `str`]
            A fingerprint of each dependency.
        """
        _configuration, kept, _left_out = analysis_frames_and_configuration(
            self.target, "asteroid_detection", None, self.stack_path, self.config
        )
        searched = list(kept or [])
        entry = self._entry()
        solved = entry is not None and entry._runs.astrometry is not None
        record = registration_record_path(self.stack_path)
        return {
            **self._common_inputs(),
            "astrometry": _astrometry_digest(entry) if solved else _digest(None),
            "registration": _digest(file_stamp(record)),
            "frames": _frames_digest(self.target, searched, self.config),
            "camera_profile": _camera_digest(most_common_camera_name(searched), self.config),
        }

    def _read_outputs(self, job_id: str) -> dict[str, int]:
        """Count the candidates saved on the stack.

        Parameters
        ----------
        job_id : `str`
            The run's job (the candidates are on the stack, not under it).

        Returns
        -------
        outputs : `dict` [`str`, `int`]
            The number of candidates.
        """
        entry = self._entry()
        return {"candidates": 0 if entry is None else len(entry.asteroids)}

    def _could_improve(self, summary: Any) -> bool:
        """Say whether the known-asteroid database failed to answer.

        Parameters
        ----------
        summary : `AsteroidDetectionQualitySummary`
            The saved summary.

        Returns
        -------
        could_improve : `bool`
            `True` when a question to it failed.
        """
        return bool(summary.asteroid_detection_metrics.ephemeris_queries_failed)

    def _rerun_reason_at_run_time(self, summary: Any) -> str | None:
        """Say that movers found offline were not checked against the database.

        Parameters
        ----------
        summary : `AsteroidDetectionQualitySummary`
            The new summary.

        Returns
        -------
        reason : `str` or `None`
            The reason, or `None`.
        """
        movers = summary.asteroid_detection_metrics.candidates_rate_linearity_confirmed
        if movers and network_is_offline():
            return "the known asteroids could not be checked offline"
        return None
