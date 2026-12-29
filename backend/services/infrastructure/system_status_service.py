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

    model_config = ConfigDict(extra="forbid")

    active: bool = False
    target_id: str | None = Field(default=None)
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
    tracking_status: str = Field("Unknown")
    connection_status: str = Field("Disconnected")
    temperature: str = "Unknown"
    humidity: str = "Unknown"
    filter: str | None = None
    focuser_position: int = Field(0)
    guiding_history: list[dict[str, Any]] = Field(default_factory=list)
    guiding_rms_total: float | None = Field(None)
    guiding_limit_arcsec: float | None = Field(None)
    guiding_level: str | None = Field(None)
    guiding_state: str | None = Field(None)
    """``"calibrating"``, ``"settling"``, ``"guiding"``, ``"lost"``, or `None`
    when not guiding or not known."""
    alignment_attempts: list[Any] = Field(default_factory=list)
    alignment_active: bool = Field(default=False)
    polar_alignment: dict[str, Any] | None = Field(default=None)
    camera_temperature: str | None = Field(default=None)
    camera_status: str | None = Field(default=None)
    target_name: str | None = Field(default=None)
    frame_copy: FrameCopyPulse | None = Field(default=None)


class ProcessingJobPulse(BaseModel):
    """Lightweight snapshot of a single background processing job."""

    target_id: str
    job_id: str
    status: str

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

    model_config = ConfigDict(extra="forbid")
    status: str = Field(default="UNKNOWN")


class SystemHealth(BaseModel):
    """Aggregates health and resource status of the hardware bus and system."""

    model_config = ConfigDict(extra="forbid")

    resources: dict[str, Any] = Field(default_factory=dict)
    indi: IndiStatus = Field(default_factory=IndiStatus)
