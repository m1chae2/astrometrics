"""Lightweight system status models and aggregation service.

Provides a low-cost "pulse" of telescope and processing state for
frequent UI polling, plus richer health/introspection models used by
the maintenance and scripting endpoints.
"""

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from backend.services.infrastructure.astrometrics_service import AstrometricsService


class FrameCopyPulse(BaseModel):
    """Progress of copying new frames of a target to this computer."""

    model_config = ConfigDict(populate_by_name=True)

    active: bool = False
    target_id: str | None = Field(default=None, alias="targetId")
    measured: int | None = None
    total: int | None = None


class TelescopePulse(BaseModel):
    """Lightweight snapshot of current telescope state for polling."""

    ra: str = "Unknown"
    dec: str = "Unknown"
    altitude: str = "Unknown"
    azimuth: str = "Unknown"
    tracking_status: str = Field("Unknown", alias="trackingStatus")
    connection_status: str = Field("Disconnected", alias="connectionStatus")
    temperature: str = "Unknown"
    humidity: str = "Unknown"
    filter: str = "Unknown"
    focuser_position: int = Field(0, alias="focuserPosition")
    guiding_history: list[dict[str, Any]] = Field(default_factory=list, alias="guidingHistory")
    alignment_attempts: list[Any] = Field(default_factory=list, alias="alignmentAttempts")
    alignment_targets: list[dict[str, Any]] = Field(default_factory=list, alias="alignmentTargets")
    alignment_active: bool = Field(default=False, alias="alignmentActive")
    polar_alignment: dict[str, Any] | None = Field(default=None, alias="polarAlignment")
    camera_temperature: str | None = Field(default=None, alias="cameraTemperature")
    camera_status: str | None = Field(default=None, alias="cameraStatus")
    target_name: str | None = Field(default=None, alias="targetName")
    frame_copy: FrameCopyPulse | None = Field(default=None, alias="frameCopy")


class ProcessingJobPulse(BaseModel):
    """Lightweight snapshot of a single background processing job."""

    target_id: str
    job_id: str
    status: str


class SystemPulse(BaseModel):
    """Aggregated lightweight system status for frequent polling."""

    telescope: TelescopePulse
    processing: list[ProcessingJobPulse] = []
    # Future: Add camera, safety, storage status here


class SystemStatusService:
    """Service responsible for aggregating system-wide status."""

    def __init__(self, astrometrics_service: AstrometricsService, astrometrics: Any | None = None) -> None:
        """Keep the services the status is read from.

        Parameters
        ----------
        astrometrics_service : `AstrometricsService`
            The live telescope and processing state.
        astrometrics : `Astrometrics`, optional
            The image library, for the spectrum file check. Without it that
            check is left out.
        """
        self._astrometrics_service = astrometrics_service
        self._astrometrics = astrometrics
        self._spectrum_files: dict[str, Any] | None = None
        self._spectrum_files_checked_at = 0.0
        self._last_vram_check = 0.0
        self._cached_vram = "Unknown (Non-NVIDIA or driver missing)"
        self._nvidia_available = True

    def get_pulse(self) -> SystemPulse:
        """Collect critical state from other services into one payload.

        Returns
        -------
        result : `SystemPulse`
            Pydantic model of the current telescope and processing
            state.
        """
        state = self._astrometrics_service.get_state()
        tele = state.get("telescope", {})
        proc = state.get("processing", [])

        tele_pulse = TelescopePulse(
            ra=tele.get("ra", "Unknown"),
            dec=tele.get("dec", "Unknown"),
            altitude=tele.get("altitude", "Unknown"),
            azimuth=tele.get("azimuth", "Unknown"),
            trackingStatus=tele.get("trackingStatus", "Unknown"),
            connectionStatus=tele.get("connectionStatus", "Disconnected"),
            temperature=tele.get("temperature", "Unknown"),
            humidity=tele.get("humidity", "Unknown"),
            filter=tele.get("filter", "Unknown"),
            focuserPosition=tele.get("focuserPosition", 0),
            guidingHistory=tele.get("guidingHistory", tele.get("guiding_history", [])),
            alignmentAttempts=tele.get("alignmentAttempts", tele.get("alignment_attempts", [])),
            alignmentTargets=tele.get("alignmentTargets", []),
            alignmentActive=tele.get("alignmentActive", tele.get("alignment_active", False)),
            cameraTemperature=tele.get("cameraTemperature", tele.get("camera_temperature")),
            cameraStatus=tele.get("cameraStatus", tele.get("camera_status")),
            targetName=tele.get("targetName", tele.get("target_name")),
            frameCopy=tele.get("frameCopy"),
        )

        proc_jobs = []
        for job in proc:
            proc_jobs.append(
                ProcessingJobPulse(
                    target_id=job.get("target_id", "unknown"),
                    job_id=job.get("job_id", "unknown"),
                    status=job.get("status", "unknown"),
                )
            )

        return SystemPulse(telescope=tele_pulse, processing=proc_jobs)

    def get_resource_usage(self) -> dict[str, Any]:
        """Collect system resource usage (RAM, VRAM).

        Returns
        -------
        resources : `dict`
            Dict with ``"system_ram_usage_percent"`` (`float`),
            ``"vram_status"`` (the cached or freshly polled VRAM status
            string) and, when the library is known, ``"spectrum_files"``
            (see `get_spectrum_file_status`).
        """
        import os
        import time

        import psutil

        resources = {
            "system_ram_usage_percent": psutil.virtual_memory().percent,
            "vram_status": self._cached_vram,
        }

        # Try to get VRAM via nvidia-smi if on Linux, throttling
        # calls to protect laptop battery / dGPU sleep states
        if os.name != "nt" and self._nvidia_available:
            now = time.time()
            if now - self._last_vram_check > 15.0:
                self._last_vram_check = now
                try:
                    import subprocess

                    smi_res = subprocess.run(
                        [
                            "nvidia-smi",
                            "--query-gpu=memory.used,memory.total",
                            "--format=csv,noheader,nounits",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=1.0,
                    )
                    if smi_res.returncode == 0:
                        self._cached_vram = smi_res.stdout.strip() + " MiB"
                        resources["vram_status"] = self._cached_vram
                    else:
                        self._nvidia_available = False
                        self._cached_vram = "Not Available (Non-NVIDIA or driver missing)"
                        resources["vram_status"] = self._cached_vram
                except OSError, subprocess.SubprocessError:
                    # nvidia-smi is missing or did not answer in time.
                    self._nvidia_available = False
                    self._cached_vram = "Not Available (Non-NVIDIA or driver missing)"
                    resources["vram_status"] = self._cached_vram

        spectrum_files = self.get_spectrum_file_status()
        if spectrum_files is not None:
            resources["spectrum_files"] = spectrum_files
        return resources

    SPECTRUM_FILE_CHECK_SECONDS = 900.0
    """How long a spectrum file check is reused. Each check reads every
    star spectrum once (about a second for 400 spectra), and a file goes
    missing only when someone deletes it, so a check every 15 minutes is
    plenty."""

    MISSING_SPECTRA_LISTED = 20
    """Most star ids the spectrum file status lists by name."""

    def get_spectrum_file_status(self) -> dict[str, Any] | None:
        """Say how many stars have a spectrum whose file is not on disk.

        A star's spectrum arrays live in a file beside the target's stacks.
        A star whose file is missing still has its spectrum results, but its
        arrays read as empty. This is a status to show, not an error.

        Returns
        -------
        status : `dict` or `None`
            ``{"missing": <count>, "stars": [<star ids>]}`` (at most
            `MISSING_SPECTRA_LISTED` ids), or `None` when the library is not
            known or could not be read.
        """
        import logging
        import time

        if self._astrometrics is None:
            return None
        now = time.monotonic()
        if (
            self._spectrum_files is not None
            and now - self._spectrum_files_checked_at < self.SPECTRUM_FILE_CHECK_SECONDS
        ):
            return self._spectrum_files
        try:
            page = self._astrometrics.stars.query(has_spectra=True)
        except Exception:  # a status read must not fail the health answer
            logging.getLogger(__name__).warning("Could not check the spectrum files.", exc_info=True)
            return None
        # The library marks the star as having a spectrum, but its arrays
        # came back empty: the file is missing.
        missing = sorted(star.id for star in page.items if not star.has_spectra)
        self._spectrum_files = {"missing": len(missing), "stars": missing[: self.MISSING_SPECTRA_LISTED]}
        self._spectrum_files_checked_at = now
        return self._spectrum_files


class IndiStatus(BaseModel):
    """Status of the connected INDI hardware driver layer.

    Only the system health report uses it, so it lives here rather than in
    wayfindinglib.
    """

    model_config = ConfigDict(populate_by_name=True)
    status: str = Field(default="UNKNOWN", alias="status")


class SystemHealth(BaseModel):
    """Aggregates health and resource status of the hardware bus and system."""

    model_config = ConfigDict(populate_by_name=True)

    resources: dict[str, Any] = Field(default_factory=dict, alias="resources")
    indi: IndiStatus = Field(default_factory=IndiStatus, alias="indi")


class IntrospectionMethod(BaseModel):
    """Metadata for a callable method exposed to scripting."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., alias="name")
    doc: str = Field(default="", alias="doc")
    args: list[str] = Field(default_factory=list, alias="args")


class IntrospectionEndpoint(BaseModel):
    """Expose a service class and its methods for RPC discovery."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., alias="name")
    type: str = Field(..., alias="type")
    doc: str = Field(default="", alias="doc")
    methods: list[IntrospectionMethod] = Field(default_factory=list, alias="methods")
