"""Orchestrates frame ingestion from Local or Remote sources."""

import logging
import os
from datetime import datetime
from typing import TYPE_CHECKING, Any

from astrometricslib import AppConfiguration
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import (
    FITS_READ_ERRORS,
    AstrometricsError,
    ConfigurationError,
    ExternalServiceError,
    NotFoundError,
)
from backend.services.infrastructure.base_service import BaseBackgroundService
from wayfindinglib import Wayfinder

if TYPE_CHECKING:
    from backend.services.data.stellar_service import StellarService
    from backend.services.data.target_service import TargetService
    from backend.services.processing.image_processing_service import ImageProcessingService
    from backend.services.processing.job_service import JobService
    from backend.services.processing.quality_measurement_service import QualityMeasurementPort

logger = logging.getLogger(__name__)

INGESTION_LOG_LINES = 100
"""How many of an ingestion job's last log lines its status answer holds."""


class IngestionService(BaseBackgroundService):
    """Orchestrates frame ingestion from Local or Remote sources."""

    def __init__(
        self,
        target_service: TargetService | None = None,
        config_service: AppConfiguration | None = None,
        calibration: Any = None,
        stellar_service: StellarService | None = None,
        job_service: JobService | None = None,
        image_processing_service: ImageProcessingService | None = None,
        wayfinder: Wayfinder | None = None,
        quality_measurement_service: QualityMeasurementPort | None = None,
    ) -> None:
        super().__init__(job_service=job_service)
        self._quality_measurement_service = quality_measurement_service
        self._target_service = target_service
        self._config_service = config_service
        self._calibration = calibration
        self._stellar_service = stellar_service
        self._image_processing_service = image_processing_service
        self._wayfinder = wayfinder

    def _resolve_remote_folder(self, folder_name: str | None) -> str | None:
        """Find the remote folder a target or folder name refers to.

        Uses the library's name matching (`control.remote.query_folders`
        with ``text``), so a copy and this lookup always agree.

        Parameters
        ----------
        folder_name : `str` or `None`
            The target or folder name.

        Returns
        -------
        folder : `str` or `None`
            The matching remote folder name, or `None` if none matches.
        """
        if not folder_name:
            return None
        matches = self._wayfinder.control.remote.query_folders(kind="all", text=folder_name)
        return matches[0] if len(matches) else None

    def scan_remote_targets(self) -> list[Any]:
        """Return list of folders in remote Pictures.

        Returns
        -------
        folders : `list`
            Folder names found in the remote Pictures directory.
        """
        return list(self._wayfinder.control.remote.query_folders(kind="all"))

    def scan_remote_targets_rpc(self) -> dict:
        """RPC wrapper for scanning remote targets.

        Returns
        -------
        result : `dict`
            A dict with a ``"folders"`` key containing the folder list and a
            ``"reachable"`` key. When the list is empty, ``reachable`` says
            whether the observatory computer answered: an offline computer is
            a status, not an error.
        """
        folders = self.scan_remote_targets()
        return {"folders": folders, "reachable": True if folders else self._remote_reachable()}

    def _remote_reachable(self) -> bool:
        """Say whether the observatory computer answers.

        Returns
        -------
        reachable : `bool`
            `False` when the library reports the computer offline, which is
            a status, not an error.
        """
        try:
            self._wayfinder.control.remote.check_connection()
        except ExternalServiceError:
            return False
        return True

    def _list_calibration_files(self) -> dict[str, list[str]]:
        """List remote FITS files for each Dark/Bias/Flat folder found.

        Shared by `get_remote_stats` and `list_remote_files` so the
        file count shown next to the target name and the file list
        the UI lets the user select from always agree.

        Returns
        -------
        files_by_folder : `dict`
            Maps each found remote calibration folder name (e.g.
            ``"Dark"``) to its list of FITS file relative paths.
            Folders not found on the telescope are omitted.
        """
        files_by_folder: dict[str, list[str]] = {}
        for remote_folder in self._wayfinder.control.remote.query_folders(kind="calibration"):
            files = [
                remote_file.path for remote_file in self._wayfinder.control.remote.query_files(remote_folder)
            ]
            if files:
                files_by_folder[remote_folder] = files
        return files_by_folder

    def get_remote_stats(self, folder: str) -> dict[str, Any]:
        """Return file count for a remote folder resolving the name first.

        Returns
        -------
        stats : `dict`
            A dict with ``"fileCount"``, ``"resolvedFolder"`` and
        ``"reachable"`` keys. When the observatory computer cannot be
        reached, ``reachable`` is `False` and ``fileCount`` is 0: that
        is a status, not an error.
        """
        try:
            if folder and folder.lower() == "calibration":
                total_count = sum(len(files) for files in self._list_calibration_files().values())
                # Use "Calibration" as the resolved folder name so
                # frontend keeps it
                return {"fileCount": total_count, "resolvedFolder": "Calibration", "reachable": True}

            folder_name = self._resolve_remote_folder(folder)
            if not folder_name:
                folder_name = folder

            count = len(self._wayfinder.control.remote.query_files(folder_name))
        except ExternalServiceError as error:
            logger.debug("Remote folder stats unavailable: %s", error)
            return {"fileCount": 0, "resolvedFolder": folder, "reachable": False}
        return {"fileCount": count, "resolvedFolder": folder_name, "reachable": True}

    def list_remote_files(self, folder: str) -> dict:
        """List individual FITS filenames in a remote target folder.

        Returns
        -------
        result : `dict`
            A dict with ``"files"``, ``"resolvedFolder"`` and ``"reachable"``
        keys. When the observatory computer cannot be reached,
        ``reachable`` is `False` and ``files`` is empty: that is a status,
        not an error.
        """
        try:
            return self._list_remote_files(folder)
        except ExternalServiceError as error:
            logger.debug("Remote file list unavailable: %s", error)
            return {"files": [], "resolvedFolder": folder, "reachable": False}

    def _list_remote_files(self, folder: str) -> dict:
        """List the remote files, raising if the computer cannot be reached.

        Returns
        -------
        result : `dict`
            A dict with ``"files"``, ``"resolvedFolder"`` and
            ``"reachable"`` keys.
        """
        if folder and folder.lower() == "calibration":
            # Prefix each file with its calibration folder ("Dark/foo.fits")
            # so the UI can tell Dark/Bias/Flat frames apart in one list,
            # and so a per-file selection can be routed back to the right
            # folder when ingestion actually downloads them.
            files = [
                f"{folder_name}/{file_path}"
                for folder_name, folder_files in self._list_calibration_files().items()
                for file_path in folder_files
            ]
            return {"files": files, "resolvedFolder": "Calibration", "reachable": True}

        folder_name = self._resolve_remote_folder(folder)
        if not folder_name:
            folder_name = folder
        files = [remote_file.path for remote_file in self._wayfinder.control.remote.query_files(folder_name)]
        return {"files": files, "resolvedFolder": folder_name, "reachable": True}

    def _as_job(self, job_id: str, job_type: str, target_id: str) -> Any:
        """Make this ingestion job the current job for library work.

        Parameters
        ----------
        job_id : `str`
            The ingestion job's id.
        job_type : `str`
            The job's type.
        target_id : `str`
            The target or folder the work is for.

        Returns
        -------
        context : `contextlib.AbstractContextManager`
            ``running_as_job`` over the job store, or a context that does
            nothing when there is no job service.
        """
        import contextlib

        from astrometricslib.jobs import running_as_job

        if self._job_service is None:
            return contextlib.nullcontext()
        return running_as_job(job_id, self._job_service.repository, job_type=job_type, target_id=target_id)

    def get_ingestion_status(self, job_id: str) -> dict:
        """Return ingestion job status, progress, and tail of log lines.

        Returns
        -------
        status : `dict`
            A dict with ``"status"``, ``"progress"``, and ``"logs"``
            keys.

        Raises
        ------
        ConfigurationError
            If no job service is set up, so no job can be looked up.
        NotFoundError
            If there is no job with id ``job_id``.
        """
        if not self._job_service:
            raise ConfigurationError("The job service is not set up, so ingestion jobs cannot be looked up.")

        job = self._job_service.get_job(job_id)
        if not job:
            raise NotFoundError(f"There is no ingestion job {job_id}.", details={"job_id": job_id})

        entries = self._job_service.get_log_entries_for_job(job_id)[-INGESTION_LOG_LINES:]
        logs = [f"{entry['created_at']} - {entry['level']} - {entry['message']}" for entry in entries]
        progress_pct = 0
        if getattr(job, "progress_total", 0) > 0:
            progress_pct = int(
                (getattr(job, "progress_current", 0) / getattr(job, "progress_total", 1)) * 100
            )

        return {"status": getattr(job, "status", "unknown"), "progress": f"{progress_pct}%", "logs": logs}

    def start_ingestion_by_args(
        self,
        type: str,
        sourcePath: str,  # ruff: ignore[invalid-argument-name] -- must match the RPC param name dispatched by rpc_router.py
        targetName: str | None = None,  # ruff: ignore[invalid-argument-name] -- must match the RPC param name dispatched by rpc_router.py
        telescope: str | None = None,
        selectedFiles: list | None = None,  # ruff: ignore[invalid-argument-name] -- must match the RPC param name dispatched by rpc_router.py
    ) -> dict:
        """Start ingestion from structured arguments.

        Returns
        -------
        result : `dict`
            A dict with a ``"jobId"`` key for the submitted job.
        """
        payload = {
            "type": type,
            "sourcePath": sourcePath,
            "targetName": targetName,
            "telescope": telescope,
            "selectedFiles": selectedFiles,
        }
        job_id = self.start_ingestion(payload)
        return {"jobId": job_id}

    def start_ingestion(self, payload: dict[str, Any]) -> str:
        """Start an ingestion background task.

        Returns
        -------
        job_id : `str`
            The id of the active or newly submitted job.
        """
        target_name = payload.get("targetName") or "unknown"
        if self._job_service:
            for job in self.get_live_jobs_for_target(target_name, "ingestion"):
                return job.id

        # Isolated log file per job
        safe_target = target_name.replace(" ", "_").replace("/", "_")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_dir = self._config_service.get_logs_path()
        log_file = str(log_dir / f"ingest_{safe_target}_{timestamp}.log")

        return self._submit_job(
            target_name, "ingestion", self._run_ingestion, payload, log_file_path=log_file
        )

    def start_reindex(self) -> str:
        """Start a full library re-indexing background task.

        Returns
        -------
        job_id : `str`
            The id of the active or newly submitted job.
        """
        if self._job_service:
            active_jobs = self._job_service.get_jobs_for_target(
                "global", job_type="reindex", status="started"
            )
            for job in active_jobs:
                # Check if it's actually in our memory pool
                if self.is_processing(job.id):
                    return job.id
                else:
                    # Stale job from previous run/crash! Mark as failed.
                    self._job_service.update_job(
                        job.id, status="failed", status_message="Backend restarted while job was running."
                    )

        # Isolated log file per job

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_dir = self._config_service.get_logs_path()
        log_file = str(log_dir / f"reindex_{timestamp}.log")

        return self._submit_job("global", "reindex", self._run_reindex, log_file_path=log_file)

    def _run_reindex(
        self, job_id: str, target_id: str, log_file_path: str | None = None, **kwargs: object
    ) -> bool:
        """Background task to re-index all files in the library.

        Parameters
        ----------
        job_id : `str`
            The job this run records into.
        target_id : `str`
            Not used: a re-index covers the whole library.
        log_file_path : `str`, optional
            Where the job's own log file is written.
        **kwargs : `object`
            Not used; the job runner passes its own options.

        Returns
        -------
        success : `bool`
            `True` once re-indexing completes.
        """
        from astrometricslib.jobs import capture_job_logs

        with capture_job_logs(
            job_id=job_id,
            log_file_path=log_file_path,
            job_store=self._job_service.repository if self._job_service else None,
        ):
            return self._reindex_library(job_id)

    def _reindex_library(self, job_id: str) -> bool:
        """Re-index every target folder and calibration frame, with progress.

        Returns
        -------
        success : `bool`
            `True` once re-indexing completes.
        """
        self._log(job_id, "Starting full library re-index...")

        # 1. Reindex every target folder on disk. The library creates a
        # target for a new folder and saves each target as it finishes. Run
        # as this job, the library logs each folder and counts them as the
        # job's progress.
        if self._job_service:
            from astrometricslib.jobs import running_as_job

            with running_as_job(job_id, self._job_service.repository, job_type="reindex", target_id="global"):
                report = self._target_service.reindex_library(prune_missing=True)
        else:
            report = self._target_service.reindex_library(prune_missing=True)
        new_paths = set(report.added)
        for target in self._target_service.get_targets() if new_paths else []:
            if any(frame.path in new_paths for frame in target.frames):
                self._start_measurement(job_id, target.id)
        self._log(
            job_id,
            f"Light frames indexed and saved: {len(report.added)} new, {len(report.updated)} read again, "
            f"{len(report.removed)} no longer there.",
        )

        # 3. Refresh calibration frames
        self._log(job_id, "Scanning dark, bias and flat frames...")
        reports = self._calibration.frames.scan(prune_missing=True)
        added_kinds = [report.kind for report in reports if report.added_count]
        self._log(job_id, "Calibration frames indexed and saved.")
        self._measure_new_calibration_frames(job_id, added_kinds)

        # 4. Migrate Stellar Objects to SQLite
        if hasattr(self._target_service, "stellar_service") and self._target_service.stellar_service:
            self._log(job_id, "Migrating stellar objects to SQLite...")
            self._target_service.stellar_service.save_objects()
        elif hasattr(self, "_stellar_service") and self._stellar_service:
            self._log(job_id, "Migrating stellar objects to SQLite...")
            self._stellar_service.save_objects()

        self._log(job_id, "Re-index complete.")
        return True

    def _start_measurement(self, job_id: str, target_id: str) -> None:
        """Start measuring a target's new light frames, in the background.

        The job runs on its own thread and announces ``quality:measured`` when
        it stores rows. A failure to start it never fails the ingestion.

        Parameters
        ----------
        job_id : `str`
            The ingestion job, for the log line.
        target_id : `str`
            The target that gained frames.
        """
        if self._quality_measurement_service is None:
            return
        try:
            self._quality_measurement_service.start_frame_measurements(target_id)
        except Exception:  # starting the measurement must never fail the ingestion: log it
            logger.exception("Could not start measuring the new frames of %s", target_id)
            return
        self._log(job_id, f"Measuring the new frames of {target_id} in the background.")

    def _measure_new_calibration_frames(self, job_id: str, added_kinds: list[str]) -> None:
        """Start measuring the dark and bias frames that were just added.

        The library's rescan does not measure darks and biases, so a new set
        would stay "not checked". This asks the image processing service to
        measure them in the background. That service runs one measurement at
        a time and the job reads only new or changed files. Flats are
        measured by the rescan itself. A failure is logged and never fails
        the ingestion.

        Parameters
        ----------
        job_id : `str`
            The ingestion job, for the log.
        added_kinds : `list` [`str`]
            The kinds of calibration frame the rescan found new files of.
        """
        if self._image_processing_service is None or not ({"dark", "bias"} & set(added_kinds)):
            return
        try:
            started = self._image_processing_service.measure_new_calibration_frames(added_kinds)
        except Exception:  # a trigger must never fail the ingestion: log it
            logger.exception("Could not start measuring the new calibration frames")
            return
        if started:
            self._log(job_id, "Measuring the new dark and bias frames in the background.")

    def _announce_measurements(self, job_id: str, measurement_results: list[dict[str, Any]]) -> None:
        """Announce what the frame sync measured.

        The frame sync measures the frames it adds, and returns the summary of
        that run. This announces it, so the screens that show quality numbers
        read them again. It starts no second run. A failure here is logged and
        never fails the ingestion.

        Parameters
        ----------
        job_id : `str`
            The ingestion job, for the log.
        measurement_results : `list` [`dict`]
            The summaries (as plain dicts) that the sync returned under
            ``measurements``.
        """
        if not measurement_results or self._quality_measurement_service is None:
            return
        try:
            self._quality_measurement_service.announce_summaries(measurement_results)
        except Exception:  # an announcement must never fail the ingestion: log it
            logger.exception("Could not announce the quality rows of the ingestion")
            return
        self._log(job_id, "Measured the new frames.")

    def _log(self, job_id: str, message: str) -> None:
        """Show a progress line on the job and write it to the log.

        Inside the job's `capture_job_logs` block the line also reaches the
        job's own log file and rows.

        Parameters
        ----------
        job_id : `str`
            The job the line belongs to.
        message : `str`
            The line to write.
        """
        if self._job_service:
            self._job_service.update_job(job_id, status_message=message)
        logger.info("[Job %s] %s", job_id, message)

    def _run_ingestion(
        self,
        job_id: str,
        target_id: str,
        payload: dict[str, Any],
        log_file_path: str | None = None,
        **kwargs: object,
    ) -> bool:
        """Background worker for frame ingestion.

        Downloads and sorts frames from a remote or local source.

        Returns
        -------
        success : `bool`
            `True` once ingestion completes.
        """
        from astrometricslib.jobs import capture_job_logs

        # Flip the job out of its initial "started" row the moment work
        # actually begins -- without this the status the UI polls never
        # changes until the whole download finishes, so a long transfer
        # looks frozen even while it is progressing normally.
        if self._job_service:
            self._job_service.update_job(
                job_id, status="running", progress=0, status_message="Starting download..."
            )

        # capture_job_logs attaches handlers to both this job's own logger
        # (the name `_log` below writes through) and the shared
        # "astrometricslib" logger, and writes rows to the jobs database so
        # the ingest dialog's log panel has something to show instead of
        # "No logs available.". See astrometricslib.foundation.jobs.runner.
        with capture_job_logs(
            job_id=job_id,
            log_file_path=log_file_path,
            job_store=self._job_service.repository if self._job_service else None,
        ):
            return self._run_ingestion_body(job_id, target_id, payload)

    def _run_ingestion_body(self, job_id: str, target_id: str, payload: dict[str, Any]) -> bool:
        """Do the actual ingestion work inside an already-captured job log.

        Returns
        -------
        success : `bool`
            `True` once ingestion completes.

        Raises
        ------
        NotFoundError
            If the remote or local source cannot be found.
        AstrometricsError
            If the remote download fails with a named error, which is
            passed on unchanged.
        ExternalServiceError
            If the remote download fails in any other way.
        """
        measurement_results: list[dict[str, Any]] = []
        ingest_type = payload.get("type", "local")
        target_name = payload.get("targetName")
        selected_files = payload.get("selectedFiles", None)

        if target_name and self._target_service:
            # Create target immediately so it appears in UI during
            # long downloads
            target = self._target_service.get_targets(target_name)
            if not target:
                self._target_service.create_target(target_name)

        # --- 1. Determine Source ---
        source_dir = ""

        if ingest_type == "remote":
            provided_source = payload.get("sourcePath")

            # Check for special 'Calibration' meta-target
            if target_name and target_name.lower() == "calibration":
                self._log(job_id, "Calibration Mode: Scanning for Dark, Bias, Flat folders...")

                # Same lookup get_remote_stats/list_remote_files use, so
                # what this job finds always matches what the dialog
                # showed the user before they clicked Start Download.
                calibration_files_by_folder = self._list_calibration_files()
                for remote_folder, folder_files in calibration_files_by_folder.items():
                    self._log(job_id, f"Found {remote_folder} ({len(folder_files)} files)")

                downloaded_folders = list(calibration_files_by_folder.keys())
                if not downloaded_folders:
                    self._log(job_id, "No calibration folders found on telescope.")
                    raise NotFoundError("No calibration folders found on telescope.")

                # list_remote_files prefixes each calibration file with its
                # folder ("Dark/foo.fits") so a selection spanning
                # Dark/Bias/Flat can be split back out per folder here. A
                # folder with nothing selected in it is skipped rather than
                # downloaded anyway -- this is how "Darks only" works:
                # select only Dark files (e.g. via the "Dark Only" button).
                folder_selected_files_by_folder: dict[str, list[str] | None] = {}
                for rf in downloaded_folders:
                    if selected_files:
                        prefix = f"{rf}/"
                        folder_files = [f[len(prefix) :] for f in selected_files if f.startswith(prefix)]
                    else:
                        folder_files = None
                    folder_selected_files_by_folder[rf] = folder_files

                downloaded_count = 0

                for rf in downloaded_folders:
                    folder_selected_files = folder_selected_files_by_folder[rf]
                    if selected_files and not folder_selected_files:
                        self._log(job_id, f"Skipping {rf}: no files selected.")
                        continue

                    self._log(job_id, f"Downloading {rf} into the calibration library...")
                    try:
                        with self._as_job(job_id, "ingestion", rf):
                            self._wayfinder.control.remote.sync_frames(
                                kind=rf.strip().lower(), files=folder_selected_files
                            )
                    except (AstrometricsError, OSError) as e:
                        self._log(job_id, f"Failed to download {rf}: {e}")
                    downloaded_count += 1
                    if self._job_service and downloaded_folders:
                        progress_pct = min(int(downloaded_count / len(downloaded_folders) * 100), 99)
                        self._job_service.update_job(job_id, progress=progress_pct)

                self._log(job_id, "Download complete.")

            else:
                remote_target = self._resolve_remote_folder(target_name)
                if not remote_target:
                    remote_target = provided_source

                if not remote_target:
                    self._log(job_id, f"Could not find remote folder for '{target_name}'")
                    raise NotFoundError(
                        f"Could not find remote folder for '{target_name}'", details={"target": target_name}
                    )

                total_files = (
                    len(selected_files)
                    if selected_files
                    else len(self._wayfinder.control.remote.query_files(remote_target))
                )
                self._log(job_id, f"Found {total_files} files in {remote_target}")

                # Fetch target instance
                target = self._target_service.get_targets(target_name)
                if not target:
                    target = self._target_service.create_target(target_name)

                self._log(job_id, f"Downloading telescope frames for Target {target_name}...")
                try:
                    # Run as this job: the library writes its progress
                    # messages (one "Downloading: <file>" line per file) to
                    # this job's log.
                    targets = self._wayfinder.astrometrics.targets
                    library_target = targets.get(target_name) or targets.create(target_name)
                    with self._as_job(job_id, "ingestion", target_name):
                        sync_result = self._wayfinder.control.remote.sync_frames(
                            library_target, files=selected_files, force=False
                        )
                    measurement_results = list(sync_result.measurements or [])
                    self._log(job_id, "Download complete.")
                except AstrometricsError as e:
                    self._log(job_id, f"Download failed: {e}")
                    raise
                except Exception as e:  # rsync or ssh failed in a way the driver did not name
                    self._log(job_id, f"Download failed: {e}")
                    raise ExternalServiceError(f"Download failed: {e}") from e
        else:
            source_dir = payload.get("sourcePath")
            if not os.path.exists(source_dir):
                self._log(job_id, f"Source directory not found: {source_dir}")
                raise NotFoundError(f"Source directory not found: {source_dir}", details={"path": source_dir})

        # --- 2. Ingestion Logic ---
        if ingest_type != "remote":
            # Local frames are added through the core library: it moves the
            # files into the target's folder, indexes, saves and measures them.
            astrometrics = self._wayfinder.astrometrics
            library_target = astrometrics.targets.get(target_name) or astrometrics.targets.create(target_name)
            added = astrometrics.targets.frames.add(library_target, [source_dir])
            if added:
                nights = {
                    observing_night_id(frame.capture.started_at.timestamp())
                    for frame in added
                    if frame.capture.started_at is not None
                }
                measurement_results = [
                    {
                        "target_id": library_target.id,
                        "frames_measured": len(added),
                        "observing_night_ids": sorted(nights),
                    }
                ]
            self._log(job_id, "Local frames added to the library.")

        # The sync already measured the frames it added. Announce that run's
        # own result; there is no second run (a frame that failed is measured
        # by an explicit run or the re-index).
        self._announce_measurements(job_id, measurement_results)

        # --- 3. Regeneration ---
        self._log(job_id, "Refreshing Shared State...")

        # Use the injected target_service directly
        if self._target_service:
            # 1. Update Calibration Library
            try:
                if self._calibration:
                    added_kinds = [
                        report.kind for report in self._calibration.frames.scan() if report.added_count
                    ]
                    self._measure_new_calibration_frames(job_id, added_kinds)
            except (AstrometricsError, *FITS_READ_ERRORS) as e:
                logger.warning("Failed to refresh calibration library in ingestion job: %s", e)

            # 2. Update Targets

            if target_name:
                target = self._target_service.get_targets(target_name)
                if not target:
                    target = self._target_service.create_target(target_name)
                self._target_service.refresh_target_images(target)

        self._log(job_id, "Download Complete.")
        return True
