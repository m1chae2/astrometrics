"""Orchestrate scientific analysis tasks (photometry, spectroscopy)."""

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Iterator
from datetime import datetime
from typing import TYPE_CHECKING, Any

from astrometricslib import AppConfiguration, Astrometrics, FilterType
from astrometricslib.exceptions import (
    FITS_READ_ERRORS,
    AstrometricsError,
    InvalidArgumentError,
    NotFoundError,
)
from astrometricslib.jobs import RunAbandonedError, RunAbandonment, bind_abandonment
from backend.services.data.stack_kinds import (
    default_configuration_id,
    find_stack,
    is_spectrum,
    newest_stack_path,
    stack_listing,
)
from backend.services.error_logging import log_failure
from backend.services.infrastructure.base_service import BaseBackgroundService
from backend.services.processing.equipment_choice import stack_for_equipment
from backend.services.processing.job_kinds import STACK_IDENTIFICATION_LOG_PREFIX, is_identification_job

if TYPE_CHECKING:
    from backend.services.data.stellar_service import StellarService
    from backend.services.data.target_service import TargetService
    from backend.services.infrastructure.notification_service import NotificationService
    from backend.services.processing.job_service import JobService

logger = logging.getLogger(__name__)

# What the library's naming step gives as the reason when the stack has no
# real plate solution (``results["astrometry"]["identification"]``).
NO_PLATE_SOLUTION = "no plate solution"

# How many stars are measured in the master stacked spectral image. It has
# the best signal-to-noise ratio of any spectral image, so the brightest
# ten stars are enough to set the baseline without spending time on faint
# detections that are mostly noise.
MASTER_STACK_STAR_LIMIT = 10

SELECTABLE_STAGES = ("astrometry", "photometry", "spectroscopy")
"""The stages a client may ask for with the `stages` argument of
`analysis:analyze_image` (`run_analysis`), in the order they run. Each is one
library pipeline call: ``processing.astrometry.run``, ``photometry.run`` and
``spectroscopy.run``. Photometry and spectroscopy read astrometry's plate
solution. The experimental asteroid search is left out: only a script asks
for it."""

SPECTRAL_STAGES = ("spectroscopy",)
"""The stages that work on spectra. They need a spectral stack."""


def _json_default(value: Any) -> Any:
    """Convert a value the `json` module cannot write into plain data.

    Returns
    -------
    plain : `Any`
        A Pydantic model as a dict, a NumPy scalar or array as Python
        numbers, or a `Path` as text.

    Raises
    ------
    TypeError
        If the value has no plain form.
    """
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    raise TypeError(f"Cannot store {type(value).__name__} in a job result.")


class _CombinedOutcome:
    """The results of several pipeline runs of one analysis job, merged.

    It has the fields of the library's run result that the job's closing
    message reads: ``stages_run``, ``prerequisites_run``, ``stages_skipped``
    and ``results``.
    """

    def __init__(self) -> None:
        """Start with no stage run."""
        self.stages_run: list[str] = []
        self.prerequisites_run: list[str] = []
        self.stages_skipped: dict[str, str] = {}
        self.results: dict[str, Any] = {}

    def add(self, outcome: Any) -> None:
        """Add one pipeline run's result.

        A stage that an earlier run of this job already ran (an added
        astrometry) is listed once.

        Parameters
        ----------
        outcome : `ProcessTargetResult`
            The library's answer for one pipeline run.
        """
        for stage in outcome.stages_run:
            if stage not in self.stages_run:
                self.stages_run.append(stage)
        for stage in outcome.prerequisites_run:
            if stage not in self.prerequisites_run:
                self.prerequisites_run.append(stage)
        self.stages_skipped.update(outcome.stages_skipped)
        self.results.update(outcome.results)


def _existing_file(path: str | None) -> bool:
    """Say whether a recorded path names a file on disk.

    Parameters
    ----------
    path : `str` or `None`
        The recorded path.

    Returns
    -------
    exists : `bool`
        `True` when the path is set and the file exists.
    """
    return bool(path) and os.path.exists(path)


def _same_file(first: str | None, second: str | None) -> bool:
    """Say whether two recorded paths name the same file.

    Parameters
    ----------
    first, second : `str` or `None`
        The paths.

    Returns
    -------
    same : `bool`
        `True` when both are set and resolve to the same path.
    """
    return bool(first) and bool(second) and os.path.realpath(first) == os.path.realpath(second)


class _PhotometryIndex:
    """The target's stars with a light curve, ready to mark labels.

    Parameters
    ----------
    names_by_key : `dict` [`str`, `str`]
        Each key a label may carry (a record's id, one of its aliases, or its
        ``Gaia DR3 <number>`` text, all in lower case) to the record's name.
    """

    def __init__(self, names_by_key: dict[str, str]) -> None:
        """Keep the keys."""
        self.names_by_key = names_by_key

    @classmethod
    def from_records(cls, records: Any) -> _PhotometryIndex:
        """Build the index from the library's star records.

        Parameters
        ----------
        records : `Iterable` [`StellarObject`]
            The target's stars that have photometry. Only the id, name,
            aliases and Gaia DR3 number are read.

        Returns
        -------
        index : `_PhotometryIndex`
            The index.
        """
        names_by_key: dict[str, str] = {}
        for record in records:
            record_name = record.name or record.id
            catalog = record.catalog
            keys = [record.id, *(catalog.aliases if catalog is not None else [])]
            gaia_number = None if catalog is None else catalog.gaia_source_id
            if gaia_number:
                keys.append(f"Gaia DR3 {gaia_number}")
            for key in keys:
                if key:
                    names_by_key.setdefault(str(key).casefold(), record_name)
        return cls(names_by_key)

    def find(self, star_id: str) -> str | None:
        """Find the record a label's star id points at.

        Parameters
        ----------
        star_id : `str`
            The label's library id.

        Returns
        -------
        name : `str` or `None`
            The record's name when the id is a record's id, alias or Gaia
            number; else `None`.
        """
        return self.names_by_key.get(star_id.casefold()) if star_id else None


def _read_header(astrometrics: Any, path: str) -> Any:
    """Read a FITS file's header through the library, or give `None`.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.
    path : `str`
        The FITS file.

    Returns
    -------
    header : `Mapping` or `None`
        The header, or `None` when the file is missing or cannot be read.
    """
    try:
        return astrometrics.targets.frames.get_header(path)
    except (NotFoundError, *FITS_READ_ERRORS):
        return None


def _picture_place(astrometrics: Any, stack_path: str) -> tuple[int, int, int, int]:
    """Find where the processed picture of a stack sits on the stack.

    The viewer draws the stack's processed FITS, which may be a crop of the
    stack. Its header says so (``CROPX0`` and ``CROPY0``), and it is read
    each time labels are served, so a later crop cannot shift them.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.
    stack_path : `str`
        The stack.

    Returns
    -------
    place : `tuple` [`int`, `int`, `int`, `int`]
        ``(x0, y0, width, height)``: the picture's corner on the stack and
        the picture's size. With no crop cards, ``(0, 0)`` and the stack's
        size. ``(0, 0, 0, 0)`` when no size can be read.
    """
    stem = os.path.splitext(stack_path)[0]
    beside = f"{stem}_processed.fits"
    picture_header = _read_header(astrometrics, beside) if os.path.isfile(beside) else None
    stack_header = _read_header(astrometrics, stack_path)
    stack_size = (
        (int(stack_header.get("NAXIS1", 0) or 0), int(stack_header.get("NAXIS2", 0) or 0))
        if stack_header
        else (0, 0)
    )
    if picture_header is not None and "CROPX0" in picture_header and "CROPY0" in picture_header:
        return (
            int(picture_header["CROPX0"]),
            int(picture_header["CROPY0"]),
            int(picture_header.get("NAXIS1", 0) or 0) or stack_size[0],
            int(picture_header.get("NAXIS2", 0) or 0) or stack_size[1],
        )
    if stack_size != (0, 0) or picture_header is None:
        return 0, 0, stack_size[0], stack_size[1]
    return 0, 0, int(picture_header.get("NAXIS1", 0) or 0), int(picture_header.get("NAXIS2", 0) or 0)


def _stack_place(astrometrics: Any, stack_path: str) -> tuple[int, int, int, int]:
    """Give the place of a stack on itself: no corner, the stack's size.

    Used when a viewer draws the stack file and not its processed picture,
    so the labels keep the stack's own pixels.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library.
    stack_path : `str`
        The stack.

    Returns
    -------
    place : `tuple` [`int`, `int`, `int`, `int`]
        ``(0, 0, width, height)``; ``(0, 0, 0, 0)`` when no size can be read.
    """
    header = _read_header(astrometrics, stack_path)
    if not header:
        return 0, 0, 0, 0
    return 0, 0, int(header.get("NAXIS1", 0) or 0), int(header.get("NAXIS2", 0) or 0)


def _label_payload(
    labels: Any,
    place: tuple[int, int, int, int],
    index: _PhotometryIndex | None,
    field_objects: Any = (),
    spectra_index: _PhotometryIndex | None = None,
) -> dict[str, Any]:
    """Turn a stack's labels into the plain data the app reads.

    Parameters
    ----------
    labels : `list` [`FieldStar`]
        The stack's matched stars (``name``, ``x``, ``y``, ``star_id``), in
        1-based pixels of the stack.
    place : `tuple` [`int`, `int`, `int`, `int`]
        The processed picture's corner on the stack and its size.
    index : `_PhotometryIndex` or `None`
        The stars with photometry, or `None` when none are known.
    field_objects : `list` [`FieldObject`], optional
        The galaxies, nebulae and groups seen on the stack, in 1-based
        pixels of the stack.
    spectra_index : `_PhotometryIndex` or `None`, optional
        The stars with a spectrum, built the same way, or `None` when none
        are known.

    Returns
    -------
    payload : `dict`
        ``stars`` in the overlay layout (placed on the picture: moved by its
        crop corner; a star outside the picture is left out), each with
        ``id``, ``name``, ``x``, ``y``,
        ``referenceWidth``, ``referenceHeight``, ``libraryId``,
        ``matchKind``, ``isCatalogIdentified``, ``hasPhotometry`` and
        ``hasSpectroscopy``; ``namedCount``, ``photometryCount`` and
        ``spectroscopyCount``; ``objects``, the field
        objects moved by the same corner (only ``x`` and ``y`` change; a
        crop leaves the axes and the angle alone), each with ``name``,
        ``simbadId``, ``kind``, ``x``, ``y``, ``majorAxisPx``,
        ``minorAxisPx``, ``angleDeg``, ``raDeg``, ``decDeg``,
        ``majorAxisArcmin``, ``minorAxisArcmin``, ``shapeAssumed``,
        ``members``, ``referenceWidth`` and ``referenceHeight``. It is
        empty for a stack made before objects were kept.
    """
    offset_x, offset_y, width, height = place
    stars = []
    for position, label in enumerate(labels):
        # A star in a margin the crop cut off is outside the picture shown,
        # so it gets no label (it would be drawn beside the picture). Pixel
        # centers run from 1 to the size; each pixel reaches half a pixel
        # either side.
        if (
            width
            and height
            and not (0.5 <= label.x - offset_x <= width + 0.5 and 0.5 <= label.y - offset_y <= height + 0.5)
        ):
            continue
        record_name = index.find(label.star_id) if index is not None else None
        spectrum_name = spectra_index.find(label.star_id) if spectra_index is not None else None
        stars.append({
            "id": label.star_id or f"label-{position}",
            "name": record_name or spectrum_name or label.name,
            "x": label.x - offset_x,
            "y": label.y - offset_y,
            "referenceWidth": width,
            "referenceHeight": height,
            "libraryId": label.star_id,
            "matchKind": "matched",
            "isCatalogIdentified": True,
            "hasPhotometry": record_name is not None,
            "hasSpectroscopy": spectrum_name is not None,
        })
    objects = [
        {
            "name": seen.name,
            "simbadId": seen.simbad_id,
            "kind": seen.kind,
            "x": seen.x - offset_x,
            "y": seen.y - offset_y,
            "majorAxisPx": seen.major_axis_px,
            "minorAxisPx": seen.minor_axis_px,
            "angleDeg": seen.angle_deg,
            "raDeg": seen.ra_deg,
            "decDeg": seen.dec_deg,
            "majorAxisArcmin": seen.major_axis_arcmin,
            "minorAxisArcmin": seen.minor_axis_arcmin,
            "shapeAssumed": seen.shape_assumed,
            "members": list(seen.members),
            "referenceWidth": width,
            "referenceHeight": height,
        }
        for seen in field_objects
    ]
    return {
        "stars": stars,
        "namedCount": len(stars),
        "photometryCount": sum(1 for star in stars if star["hasPhotometry"]),
        "spectroscopyCount": sum(1 for star in stars if star["hasSpectroscopy"]),
        "objects": objects,
    }


STAGE_DISPLAY_NAMES = {
    "astrometry": "Astrometry",
    "photometry": "Photometry",
    "spectroscopy": "Spectroscopy",
    "asteroids": "Asteroids",
}
"""The words shown for each stage, the same as in the app's job subtitle."""

MAXIMUM_SKIP_REASON_LENGTH = 24
"""The longest first clause of a skip reason kept in a message."""


def stage_display_name(stage: str) -> str:
    """Give a stage the name the app shows.

    Parameters
    ----------
    stage : `str`
        The stage name, such as ``spectroscopy``.

    Returns
    -------
    name : `str`
        The name shown, such as ``Spectroscopy``.
    """
    return STAGE_DISPLAY_NAMES.get(stage, stage)


def skipped_stage_text(stage: str, reason: str) -> str:
    """Write a skipped stage with a short note, as the app's subtitle does.

    Parameters
    ----------
    stage : `str`
        The skipped stage.
    reason : `str`
        The reason the library gave.

    Returns
    -------
    text : `str`
        For example ``Photometry (skipped: needs astrometry)``. The reason
        is kept only when its first clause is short.
    """
    short_reason = reason.split(":")[0].strip()
    if short_reason and len(short_reason) <= MAXIMUM_SKIP_REASON_LENGTH:
        return f"{stage_display_name(stage)} (skipped: {short_reason})"
    return f"{stage_display_name(stage)} (skipped)"


class AnalysisOrchestrator(BaseBackgroundService):
    """Service for managing background scientific analysis tasks.

    Handles spectroscopy extraction and photometry analysis.
    """

    def _as_current_job(self, job_id: str, target_id: str) -> Any:
        """Make this service's job row the current job of the library.

        A pipeline run records a job unless it runs inside one. Inside this
        block the backend's own row is the current job, so the run joins
        it: its stage progress moves this job's bar, and no second job is
        listed.

        Parameters
        ----------
        job_id : `str`
            The backend's job row.
        target_id : `str`
            The target the job works on.

        Returns
        -------
        context : `AbstractContextManager`
            ``running_as_job`` over the job store, or a do-nothing context
            when this service has no job store.
        """
        import contextlib

        from astrometricslib.jobs import running_as_job

        repository = self._job_service.repository if self._job_service else None
        if repository is None:
            return contextlib.nullcontext()
        return running_as_job(job_id, repository, job_type="analysis", target_id=target_id)

    def __init__(
        self,
        config_service: AppConfiguration | None = None,
        stellar_service: StellarService | None = None,
        target_service: TargetService | None = None,
        notification_service: NotificationService | None = None,
        job_service: JobService | None = None,
        astrometrics: Astrometrics | None = None,
    ) -> None:
        super().__init__(job_service=job_service)
        self._config_service = config_service
        self._stellar_service = stellar_service
        self._target_service = target_service
        self._notification_service = notification_service
        self.astrometrics = astrometrics
        # Serializes run_analysis's check-then-submit sequence per
        # process. Without this, two near-simultaneous calls for the
        # same target (e.g. a double-click, or a UI race) can both read
        # "no active job yet" before either has committed its own job
        # row, and both proceed -- producing two concurrent jobs for
        # the same target instead of one deduplicated by the
        # already-running check below.
        self._analyze_submit_lock = threading.Lock()
        # The stop switch of each running star identification, by job id.
        self._identification_stops: dict[str, RunAbandonment] = {}
        # The give-up switch of each running analysis job, by job id.
        self._analysis_abandonments: dict[str, RunAbandonment] = {}
        # The stars with photometry of each target, with the star catalog
        # version they were read at, by target id. See `_photometry_index`.
        self._photometry_indexes: dict[tuple[str, str], tuple[str | None, _PhotometryIndex]] = {}
        self._photometry_indexes_lock = threading.Lock()
        # What the last naming run said about each stack, by target id and
        # real path: ``no plate solution`` and the like.
        self._last_naming_reasons: dict[tuple[str, str], str] = {}

    def run_analysis(
        self,
        target_id: str,
        image_files: Any = None,
        filter_name: str | None = None,
        type: str = "photometry",
        stages: list[str] | None = None,
        camera_id: str | None = None,
        focal_length_mm: float | None = None,
        force: bool = False,
        stack_path: str | None = None,
    ) -> dict[str, Any]:
        """Start a background analysis job.

        Parameters
        ----------
        target_id : `str`
            The target to analyze.
        image_files : `Any`, optional
            The image files the app sends: a list of paths or frame
            records, or a nested dictionary of them. With ``stages`` they
            stand in for a stack the target does not have.
        filter_name : `str`, optional
            The filter of the frames to analyze.
        type : `str`, optional
            The kind of analysis when the sent files choose the stages.
        stages : `list` [`str`], optional
            The stages to run, from `SELECTABLE_STAGES`. Each runs one
            library pipeline. When left out, the backend
            chooses (see `_default_stages`): photometry and spectroscopy for
            a target with both stacks, or the stage of its one stack when no
            files are sent; otherwise the kind of the sent files decides.
            Either way the library first runs astrometry when it is needed
            and its result is missing or older than the stack.
        camera_id : `str`, optional
            The camera of the stack to analyze (its full name, an alias or
            part of its name), when the target has a stack for each camera
            and optic. Left out, the target's newest image stack is
            analyzed.
        focal_length_mm : `float`, optional
            The optic of the stack to analyze, in millimeters.
        force : `bool`, optional
            Run astrometry even when the stack's star names are current
            (``processing.astrometry.run(force=True)``). `False` by default.
        stack_path : `str`, optional
            The stack to analyze: the file of one of the target's stacks.
            It takes the place of ``camera_id`` and ``focal_length_mm``.
            Left out, each stage takes the newest stack of its kind.

        Returns
        -------
        result : `dict`
            ``status`` (``"started"`` or ``"already_running"``), ``jobId``,
            ``logFile``, ``stages`` (the stages chosen, or `None` when the
            sent files choose) and, when a camera or optic was given,
            ``configuration`` (the chosen stack's key, such as
            ``ZWO ASI 533MM Pro@405mm``).

        Raises
        ------
        InvalidArgumentError
            Before any job starts: if the ``stages`` list is empty or names a
            stage that cannot be chosen; if ``stack_path`` is not one of the
            target's stacks (the message lists them); if the camera and optic
            name no stack of the target, or more than one; or if a stage is
            asked for the wrong kind of stack (spectroscopy for an image
            stack, photometry for a spectral stack).
        NotFoundError
            Before any job starts: if a stack, camera or optic is given for a
            target that is not in the library, or (from `_default_stages` or
            `_check_stage_sources`) no files are sent and a stage has nothing
            to work on (no stack, or no raw spectrum frames).
        """
        chosen_stages = self._checked_stages(stages)
        target = self._target_service.get_targets(target_id) if self._target_service else None
        configuration_record = None
        configuration: dict[str, Any] = {}
        pinned: str | None = None
        if stack_path:
            if target is None:
                raise NotFoundError(f"No target {target_id!r} in the library.", details={"target": target_id})
            configuration_record, spectral = self._stack_named(target, stack_path)
            pinned = "spectral" if spectral else "imaging"
            configuration = {"stack_path": stack_path, **({"spectral": True} if spectral else {})}
        elif camera_id or focal_length_mm is not None:
            if target is None:
                raise NotFoundError(f"No target {target_id!r} in the library.", details={"target": target_id})
            configuration_record = stack_for_equipment(self.astrometrics, target, camera_id, focal_length_mm)
            if not _same_file(configuration_record.stacked_image, self._newest_stack(target, spectral=False)):
                # The pipelines analyze this stack, and photometry measures
                # the frames of its camera and optic.
                pinned = "imaging"
                configuration = {"stack_path": configuration_record.stacked_image}
        if pinned and chosen_stages:
            wrong = [
                stage
                for stage in chosen_stages
                if (pinned == "imaging" and stage in SPECTRAL_STAGES)
                or (pinned == "spectral" and stage == "photometry")
            ]
            if wrong:
                kind = "an image" if pinned == "imaging" else "a spectral"
                needs = "a spectral" if pinned == "imaging" else "an image"
                raise InvalidArgumentError(
                    f"The stack chosen for {target_id!r} is {kind} stack; "
                    f"{', '.join(wrong)} needs {needs} stack.",
                    details={"target_id": target_id, "stages": wrong},
                )
        if chosen_stages is None:
            chosen_stages = self._default_stages(target, bool(image_files), pinned)
        if chosen_stages is not None and not image_files:
            self._check_stage_sources(target_id, target, chosen_stages, pinned)
        # Isolated log file per job
        safe_target = target_id.replace(" ", "_").replace("/", "_")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_dir = self._config_service.get_logs_path()
        log_file = str(log_dir / f"analysis_{safe_target}_{timestamp}.log")
        extra: dict[str, Any] = {"stages": chosen_stages}
        if configuration_record is not None:
            extra["configuration"] = configuration_record.configuration_key

        with self._analyze_submit_lock:
            if self._job_service:
                for job in self.get_live_jobs_for_target(target_id, "analysis"):
                    if job.log_file_path and f"analysis_{safe_target}" in job.log_file_path:
                        return {
                            "status": "already_running",
                            "jobId": job.id,
                            "logFile": job.log_file_path,
                            **extra,
                        }

            job_id = self._submit_job(
                target_id,
                "analysis",
                self._start_analysis_task,
                image_files or [],
                filter_name,
                type,
                chosen_stages,
                configuration,
                force=force,
                log_file_path=log_file,
            )

        return {"status": "started", "jobId": job_id, "logFile": log_file, **extra}

    @staticmethod
    def _stack_named(target: Any, stack_path: str) -> tuple[Any, bool]:
        """Check that a stack belongs to the target, and say what kind it is.

        Parameters
        ----------
        target : `Target`
            The target.
        stack_path : `str`
            The stack's file.

        Returns
        -------
        record : `StackConfigurationResult`
            The stack's entry in ``target.stacks``.
        spectral : `bool`
            `True` when the stack is a spectrum.

        Raises
        ------
        InvalidArgumentError
            If the file is no stack of the target. The message lists them.
        """
        record = find_stack(target, stack_path)
        if record is not None:
            return record, is_spectrum(record)
        listing = stack_listing(target)
        raise InvalidArgumentError(
            f"{stack_path!r} is not a stack of {target.id!r}. Its stacks: "
            + ("; ".join(listing) or "none")
            + ".",
            details={"target_id": target.id, "stacks": listing},
        )

    @staticmethod
    def _checked_stages(stages: list[str] | None) -> list[str] | None:
        """Check the stages a client asked for.

        Parameters
        ----------
        stages : `list` [`str`] or `None`
            The stages, or `None` for the backend's choice.

        Returns
        -------
        chosen_stages : `list` [`str`] or `None`
            The stages without repeats, in running order, or `None`.

        Raises
        ------
        InvalidArgumentError
            If the list is empty or has a stage that cannot be chosen.
        """
        if stages is None:
            return None
        selectable = SELECTABLE_STAGES
        unknown = sorted({str(stage) for stage in stages} - set(selectable))
        if unknown or not stages:
            raise InvalidArgumentError(
                f"Unknown or missing analysis stage(s): {', '.join(unknown) or 'none given'}. "
                f"Choose from: {', '.join(selectable)}.",
                details={"stages": stages},
            )
        return [stage for stage in selectable if stage in stages]

    @staticmethod
    def _default_stages(target: Any, files_sent: bool, pinned: str | None) -> list[str] | None:
        """Choose the stages when the client names none.

        This is the Analyze Target button's choice, kept in one place for
        the app and its AI tools. A target with both an imaging and a
        spectral stack gets photometry and spectroscopy. When the client
        sends no files, the target's one stack decides: photometry for an
        imaging stack, spectroscopy for a spectral stack. Otherwise the kind
        of the sent files decides, as before (`None`).

        Parameters
        ----------
        target : `Target` or `None`
            The target, or `None` when it is not in the library.
        files_sent : `bool`
            Whether the client sent image files.
        pinned : `str` or `None`
            The kind of stack the client chose (``"imaging"`` or
            ``"spectral"``), or `None` when it chose none.

        Returns
        -------
        stages : `list` [`str`] or `None`
            The stages, or `None` when the sent files choose.

        Raises
        ------
        NotFoundError
            When no files are sent and the target has no stack.
        """
        if pinned:
            return ["spectroscopy"] if pinned == "spectral" else ["photometry"]
        imaging = _existing_file(newest_stack_path(target, spectral=False)) if target else False
        spectral = _existing_file(newest_stack_path(target, spectral=True)) if target else False
        if imaging and spectral:
            return ["photometry", "spectroscopy"]
        if files_sent:
            return None
        if imaging:
            return ["photometry"]
        if spectral:
            return ["spectroscopy"]
        target_id = target.id if target else None
        raise NotFoundError(
            f"Target {target_id!r} has no stack to analyze. Stack it first.",
            details={"target_id": target_id},
        )

    @staticmethod
    def _check_stage_sources(target_id: str, target: Any, stages: list[str], pinned: str | None) -> None:
        """Refuse a stage that has nothing to work on, before a job starts.

        Only used when the client sent no files, so each stage must use the
        target's own data: astrometry and photometry an imaging stack (or
        the chosen camera and optic's stack), and spectroscopy the spectral
        stack.

        Parameters
        ----------
        target_id : `str`
            The target asked for.
        target : `Target` or `None`
            The target, or `None` when it is not in the library.
        stages : `list` [`str`]
            The checked stages.
        pinned : `str` or `None`
            The kind of stack the client chose (``"imaging"`` or
            ``"spectral"``; the stack exists), or `None`.

        Raises
        ------
        NotFoundError
            If a stage has nothing to work on.
        """
        for stage in stages:
            if stage in ("astrometry", "photometry"):
                ready = bool(pinned) or bool(
                    target and _existing_file(newest_stack_path(target, spectral=False))
                )
                kind = "imaging"
            else:
                ready = pinned == "spectral" or bool(
                    target and _existing_file(newest_stack_path(target, spectral=True))
                )
                kind = "spectral"
            if not ready:
                raise NotFoundError(
                    f"Target {target_id!r} has nothing for the {stage} stage to work on. Stack the {kind} "
                    "frames first.",
                    details={"target_id": target_id, "stage": stage},
                )

    def get_analysis_results(self, target_id: str, filter_name: str | None = None) -> dict[str, Any] | None:
        """Get the results of the analysis job if complete.

        Returns
        -------
        result : `dict` or `None`
            The job result/status dict, or `None` if no analysis
            job exists for the target. A job that failed is reported
            as ``{"status": "failed", "jobId": ..., "error": ...}``,
            where ``error`` is the job's error message. The call itself
            still succeeds, because the job's state is the answer.
        """
        # Fix: Priority 1 - Use JobService to find the MOST RECENT
        # analysis job for this target
        if self._job_service:
            recent_jobs = [
                job
                for job in self._job_service.get_jobs_for_target(target_id, job_type="analysis", limit=10)
                if not is_identification_job(job)
            ]
            if recent_jobs:
                job = recent_jobs[0]

                # Check memory for the Future if it's still active
                with self._lock:
                    if job.id in self._jobs:
                        future = self._jobs[job.id]["future"]
                        if not future.done():
                            return {
                                "status": "started",
                                "jobId": job.id,
                                "progress": self._jobs[job.id].get("progress", {"current": 0, "total": 0}),
                            }

                        if future.cancelled():
                            return {"status": "cancelled"}

                        try:
                            return future.result(timeout=0)
                        except Exception as e:
                            # The job may have raised anything. Its failure
                            # was logged with a traceback when it happened,
                            # so here it is only recorded in the reply.
                            logger.debug("Analysis job %s failed.", job.id, exc_info=True)
                            return {"status": "failed", "jobId": job.id, "error": str(e)}

                # Not tracked in this process's memory (e.g. no Future was
                # ever submitted here) -- fall back to the DB-recorded
                # status, which also covers jobs started outside this
                # backend process entirely (a standalone script calling
                # analyze_target() directly).
                if job.status == "completed":
                    # The finished summary was saved on the job record
                    # (see `_store_job_result`), so it survives a restart.
                    stored_result = (job.output_metrics or {}).get("result")
                    if isinstance(stored_result, dict):
                        return stored_result
                    return {"status": "finished", "jobId": job.id}
                elif job.status == "failed":
                    return {"status": "failed", "jobId": job.id, "error": job.message}
                elif job.status in ("started", "running"):
                    return {"status": "started", "jobId": job.id}

        return None

    def cancel_analysis(self, target_id: str, filter_name: str | None = None) -> dict[str, Any]:
        """Cancel an active analysis job, or say why it cannot be cancelled.

        Returns
        -------
        result : `dict`
            `"cancelled"` is `True` if an active job was stopped. If not,
            `"reason"` says why (no active job, or the job runs in another
            process).
        """
        if self._job_service:
            active = self._job_service.get_jobs_for_target(target_id, job_type="analysis", status="started")
            if not active:
                # A job that reported a stage is "running", not "started".
                active = self._job_service.get_jobs_for_target(
                    target_id, job_type="analysis", status="running"
                )
            if active:
                stop = self._identification_stops.get(active[0].id)
                if stop is not None:
                    stop.abandon()
                    return {"cancelled": True, "own_process": True, "reason": None}
                abandonment = self._analysis_abandonments.get(active[0].id)
                outcome = self.cancel_processing(active[0].id)
                if abandonment is not None:
                    # Running: stop its programs, slot wait and next stage.
                    abandonment.abandon()
                    outcome = {"cancelled": True, "own_process": True, "reason": None}
                if outcome["cancelled"]:
                    self._job_service.update_job(
                        active[0].id, status="cancelled", progress=0, status_message="Cancelled by user"
                    )
                return outcome
        return {
            "cancelled": False,
            "own_process": False,
            "reason": "There is no active analysis job for this target.",
        }

    def identify_stack(self, target_id: str, stack_path: str, force: bool = False) -> dict[str, Any]:
        """Start the astrometry run on a target's stack, as a job.

        The run solves the stack and names its stars as its last step
        (``processing.astrometry.run``). The job has the type of an analysis,
        so the Analyze Target button shows it as running and its Cancel
        button stops it. A raw frame is refused; its star names come from the
        overlay instead.

        Parameters
        ----------
        target_id : `str`
            The target.
        stack_path : `str`
            The stack, inside the library folders.
        force : `bool`, optional
            Run even when the stack's names are current. `False` by default:
            an unchanged stack is skipped.

        Returns
        -------
        result : `dict`
            ``status`` (``started`` or ``already_running``) and ``jobId``.

        Raises
        ------
        InvalidArgumentError
            If the path is outside the library or not a stack.
        """
        checked = self._checked_stack_path(stack_path)
        try:
            frame_count = int(self.astrometrics.targets.frames.get_header(checked).get("STACKCNT", 0) or 0)
        except (NotFoundError, *FITS_READ_ERRORS) as error:
            raise InvalidArgumentError(f"The stack could not be read: {error}") from error
        if frame_count <= 1:
            raise InvalidArgumentError("Star names are made for stacks only, not for single frames.")
        safe_target = target_id.replace(" ", "_").replace("/", "_")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_name = f"{STACK_IDENTIFICATION_LOG_PREFIX}{safe_target}_{timestamp}.log"
        log_file = str(self._config_service.get_logs_path() / log_name)
        with self._analyze_submit_lock:
            if self._job_service:
                # The library reports progress to the job, which makes it
                # "running" once it starts work.
                active = [
                    *self._job_service.get_jobs_for_target(target_id, job_type="analysis", status="started"),
                    *self._job_service.get_jobs_for_target(target_id, job_type="analysis", status="running"),
                ]
                for job in active:
                    if is_identification_job(job):
                        return {"status": "already_running", "jobId": job.id}
            stop = RunAbandonment()
            job_id = self._submit_job(
                target_id,
                "analysis",
                self._run_stack_identification,
                checked,
                stop,
                bool(force),
                log_file_path=log_file,
            )
            self._identification_stops[job_id] = stop
        return {"status": "started", "jobId": job_id}

    def _astrometry_job_running(self, target_id: str) -> bool:
        """Say whether an analysis job is running astrometry for a target.

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        running : `bool`
            `True` when a started or running analysis job (not a stack's
            naming job) has astrometry in the stages it was asked for or
            added.
        """
        if not self._job_service:
            return False
        for status in ("started", "running"):
            for job in self._job_service.get_jobs_for_target(target_id, job_type="analysis", status=status):
                if is_identification_job(job):
                    continue
                steps = (job.input_metrics or {}).get("steps") or {}
                if "astrometry" in [*steps.get("requested", []), *steps.get("prerequisites", [])]:
                    return True
        return False

    def _photometry_index(
        self, target: Any, target_id: str, keep_current: bool, *, spectra: bool = False
    ) -> _PhotometryIndex:
        """Give the target's stars with photometry or spectra, when needed.

        The stars are read once for each version of the star catalog
        (`star_catalog_version`) and kept. While a naming job runs
        (``keep_current``) an index already kept is reused whatever the
        version, because the app asks every two seconds and the run changes
        the catalog.

        Parameters
        ----------
        target : `Target`
            The target.
        target_id : `str`
            The target's id, the key of the kept index.
        keep_current : `bool`
            `True` while a naming job for this target runs.
        spectra : `bool`, optional
            Give the stars with a spectrum instead of those with photometry.

        Returns
        -------
        index : `_PhotometryIndex`
            The stars with photometry, or with a spectrum. Empty when they
            cannot be read.
        """
        from backend.services.data.stellar_service import star_catalog_version

        kind = "spectra" if spectra else "photometry"
        with self._photometry_indexes_lock:
            kept = self._photometry_indexes.get((target_id, kind))
        if kept is not None and keep_current:
            return kept[1]
        version = star_catalog_version(self.astrometrics)
        if kept is not None and version is not None and kept[0] == version:
            return kept[1]
        try:
            if spectra:
                summaries = self.astrometrics.stars.query(target=target, has_spectra=True)
            else:
                summaries = self.astrometrics.stars.query(target=target, has_photometry=True)
            # The labels match on a star's aliases and Gaia number, which the
            # summary does not hold, so each listed star is read whole.
            records = [
                star for star in map(self.astrometrics.stars.get, [row.id for row in summaries]) if star
            ]
        except AstrometricsError:
            logger.warning("[%s] Could not read the stars with %s.", target_id, kind, exc_info=True)
            return kept[1] if kept is not None else _PhotometryIndex({})
        index = _PhotometryIndex.from_records(records)
        with self._photometry_indexes_lock:
            self._photometry_indexes[target_id, kind] = (version, index)
        return index

    def get_stack_identification(
        self, target_id: str, stack_path: str, on_stack: bool = False
    ) -> dict[str, Any]:
        """Read the star names of a stack, and whether a job is making them.

        The names are the ``field_stars`` of the target's stack entry for the
        stack. By default each label is moved onto the stack's processed
        picture by the crop corner its FITS header records (read each time),
        for a viewer that shows that picture. A viewer that shows the stack
        itself asks with ``on_stack``.

        Parameters
        ----------
        target_id : `str`
            The target.
        stack_path : `str`
            The stack, inside the library folders.
        on_stack : `bool`, optional
            Place the labels on the stack's own pixels (no crop corner, the
            stack's size), for a viewer that draws the stack file and not its
            processed picture.

        Returns
        -------
        result : `dict`
            ``running`` (a job is naming the stars, or an analysis is running
            astrometry), ``jobId``, ``progress`` (0 to 1) and ``message`` of
            the naming job, ``error`` of the last failed naming job, and
            ``identification``: `None` when the target or its entry for the
            stack is unknown, else ``stars`` (``id``, ``name``, ``x``, ``y``,
            ``referenceWidth``, ``referenceHeight``, ``libraryId``,
            ``matchKind``, ``isCatalogIdentified``, ``hasPhotometry``,
            ``hasSpectroscopy``), ``namedCount``, ``photometryCount``,
            ``spectroscopyCount`` and ``noPlateSolution``.
        """
        checked = self._checked_stack_path(stack_path)
        answer: dict[str, Any] = {
            "running": False,
            "jobId": None,
            "progress": None,
            "message": None,
            "error": None,
        }
        if self._job_service:
            jobs = [
                job
                for job in self._job_service.get_jobs_for_target(target_id, job_type="analysis", limit=10)
                if is_identification_job(job)
            ]
            if jobs:
                latest = jobs[0]
                answer["jobId"] = latest.id
                if latest.status in ("started", "running"):
                    answer["running"] = True
                    total = latest.progress_total or 100
                    answer["progress"] = min(1.0, max(0.0, (latest.progress_current or 0) / total))
                    answer["message"] = latest.message
                elif latest.status == "failed":
                    answer["error"] = latest.message
            if not answer["running"] and self._astrometry_job_running(target_id):
                answer["running"] = True
        answer["identification"] = self._identification_for(
            target_id, checked, bool(answer["running"]), on_stack=on_stack
        )
        return answer

    def _identification_for(
        self, target_id: str, stack_path: str, running: bool, *, on_stack: bool = False
    ) -> dict[str, Any] | None:
        """Build the ``identification`` part of `get_stack_identification`.

        Parameters
        ----------
        target_id : `str`
            The target.
        stack_path : `str`
            The checked stack path.
        running : `bool`
            Whether a job is working on the stack's names now.
        on_stack : `bool`, optional
            Place the labels on the stack's own pixels, not its picture.

        Returns
        -------
        identification : `dict` or `None`
            The labels and counts, or `None` when the target has no entry
            for the stack.
        """
        target = self._target_service.get_targets(target_id) if self._target_service else None
        if not target or isinstance(target, list):
            return None
        entries = target.stacks
        entry = next((item for item in entries if _same_file(item.stacked_image, stack_path)), None)
        if entry is None:
            return None
        labels = entry.field_stars
        if labels:
            index = self._photometry_index(target, target_id, running)
            spectra_index = self._photometry_index(target, target_id, running, spectra=True)
            place = (
                _stack_place(self.astrometrics, stack_path)
                if on_stack
                else _picture_place(self.astrometrics, stack_path)
            )
            payload = _label_payload(labels, place, index, entry.field_objects, spectra_index)
            payload["noPlateSolution"] = False
            return payload
        reason = self._last_naming_reasons.get((target_id, os.path.realpath(stack_path)), "")
        payload = _label_payload([], (0, 0, 0, 0), None)
        payload["noPlateSolution"] = reason == NO_PLATE_SOLUTION or entry.wcs is None
        return payload

    def _checked_stack_path(self, stack_path: str) -> str:
        """Refuse a path outside the library folders.

        Returns
        -------
        path : `str`
            The resolved path.

        Raises
        ------
        InvalidArgumentError
            If no path is given or it is outside the library.
        """
        if not stack_path:
            raise InvalidArgumentError("No stack was given.")
        if self._stellar_service is None:
            return stack_path
        return self._stellar_service._checked_image_path(stack_path)

    def _run_stack_identification(
        self,
        job_id: str,
        target_id: str,
        stack_path: str,
        stop: RunAbandonment,
        force: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Run astrometry on the stack, logging and reporting to the job.

        The job row is the library's current job (`_as_current_job`), so the
        library reports its progress to it; ``stop`` is the run's
        abandonment, which the Cancel button sets. The target is saved after
        the run, as an analysis does.

        Returns
        -------
        result : `dict`
            A short summary: the status, the run's naming outcome
            (``identification``) and the notes.

        Raises
        ------
        NotFoundError
            If the target is not in the library.
        """
        from astrometricslib.jobs import capture_job_logs

        job = self._job_service.get_job(job_id) if self._job_service else None

        try:
            with (
                capture_job_logs(
                    job_id=job_id,
                    log_file_path=job.log_file_path if job else None,
                    job_store=self._job_service.repository if self._job_service else None,
                ),
                bind_abandonment(stop),
                self._as_current_job(job_id, target_id),
            ):
                target = self._target_service.get_targets(target_id) if self._target_service else None
                if not target or isinstance(target, list):
                    raise NotFoundError(
                        f"No target {target_id!r} in the library.", details={"target": target_id}
                    )
                outcome = self.astrometrics.processing.astrometry.run(target, stack=stack_path, force=force)
                try:
                    self._target_service.save_target(target)
                except (AstrometricsError, sqlite3.Error, OSError) as error:
                    log_failure(logger, error, "[%s] Failed to record target after astrometry", target_id)
                astrometry = (outcome.results or {}).get("astrometry") or {}
                naming = astrometry.get("identification") if isinstance(astrometry, dict) else None
                naming = naming if isinstance(naming, dict) else {}
                if naming:
                    # A skipped run (unchanged stack) says nothing new.
                    reason = str(naming.get("reason") or "") if naming.get("status") != "named" else ""
                    self._last_naming_reasons[target_id, os.path.realpath(stack_path)] = reason
                result = {
                    "status": "finished",
                    "kind": "stack_identification",
                    "astrometry": astrometry.get("status", "finished")
                    if isinstance(astrometry, dict)
                    else "finished",
                    "identification": naming,
                    "matched": naming.get("matched_count"),
                    "notes": list(naming.get("notes") or []),
                }
                self._store_job_result(job_id, result)
                return result
        finally:
            self._identification_stops.pop(job_id, None)

    def _start_analysis_task(
        self,
        job_id: str,
        target_id: str,
        image_files: Any,
        filter_name: str | None,
        type: str = "photometry",
        stages: list[str] | None = None,
        configuration: dict[str, Any] | None = None,
        force: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Unified analysis worker.

        Runs either spectroscopy extraction or photometry analysis (or
        both, if a single batch spans both frame types), classifying
        each path via its real `FrameRecord.filter` where the path
        matches a frame already known to the target -- falling back to
        FITS-header/filename auto-detection (today's only mechanism)
        only for paths with no matching `FrameRecord` (e.g. an ad hoc
        file never ingested).

        Returns
        -------
        result : `dict`
            The result dict from the spectroscopy or photometry
            pipeline; a combined `{"photometry": ..., "spectroscopy":
            ...}` dict if a single batch contained both frame types.

        Notes
        -----
        The body raises `InvalidArgumentError` if no usable paths or
        filter were found. The job runner then marks the job failed.
        """
        # The job row already exists here -- it was created before this
        # worker started -- so this only needs the log-capture half.
        # capture_job_logs attaches handlers to both this job's own logger
        # and the shared "astrometricslib" logger that every module deeper
        # in the pipeline logs through, then removes and closes them again
        # when the work finishes. See astrometricslib.foundation.jobs.runner.
        from astrometricslib.jobs import capture_job_logs

        job = self._job_service.get_job(job_id) if self._job_service else None

        with capture_job_logs(
            job_id=job_id,
            log_file_path=job.log_file_path if job else None,
            job_store=self._job_service.repository if self._job_service else None,
        ):
            abandonment = RunAbandonment()
            self._analysis_abandonments[job_id] = abandonment
            try:
                with bind_abandonment(abandonment):
                    result = self._run_analysis_task_body(
                        job_id, target_id, image_files, filter_name, type, stages, configuration, force
                    )
            except RunAbandonedError:
                # The user cancelled the job. `cancel_analysis` marked it.
                logger.info("[%s] The analysis was cancelled.", target_id)
                return {"status": "cancelled"}
            finally:
                self._analysis_abandonments.pop(job_id, None)
            self._store_job_result(job_id, result)
            return result

    def _store_job_result(self, job_id: str, result: dict[str, Any]) -> None:
        """Save the finished summary on the job record.

        The job table already keeps each job's output numbers, and the
        library's own job runner keeps a job's result under the
        `"result"` key there, so this follows the same convention. It
        lets `get_analysis_results` answer after a backend restart.
        Failing to save is logged, not raised: the analysis itself
        succeeded.
        """
        if not self._job_service:
            return
        try:
            plain_result = json.loads(json.dumps(result, default=_json_default))
            self._job_service.update_job(job_id, output_metrics={"result": plain_result})
        except TypeError, ValueError, sqlite3.Error:
            logger.warning("Could not save the result of analysis job %s.", job_id, exc_info=True)

    def _run_analysis_task_body(
        self,
        job_id: str,
        target_id: str,
        image_files: Any,
        filter_name: str | None,
        type: str = "photometry",
        stages: list[str] | None = None,
        configuration: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Body of `_start_analysis_task`, run with job logging attached.

        Split out purely so `_start_analysis_task` can guarantee the
        logging handler cleanup above runs on every exit path (including
        the several early/branch returns below) via a single try/finally,
        without re-indenting this entire body under it.

        Returns
        -------
        result : `dict`
            Same as `_start_analysis_task`.

        Raises
        ------
        InvalidArgumentError
            If no image files were given (outside photometry mode), or
            if the filter is not one the analysis supports.
        """
        logger.info("[%s] Background analysis worker started for %s (Job: %s)", target_id, target_id, job_id)

        paths = []
        if isinstance(image_files, list):
            for item in image_files:
                if isinstance(item, dict) and "path" in item:
                    paths.append(item["path"])
                elif hasattr(item, "path"):
                    paths.append(item.path)
                else:
                    paths.append(str(item))
        elif isinstance(image_files, dict):
            # Flatten nested structure:
            # Tele -> Cam -> ISO -> Exp -> Filter -> List
            def flatten(d: dict[str, Any], current_filter: str | None = None) -> Iterator[Any]:
                for k, v in d.items():
                    if isinstance(v, dict):
                        yield from flatten(
                            v, k if current_filter is None or k in ["L", "SPEC", "NONE"] else current_filter
                        )
                    elif isinstance(v, list):
                        if (
                            not filter_name
                            or k.upper() == filter_name.upper()
                            or (filter_name.upper() == "L" and k.upper() in ["LUMINANCE", "NONE", "UNKNOWN"])
                        ):
                            yield from v
                    else:
                        yield v

            for item in flatten(image_files):
                if isinstance(item, dict) and "path" in item:
                    paths.append(item["path"])
                elif hasattr(item, "path"):
                    paths.append(item.path)
                else:
                    paths.append(str(item))

        logger.info("[%s] Analysis task for %s found %s files", target_id, target_id, len(paths))

        if stages is not None:
            return self._run_chosen_stages(
                job_id, target_id, paths, filter_name, stages, configuration, force
            )

        if not paths and type != "photometry":
            raise InvalidArgumentError(
                "No image files were given for analysis. Pick at least one frame.",
                details={"target_id": target_id},
            )

        target = self._target_service.get_targets(target_id) if self._target_service else None

        # Classify each path via its real FrameRecord.filter where the
        # path matches a frame already known to the target -- this is
        # the same normalized enum FrameRecord.normalize_filter already
        # produces from raw header/UI filter strings, so it's a more
        # reliable signal than re-deriving spectroscopy-ness from a
        # FITS header/filename per call. Falls back to that FITS-
        # header/filename auto-detection (this method's only mechanism
        # before this) for any path with no matching FrameRecord (e.g.
        # an ad hoc file never ingested).
        path_to_frame = {frame.path: frame for frame in target.frames} if target else {}
        matched_spec_paths = []
        matched_light_paths = []
        unmatched_paths = []
        for path in paths:
            frame = path_to_frame.get(path)
            if frame is None:
                unmatched_paths.append(path)
            elif frame.filter == FilterType.SPEC:
                matched_spec_paths.append(path)
            else:
                matched_light_paths.append(path)

        fallback_is_spec = type == "spectroscopy"
        if (
            not fallback_is_spec
            and filter_name
            and filter_name.upper() in ["SPEC", "SPECTROSCOPY", "STAR ANALYZER 200"]
        ):
            fallback_is_spec = True

        if (
            unmatched_paths
            and not fallback_is_spec
            and (not filter_name or filter_name.upper() in ["NONE", "UNKNOWN", "LUMINANCE", "L", "ALL"])
        ):
            try:
                header = self.astrometrics.targets.frames.get_header(unmatched_paths[0])
                fit_filter = header.get("FILTER")
                if fit_filter and str(fit_filter).upper() in [
                    "SPEC",
                    "SPECTROSCOPY",
                    "STAR ANALYZER 200",
                ]:
                    fallback_is_spec = True
                    logger.info(
                        "[%s] Auto-detected spectroscopy from FITS header FILTER: %s",
                        target_id,
                        fit_filter,
                    )
            except (NotFoundError, *FITS_READ_ERRORS) as e:
                logger.warning("[%s] Could not read FITS header for auto-detection: %s", target_id, e)

            if not fallback_is_spec:
                first_file = os.path.basename(unmatched_paths[0]).upper()
                if "SPECTRUM" in first_file or "_SPEC" in first_file or "SPECTROSCOPY" in first_file:
                    fallback_is_spec = True
                    logger.info(
                        "[%s] Auto-detected spectroscopy from filename: %s", target_id, unmatched_paths[0]
                    )

        spec_paths = matched_spec_paths + (unmatched_paths if fallback_is_spec else [])
        light_paths = matched_light_paths + (unmatched_paths if not fallback_is_spec else [])

        if spec_paths and light_paths:
            logger.info(
                "[%s] Analysis batch spans both frame types: %s light/luminance, %s spectroscopy.",
                target_id,
                len(light_paths),
                len(spec_paths),
            )
            spectroscopy_result = self._run_chosen_stages(
                job_id, target_id, spec_paths, filter_name or "SPEC", ["spectroscopy"]
            )
            photometry_result = self._run_photometry_analysis(
                job_id, target_id, light_paths, filter_name, logger=logger
            )
            return {
                "status": "finished",
                "photometry": photometry_result,
                "spectroscopy": spectroscopy_result,
            }

        if spec_paths:
            return self._run_chosen_stages(
                job_id, target_id, spec_paths, filter_name or "SPEC", ["spectroscopy"]
            )

        if light_paths or type == "photometry":
            return self._run_photometry_analysis(job_id, target_id, light_paths, filter_name, logger=logger)

        raise InvalidArgumentError(
            f"The filter {filter_name!r} is not supported for analysis.",
            details={"target_id": target_id, "filter_name": filter_name},
        )

    def _run_chosen_stages(
        self,
        job_id: str,
        target_id: str,
        paths: list[str],
        filter_name: str | None,
        stages: list[str],
        configuration: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run the stages a client chose, one library pipeline call each.

        The stages run in `SELECTABLE_STAGES` order, inside this one job, so
        a checked astrometry runs before the stages that read its result.
        Photometry and spectroscopy never run astrometry: asked for alone
        without a current plate solution, the library skips them with the
        reason ``needs astrometry: ...``, which lands in ``stagesSkipped``,
        the job's recorded steps (the Recent Jobs subtitle) and the job's
        warnings. Each stage uses the stack the client chose, else the newest
        stack of its kind. A sent file takes the stack's place only for a stage
        whose stack the target lacks.

        Parameters
        ----------
        job_id : `str`
            The analysis job.
        target_id : `str`
            The target.
        paths : `list` [`str`]
            The image files the app sent.
        filter_name : `str`, optional
            The filter for photometry.
        stages : `list` [`str`]
            The checked stages.
        configuration : `dict`, optional
            ``stack_path``: the stack to analyze, and ``spectral`` (`True`
            for a spectral stack). Empty or left out: the newest stack of
            each stage's kind.
        force : `bool`, optional
            Run astrometry even when the stack's names are current.

        Returns
        -------
        result : `dict`
            ``status``, ``message`` (also saved as the job's message),
            ``stagesRun``, ``prerequisitesRun``, ``stagesSkipped`` (stage to
            reason) and ``results`` (stage to its status).
        """
        target = self._target_service.get_targets(target_id)
        if not target:
            target = self._target_service.create_target(target_id)

        spectral_paths = set()
        for frame in target.frames:
            if frame.filter == FilterType.SPEC:
                spectral_paths.add(frame.path)
        sent_light_paths = [path for path in paths if path not in spectral_paths]
        sent_spectral_paths = [path for path in paths if path in spectral_paths]

        chosen_stack = (configuration or {}).get("stack_path")
        chosen_is_spectral = bool((configuration or {}).get("spectral"))
        # Every library run names its stack. A run with no chosen stack takes
        # the newest of its kind.
        imaging_stack = None if chosen_is_spectral else chosen_stack
        if imaging_stack is None:
            newest_imaging = self._newest_stack(target, spectral=False)
            if _existing_file(newest_imaging):
                imaging_stack = newest_imaging
            elif sent_light_paths:
                imaging_stack = sent_light_paths[0]

        spectral_stack = None
        max_stars = None
        newest_spectral = self._newest_stack(target, spectral=True)
        if chosen_is_spectral:
            spectral_stack, max_stars = chosen_stack, MASTER_STACK_STAR_LIMIT
        elif _existing_file(newest_spectral):
            spectral_stack, max_stars = newest_spectral, MASTER_STACK_STAR_LIMIT
        elif sent_spectral_paths:
            spectral_stack = sent_spectral_paths[0]

        processing = self.astrometrics.processing
        calls = {
            "astrometry": lambda: processing.astrometry.run(
                target, chosen_stack or imaging_stack, force=force
            ),
            "photometry": lambda: processing.photometry.run(
                target, imaging_stack, self._photometry_frames(target, filter_name, imaging_stack)
            ),
            "spectroscopy": lambda: processing.spectroscopy.run(target, spectral_stack, max_stars=max_stars),
        }

        self._update_job_progress(job_id, target_id, 1, 2, filter_name=filter_name)
        self._record_steps(job_id, requested=list(stages))
        outcome = _CombinedOutcome()
        with self._as_current_job(job_id, target_id):
            for stage in SELECTABLE_STAGES:
                if stage not in stages:
                    continue
                outcome.add(calls[stage]())
                self._record_steps(
                    job_id, requested=list(stages), prerequisites=list(outcome.prerequisites_run)
                )
        self._update_job_progress(job_id, target_id, 2, 2, filter_name=filter_name)
        skipped = dict(outcome.stages_skipped)
        for stage, stage_result in outcome.results.items():
            if isinstance(stage_result, dict) and stage_result.get("status") == "skipped":
                skipped.setdefault(stage, str(stage_result.get("reason") or ""))
        self._record_steps(
            job_id,
            requested=list(stages),
            prerequisites=list(outcome.prerequisites_run),
            run=[stage for stage in outcome.stages_run if stage not in skipped],
            skipped=skipped,
            finished=True,
        )

        message = self._chosen_stages_message(stages, outcome)
        if self._job_service:
            self._job_service.update_job(job_id, status_message=message)
        logger.info("[%s] %s", target_id, message)
        try:
            self._target_service.save_target(target)
        except (AstrometricsError, sqlite3.Error, OSError) as error:
            log_failure(logger, error, "[%s] Failed to record target after the analysis", target_id)
        if self._notification_service and outcome.stages_run:
            self._notification_service.notify(target_id, message, status="success")

        return {
            "status": "finished",
            "targetId": target_id,
            "message": message,
            "stagesRun": list(outcome.stages_run),
            "prerequisitesRun": list(outcome.prerequisites_run),
            "stagesSkipped": dict(outcome.stages_skipped),
            "results": {
                stage: (
                    stage_result.get("status", "finished") if isinstance(stage_result, dict) else "finished"
                )
                for stage, stage_result in outcome.results.items()
            },
        }

    def _default_configuration_id(self) -> str | None:
        """Give the id of the default observatory configuration.

        Returns
        -------
        configuration_id : `str` or `None`
            The default configuration's id, or `None` when there is none or
            it cannot be read.
        """
        if self.astrometrics is None:
            return None
        return default_configuration_id(self.astrometrics)

    def _newest_stack(self, target: Any, *, spectral: bool) -> str | None:
        """Give the stack a run starts on when the person chose none.

        This is the app's choice of what to open on, not the library's: the
        newest stack of the default observatory configuration when it has
        one, else the newest stack overall.

        Parameters
        ----------
        target : `Target`
            The target.
        spectral : `bool`
            `True` for the spectral stacks, `False` for the image stacks.

        Returns
        -------
        path : `str` or `None`
            The stack's file, or `None` when the target has none.
        """
        return newest_stack_path(
            target, spectral=spectral, default_configuration_id=self._default_configuration_id()
        )

    def _photometry_frames(self, target: Any, filter_name: str | None, stack_path: str | None) -> Any:
        """Choose the frames photometry measures when the app names a filter.

        Parameters
        ----------
        target : `Target`
            The target.
        filter_name : `str` or `None`
            The filter the app sent.
        stack_path : `str` or `None`
            The stack being analyzed, or `None` for the newest image stack.

        Returns
        -------
        frames : `list` [`FrameRecord`] or `None`
            `None` when no filter was sent (the library chooses the frames
            of the analyzed stack's camera and optic). Otherwise the frames
            of that filter taken with the analyzed stack's camera and optic.
        """
        if not filter_name:
            return None
        frames = list(self.astrometrics.targets.frames.query(target, filter_name=filter_name))
        analyzed = stack_path or self._newest_stack(target, spectral=False)
        record = next(
            (item for item in target.stacks if _same_file(item.stacked_image, analyzed)),
            None,
        )
        if record is not None and record.camera:
            frames = [
                frame
                for frame in frames
                if frame.camera == record.camera
                and (
                    record.focal_length_mm is None
                    or (
                        frame.focal_length_mm is not None
                        and round(frame.focal_length_mm) == round(record.focal_length_mm)
                    )
                )
            ]
        return frames

    def _record_steps(self, job_id: str, **steps: Any) -> None:
        """Save the steps of a chosen-stages run on the job record.

        The Recent Jobs list names a job's steps from this record. Each call
        adds to the record already saved: ``requested`` (the stages asked
        for), ``prerequisites`` (stages added because a result was missing or
        old), ``run`` (stages that ran), ``skipped`` (stage to reason) and
        ``finished`` (`True` once the run is over). Failing to save is logged,
        not raised: the analysis itself does not depend on it.

        Parameters
        ----------
        job_id : `str`
            The analysis job.
        **steps : `Any`
            The parts of the record to set.
        """
        if not self._job_service:
            return
        try:
            job = self._job_service.get_job(job_id)
            saved = dict((job.input_metrics or {}).get("steps") or {}) if job else {}
            self._job_service.record_input_metrics(job_id, {"steps": {**saved, **steps}})
        except sqlite3.Error, TypeError, ValueError:
            logger.warning("Could not save the steps of analysis job %s.", job_id, exc_info=True)

    @staticmethod
    def _chosen_stages_message(stages: list[str], outcome: Any) -> str:
        """Write the job's closing message for a run of chosen stages.

        Parameters
        ----------
        stages : `list` [`str`]
            The stages the client asked for.
        outcome : `ProcessTargetResult`
            The library's answer.

        Returns
        -------
        message : `str`
            The same short step text as the Recent Jobs subtitle, with no
            closing punctuation: the stages added first, an arrow, then the
            stages that ran, for example ``Astrometry → Photometry``.
            A skipped stage is written ``Photometry (skipped: needs
            astrometry)``, and a run with no stage ``No stage run``.
        """
        ran = list(outcome.stages_run)
        added = [stage for stage in outcome.prerequisites_run if stage in ran]
        chosen = [stage_display_name(stage) for stage in ran if stage not in added]
        for stage, reason in outcome.stages_skipped.items():
            chosen.append(skipped_stage_text(stage, reason))
        chosen_text = " + ".join(chosen)
        added_text = " + ".join(stage_display_name(stage) for stage in added)
        if added_text and chosen_text:
            return f"{added_text} \u2192 {chosen_text}"
        return added_text or chosen_text or "No stage run"

    def _update_job_progress(
        self, job_id: str, target_id: str, current: int, total: int, filter_name: str | None = None
    ) -> None:
        if self._job_service:
            progress_pct = int((current / total) * 100) if total > 0 else 0
            self._job_service.update_job(job_id, progress=progress_pct)

        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id]["progress"] = {"current": current, "total": total}

    def _run_photometry_analysis(
        self,
        job_id: str,
        target_id: str,
        paths: list[str],
        filter_name: str | None = None,
        logger: logging.Logger | None = None,
    ) -> dict[str, Any]:
        """Pipeline for multi-frame aperture photometry.

        Measures stellar brightness, performs plate solving on reference/light
        frames, and calculates light curves for identified stars.

        Returns
        -------
        result : `dict`
            The photometry result from ``processing.photometry.run``.
        """
        log = logger or logging
        log.info("[%s] Running processing.photometry.run", target_id)

        # Resolve the Target domain object
        target = self._target_service.get_targets(target_id)
        if not target:
            target = self._target_service.create_target(target_id)

        # Photometry reads astrometry's solution of the stack it names (the
        # newest image stack). A target with no stack uses the first image
        # the app sent instead.
        solve_path = self._newest_stack(target, spectral=False)
        if not _existing_file(solve_path) and paths:
            solve_path = paths[0]

        self._update_job_progress(job_id, target_id, 1, 2, filter_name=filter_name)
        try:
            # This orchestrator already created and is tracking its own job
            # (job_id) for this exact call; it is the current job, so the
            # pipeline joins it instead of recording its own.
            with self._as_current_job(job_id, target_id):
                res = self.astrometrics.processing.photometry.run(
                    target, solve_path, self._photometry_frames(target, filter_name, solve_path)
                ).results["photometry"]
            self._update_job_progress(job_id, target_id, 2, 2, filter_name=filter_name)

            if res.get("status") == "skipped":
                # Astrometry could not run, so photometry did not run.
                log.warning("[%s] Photometry was skipped: %s", target_id, res.get("reason"))
                if self._job_service:
                    self._job_service.update_job(
                        job_id, status_message=skipped_stage_text("photometry", str(res.get("reason") or ""))
                    )
                return res

            log.info(
                "[%s] Photometry analysis complete. %s frames processed.",
                target_id,
                res.get("framesProcessed", 0),
            )

            try:
                self._target_service.save_target(target)
            except AstrometricsError, sqlite3.Error, OSError:
                log.exception("[%s] Failed to record target after photometry analysis", target_id)

            if self._notification_service:
                msg = (
                    f"Photometry analysis complete for {target_id}. "
                    f"{res.get('framesProcessed', 0)} frames processed."
                )
                self._notification_service.notify(target_id, msg, status="success")

            return res
        except Exception:
            log.exception("[%s] Failed to process photometry", target_id)
            raise
