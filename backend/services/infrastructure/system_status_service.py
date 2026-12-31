"""Lightweight system status models and aggregation service.

Provides a low-cost "pulse" of telescope and processing state for
frequent UI polling, plus richer health/introspection models used by
the maintenance and scripting endpoints.
"""

from typing import TYPE_CHECKING, Any, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from backend.rpc_answers import TelescopeStatus
from backend.services.observatory.session_rules import SessionState
from backend.services.processing.job_history_service import AppJob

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
    """What happened: ``guiding_lost``, ``wrong_filter``, ``device_lost``,
    ``guider_warning`` or ``telescope_warning``."""
    message: str
    since: str
    """When the trouble began, as an ISO 8601 time in UTC."""


class LibraryClaimStatus(TypedDict):
    """Who may write the library: this backend, or another program."""

    read_only: bool
    """Another program holds the library, so this backend can only read."""
    holder_process_id: int | None
    holder_command: str


class SystemState(TypedDict):
    """What the ``system_state_update`` event carries, always whole."""

    telescope: TelescopeStatus
    processing: list[AppJob]
    """The jobs that run now."""
    health: dict[str, Any]
    library: LibraryClaimStatus
    alerts: list[SystemAlert] | None
    """What the user must act on now. `None` until the telescope was read."""
    session: SessionState | None
    """The observing session. `None` until it was read."""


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
