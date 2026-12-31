"""Dependency injection container for the high-level interface backend.

Constructs and holds the single `Container` instance (`container`) that
`backend/routers/` reach through `backend.container.get_container()` to
obtain fully wired service instances.

Creating the `Container` builds nothing. `init_resources()` builds the
services and `shutdown_resources()` stops them. The backend calls them from
the app's lifespan in `backend/main_backend.py`, so importing that module
starts nothing.
"""

import logging
import os

from backend.services.analysis.analysis_orchestrator import AnalysisOrchestrator
from backend.services.data.image_service import ImageService
from backend.services.data.newest_capture import newest_capture_path
from backend.services.data.stellar_service import StellarService
from backend.services.data.target_service import TargetService
from backend.services.infrastructure.handoff_service import HandoffService
from backend.services.infrastructure.maintenance_service import MaintenanceService
from backend.services.infrastructure.notification_service import NotificationService
from backend.services.infrastructure.sync_service import SyncService
from backend.services.observatory.target_imaging_executor import TargetImagingExecutor
from backend.services.observatory.telescope_service import TelescopeService
from backend.services.observatory.wrong_filter_watch import WrongFilterWatch
from backend.services.processing.image_processing_service import ImageProcessingService
from backend.services.processing.job_service import JobService

logger = logging.getLogger(__name__)


class Container:
    """Dependency Injection Container.

    Centralizes the initialization of singletons and services to ensure
    dependencies are properly wired and shared across the application.
    """

    def _plan_written_by_a_script(self) -> None:
        """Have the session and every app read the plan again."""
        if self.target_imaging_executor is not None:
            self.target_imaging_executor.note_plan_changed()
        if self.plan_service is not None:
            self.plan_service.announce_read_again()

    def __init__(self) -> None:
        """Start with every service unset; `init_resources` builds them."""
        # Core Infrastructure
        self.config_service = None
        self.filter_service = None
        self.library_claim = None
        self.calibration = None
        self.calibration_service = None

        # Domain Services
        self.astrometrics = None
        self.wayfinder = None
        self.target_service = None
        self.stellar_object_service = None
        self.image_service = None
        self.image_processing_service = None
        self.sync_service = None
        self.quality_measurement_service = None
        self.stack_review_service = None
        self.stacking_gain_service = None
        self.job_history_service = None
        self.library_call_service = None
        self.socket_manager = None
        self.telescope_service = None
        self.auto_download_service = None
        self.auto_connect_service = None
        self.notification_service = None
        self.handoff_service = None
        self.phone_access_service = None
        self.computer_setup_service = None
        self.app_selection_service = None
        self.settings_service = None
        self.location_service = None
        self.observatory_source_service = None
        self.equipment_service = None
        self.documentation_service = None
        self.ingestion_service = None
        self.system_status_service = None
        self.guiding_service = None
        self.alignment_service = None
        self.mosaic_service = None
        self.plan_service = None
        self.cloud_forecast_service = None
        self.performance_service = None
        self.analysis_orchestrator = None
        self.job_repository = None
        self.job_service = None
        self.job_watch = None
        self.skyline_map_service = None
        self.maintenance_service = None
        self.library_backup_service = None
        self.target_imaging_executor = None
        self.stellar_service = None

        self.initialized = False

    def _forget_site_answers(self) -> None:
        """Drop what was worked out for the old observatory site."""
        if self.plan_service:
            self.plan_service.forget_kept_reads()
        if self.stellar_service:
            self.stellar_service.forget_site_answers()
        if self.suggestion_refresh_worker:
            self.suggestion_refresh_worker.request(None)

    def init_resources(self) -> None:
        """Initialize all resources.

        Safe to call multiple times; subsequent calls are no-ops once
        `initialized` is `True`. If building fails partway, whatever was
        started (the maintenance thread, the INDI worker client) is stopped
        and the container is reset, so a later call starts clean instead of
        building a second set of services.
        The error from the failing step is raised again after the cleanup.
        """
        if self.initialized:
            return
        try:
            self._build_resources()
        except Exception:
            self.shutdown_resources()
            self.__init__()
            raise

    def _running_work(self) -> list[str]:
        """List the jobs, imaging, copies and downloads that are running now.

        Returns
        -------
        work : `list` [`str`]
            One short text per kind of running work; empty when idle.
        """
        work = []
        try:
            jobs = self.job_service.get_active_jobs() if self.job_service is not None else []
        except Exception:
            # A restart that loses a running job is worse than a refused
            # restart, so a failed check counts as busy.
            logger.warning("Could not list the running jobs", exc_info=True)
            work.append("could not check the running jobs")
            jobs = []
        if jobs:
            work.append(f"{len(jobs)} job(s) running (for example stacking)")
        syncs = self.sync_service.get_all_active_syncs() if self.sync_service else []
        if syncs:
            work.append(f"{len(syncs)} frame download(s) running")
        if self.sync_service is not None and self.sync_service.is_log_sync_running():
            work.append("guide log copy running")
        if self.target_imaging_executor is not None and self.target_imaging_executor.is_running():
            work.append("target imaging session running")
        pending = self.auto_download_service.pending_timer_count() if self.auto_download_service else 0
        if pending:
            work.append(f"{pending} automatic frame download(s) waiting to start")
        return work

    def shutdown_resources(self) -> None:
        """Stop the background threads and processes the container started.

        Stops the maintenance thread, the background re-reads of the target
        reviews, the library backup schedule (after one
        last backup when ``backup_path`` is set), the Wayfinder's background
        readers (such as the PHD2 event reader) and INDI worker process, and
        every Siril process the library started. Siril runs in a session of
        its own and the backend's exit runs no `atexit` handlers, so without
        this call a Siril would outlive the backend.
        Safe to call more than once, and safe on a container that was never
        initialized or only partly built.
        """
        if self.maintenance_service is not None:
            self.maintenance_service.stop()
        if self.library_backup_service is not None:
            # Stops the schedule and makes one last backup if one is set up.
            try:
                self.library_backup_service.stop()
            except Exception:  # shutdown must go on to stop the rest
                logger.exception("Could not make the backup at shutdown")
            self.library_backup_service = None
        if self.auto_download_service is not None:
            self.auto_download_service.stop()
        if self.astrometrics is not None:
            try:
                from astrometricslib.drivers import get_stacking_driver

                get_stacking_driver().stop_running_programs()
            except Exception:  # shutdown must go on to stop the rest
                logger.exception("Could not stop the stacking programs at shutdown")
        if self.wayfinder is not None:
            self.wayfinder.close()
        self.initialized = False

    def _build_resources(self) -> None:
        """Construct and wire every service, then start maintenance."""
        # 1. Initialize Configuration
        from astrometricslib import get_configuration

        self.config_service = get_configuration()

        # 1b. Claim the library before anything else, and so before the
        # Wayfinder can start its INDI child process (it starts on the first
        # call that needs INDI, never at construction). The child shares this
        # process's claim. If another program holds the claim, the backend
        # goes on read-only and shows who holds it (see `library_claim`).
        from backend.services.infrastructure.library_claim import LibraryClaim

        self.library_claim = LibraryClaim(str(self.config_service.get_logs_db_path()))
        if not self.library_claim.try_claim():
            logger.info(
                "The library is held by %s; starting read-only until it exits.",
                self.library_claim.holder.describe() if self.library_claim.holder else "another program",
            )

        # The observatory source: the backend only reports it and saves a new
        # choice. A launcher, when one runs the backend, builds the world.
        from backend.services.observatory.observatory_source_service import ObservatorySourceService

        self.observatory_source_service = ObservatorySourceService()

        # 2. Initialize Data Services & Calibration
        from astrometricslib import Astrometrics
        from wayfindinglib import Wayfinder

        self.astrometrics = Astrometrics(self.config_service)
        # The real INDI client runs in its own OS process, not here:
        # pyindi-client does not release the GIL during its blocking calls,
        # so running it in this process would freeze the whole backend
        # (every concurrent request, the event loop, everything) for
        # however long that call takes. The Wayfinder starts that process
        # on the first call that needs INDI, and `Wayfinder.close()` (see
        # `shutdown_resources`) stops it. Tests (ASTROMETRICS_TESTING) use
        # the simulator in this process.
        testing = bool(os.getenv("ASTROMETRICS_TESTING"))
        self.wayfinder = Wayfinder(
            self.config_service,
            astrometrics=self.astrometrics,
            simulated=testing,
            separate_process=not testing,
            open_port_forwards=not testing,
        )

        self.target_service = TargetService(self.config_service, astrometrics=self.astrometrics)
        self.stellar_object_service = StellarService(
            self.config_service, astrometrics=self.astrometrics, wayfinder=self.wayfinder
        )
        self.stellar_service = self.stellar_object_service
        # The plan service, built below, knows when tonight began.
        self.image_service = ImageService(
            target_service=self.target_service, night_start=lambda: self.plan_service.tonight_start()
        )
        from astrometricslib.jobs import JobStore

        self.job_repository = JobStore(
            str(self.config_service.get_logs_db_path()), read_only=self.library_claim.read_only
        )
        self.job_service = JobService(self.job_repository, logs_folder=self.config_service.get_logs_path())
        self.maintenance_service = MaintenanceService(self.job_service)
        # Reuse the library's one calibration catalog, and load its index
        # from disk now (the first question builds and loads it).
        self.calibration = self.astrometrics.calibration
        self.calibration.query(limit=0)
        from backend.services.processing.calibration_service import CalibrationService

        self.calibration_service = CalibrationService(self.astrometrics)

        # 3. Initialize Hardware Drivers: the Wayfinder builds its own (above).

        from backend.services.infrastructure.settings_service import SettingsService

        self.settings_service = SettingsService(
            self.config_service,
            configurations=self.astrometrics.equipment,
            is_session_locked=lambda: bool(
                self.target_imaging_executor and self.target_imaging_executor.is_locked()
            ),
            on_site_changed=self._forget_site_answers,
        )

        from backend.services.infrastructure.location_service import LocationService

        self.location_service = LocationService()

        # 4. Initialize Infrastructure Services
        from backend.services.infrastructure.socket_manager import SocketManager

        self.socket_manager = SocketManager()
        # stellar_object_service is constructed earlier in this method, before
        # socket_manager exists, so it's wired in here instead of passed to
        # the constructor.
        self.stellar_object_service.set_socket_manager(self.socket_manager)

        from backend.services.infrastructure.astrometrics_service import AstrometricsService

        self.astrometrics_service = AstrometricsService(self.socket_manager)

        from backend.services.processing.job_watch import JobWatch

        self.job_watch = JobWatch(self.astrometrics, self.astrometrics_service)

        # The queue is kept in the user's state folder, which is writable even
        # when the code folder is read-only.
        notification_path = os.path.join(str(self.config_service.get_state_path()), "notifications.json")
        self.notification_service = NotificationService(storage_path=notification_path)
        self.handoff_service = HandoffService(socket_manager=self.socket_manager)

        from backend.services.infrastructure.app_selection_service import AppSelectionService

        # What is picked in Image Processing, for scripts and the AI.
        self.app_selection_service = AppSelectionService(handoff_service=self.handoff_service)

        from backend.services.observatory.guiding_service import GuidingService

        self.guiding_service = GuidingService(
            observatory_api=self.wayfinder.observatory,
            is_aligning=lambda: self.alignment_service is not None and self.alignment_service.is_active(),
        )

        # 5. Initialize Domain Services with proper DI
        from backend.services.observatory.alignment_service import AlignmentService

        # It reads the stored attempts through `observatory.performance` and
        # runs centering through `observatory.mount`.
        self.alignment_service = AlignmentService(observatory_api=self.wayfinder.observatory)
        self.telescope_service = TelescopeService(
            guiding_service=self.guiding_service,
            target_service=self.target_service,
            wayfinder=self.wayfinder,
            astrometrics_service=self.astrometrics_service,
            alignment_service=self.alignment_service,
        )

        from backend.services.observatory.equipment_service import EquipmentService

        self.equipment_service = EquipmentService(
            observatory_api=self.wayfinder.observatory,
            configurations=self.astrometrics.equipment,
            config=self.config_service,
        )

        from backend.services.observatory.picture_sky import PictureSky
        from backend.services.observatory.skyline_map_service import SkylineMapService

        # The folder `scripts/skyline_scan.py` writes to.
        self.skyline_map_service = SkylineMapService(
            self.config_service.get_data_path() / "skyline",
            on_change=self.astrometrics_service.announce_skyline_map_changed,
            zones=self.equipment_service.get_horizon_zones,
            telescope=self.equipment_service.get_active_telescope,
            pictures=PictureSky(
                self.astrometrics, on_change=self.astrometrics_service.announce_skyline_map_changed
            ),
        )

        self.image_processing_service = ImageProcessingService(
            processing_api=self.astrometrics.processing,
            job_repository=self.job_repository,
            target_service=self.target_service,
            config_service=self.config_service,
            notification_service=self.notification_service,
            job_service=self.job_service,
            on_jobs_changed=self.job_watch.look,
        )

        self.analysis_orchestrator = AnalysisOrchestrator(
            config_service=self.config_service,
            stellar_service=self.stellar_object_service,
            target_service=self.target_service,
            notification_service=self.notification_service,
            job_service=self.job_service,
            on_jobs_changed=self.job_watch.look,
            astrometrics=self.astrometrics,
        )

        from backend.services.observatory.suggestion_refresh_worker import SuggestionRefreshWorker
        from backend.services.processing.quality_measurement_service import QualityMeasurementService

        self.suggestion_refresh_worker = SuggestionRefreshWorker(
            wayfinder=self.wayfinder, socket_manager=self.socket_manager
        )
        from backend.services.processing.stack_review_service import StackReviewService

        self.stack_review_service = StackReviewService(astrometrics=self.astrometrics)
        from backend.services.processing.stacking_gain_service import StackingGainService

        self.stacking_gain_service = StackingGainService(astrometrics=self.astrometrics)
        from backend.services.processing.job_history_service import JobHistoryService

        self.job_history_service = JobHistoryService(self.astrometrics)
        from backend.services.infrastructure.library_call_service import LibraryCallService

        self.library_call_service = LibraryCallService(
            self.astrometrics,
            self.wayfinder,
            announce=self.astrometrics_service.broadcast_library_changed,
            on_plan_write=self._plan_written_by_a_script,
        )
        self.quality_measurement_service = QualityMeasurementService(
            astrometrics=self.astrometrics,
            socket_manager=self.socket_manager,
            suggestion_trigger=self.suggestion_refresh_worker.request,
        )
        self.sync_service = SyncService(
            observatory_api=self.wayfinder.observatory,
            measurement_announcer=self.quality_measurement_service,
            suggestion_trigger=self.suggestion_refresh_worker.request,
            socket_manager=self.socket_manager,
            targets=self.astrometrics.targets,
            newest_picture=lambda: newest_capture_path(self.astrometrics.config),
        )

        # A phone's access: its key and how to reach this computer.
        from backend.services.infrastructure.phone_access import PhoneAccessService

        self.phone_access_service = PhoneAccessService()

        # The step of the telescope computer's setup that needs a password.
        from backend.services.observatory.computer_setup_service import ComputerSetupService

        self.computer_setup_service = ComputerSetupService(
            command=self.wayfinder.observatory.equipment.computer_setup_command
        )

        # The telescope status reports a running copy of new frames.
        self.telescope_service.set_frame_copy_sources(self.sync_service, self.job_service)

        # A change of observatory source restarts the backend in place. It
        # waits for running work, and stops every service first (see
        # `shutdown_resources`).
        self.observatory_source_service.set_busy_probe(self._running_work)
        self.observatory_source_service.set_shutdown_hook(self.shutdown_resources)

        # Copy each finished camera frame into the library. Off in tests, which
        # have no observatory computer to copy from.
        if not testing:
            from backend.services.observatory.auto_download_service import AutoDownloadService

            self.auto_download_service = AutoDownloadService(
                sync_service=self.sync_service,
                is_enabled=self.config_service.get_auto_download_frames,
            )
            self.telescope_service.set_auto_download_service(self.auto_download_service)

        from backend.services.observatory.imaging_service import ImagingService

        self.imaging_service = ImagingService(observatory_api=self.wayfinder.observatory)

        from backend.services.observatory.indi_diagnostics_service import IndiDiagnosticsService

        self.indi_diagnostics_service = IndiDiagnosticsService(observatory_api=self.wayfinder.observatory)

        from backend.services.observatory.mosaic_service import MosaicService

        self.mosaic_service = MosaicService(wayfinder=self.wayfinder)

        from backend.services.observatory.filter_service import FilterService
        from backend.services.observatory.plan_service import PlanService

        self.filter_service = FilterService(self.wayfinder.observatory, self.config_service)
        self.plan_service = PlanService(
            wayfinder=self.wayfinder,
            socket_manager=self.socket_manager,
            refresh_worker=self.suggestion_refresh_worker,
            available_filters=self.filter_service.get_available_filters,
        )

        from backend.services.observatory.cloud_forecast import CloudForecastService

        self.cloud_forecast_service = CloudForecastService(
            self.config_service,
            night_times=self.plan_service.night_times,
            night_moon=self.plan_service.night_moon,
        )

        from backend.services.observatory.guiding_judgment import main_pixel_limit_arcsec
        from backend.services.observatory.performance_service import PerformanceService

        self.performance_service = PerformanceService(
            observatory_api=self.wayfinder.observatory,
            guiding_limit=lambda: main_pixel_limit_arcsec(self.wayfinder.astrometrics),
            observations=lambda night: list(self.wayfinder.planner.observations.query(night=night)),
        )
        self.target_imaging_executor = TargetImagingExecutor(
            wayfinder=self.wayfinder,
            plan_service=self.plan_service,
            telescope_service=self.telescope_service,
            astrometrics_service=self.astrometrics_service,
        )
        self.telescope_service.set_session_step(self.target_imaging_executor.current_step)
        self.telescope_service.set_night_phase(self.target_imaging_executor.night_phase)
        self.telescope_service.set_mount_excuses(
            self.target_imaging_executor.waits_for_time, self.target_imaging_executor.reads_unasked_park
        )
        self.telescope_service.set_download_folder(self.target_imaging_executor.dark_folder)

        from backend.services.observatory.auto_connect_service import AutoConnectService

        # A telescope that was just switched on gets its devices connected
        # once. Nothing is asked while a session runs or is being started.
        executor = self.target_imaging_executor
        self.auto_connect_service = AutoConnectService(
            connect=self.wayfinder.observatory.equipment.connect_after_start,
            is_busy=lambda: executor.is_running() or executor.is_locked(),
            on_change=self.astrometrics_service.update_telescope_state,
        )
        self.telescope_service.set_connection_notes(self.auto_connect_service.notes)
        filter_watch = WrongFilterWatch(
            lambda target: getattr(self.wayfinder.astrometrics.targets.get(target), "frames", [])
        )
        self.telescope_service.set_filter_alerts(
            lambda: filter_watch.alerts(self.target_imaging_executor.taking())
        )

        from backend.services.processing.ingestion_service import IngestionService

        self.ingestion_service = IngestionService(
            target_service=self.target_service,
            config_service=self.config_service,
            calibration=self.calibration,
            stellar_service=self.stellar_object_service,
            job_service=self.job_service,
            wayfinder=self.wayfinder,
            quality_measurement_service=self.quality_measurement_service,
            on_jobs_changed=self.job_watch.look,
        )

        from backend.services.infrastructure.system_status_service import SystemStatusService

        self.system_status_service = SystemStatusService(astrometrics_service=self.astrometrics_service)

        from backend.services.infrastructure.documentation_service import DocumentationService

        self.documentation_service = DocumentationService()

        # 7. Start Background Maintenance
        self.maintenance_service.system_status_service = self.system_status_service
        self.maintenance_service.telescope_service = self.telescope_service
        self.maintenance_service.start()

        # Copies of the databases to backup_path (for example Google Drive).
        from backend.services.infrastructure.library_backup_service import LibraryBackupService

        self.library_backup_service = LibraryBackupService(self.config_service)
        self.library_backup_service.start()

        self.initialized = True


# Global Container Instance
container = Container()


def get_container() -> Container:
    """Dependency Injection helper for FastAPI.

    Returns
    -------
    container : `Container`
        The module-level singleton `Container` instance.
    """
    return container
