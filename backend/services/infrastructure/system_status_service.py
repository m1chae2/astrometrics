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


class SystemAlert(BaseModel):
    """Something the user must act on, decided by the backend.

    The system state lists the alerts that are raised now, so the desktop app
    and a phone show the same ones.
    """

    id: str
    """New each time the alert is raised, so it is announced once."""
    kind: str
    """What happened: ``guiding_lost`` or ``wrong_filter``."""
    message: str
    since: str
    """When the trouble began, as an ISO 8601 time in UTC."""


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
    guiding_rms_total: float | None = Field(None, alias="guidingRmsTotal")
    guiding_limit_arcsec: float | None = Field(None, alias="guidingLimitArcsec")
    guiding_level: str | None = Field(None, alias="guidingLevel")
    guiding_state: str | None = Field(None, alias="guidingState")
    """``"calibrating"``, ``"settling"``, ``"guiding"``, ``"lost"``, or `None`
    when not guiding or not known."""
    alignment_attempts: list[Any] = Field(default_factory=list, alias="alignmentAttempts")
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

    def __init__(self, astrometrics_service: AstrometricsService) -> None:
        """Keep the services the status is read from.

        Parameters
        ----------
        astrometrics_service : `AstrometricsService`
            The live telescope and processing state.
        """
        self._astrometrics_service = astrometrics_service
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
            guidingRmsTotal=tele.get("guidingRmsTotal"),
            guidingLimitArcsec=tele.get("guidingLimitArcsec"),
            guidingLevel=tele.get("guidingLevel"),
            guidingState=tele.get("guidingState"),
            alignmentAttempts=tele.get("alignmentAttempts", tele.get("alignment_attempts", [])),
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
            string).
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

        return resources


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
