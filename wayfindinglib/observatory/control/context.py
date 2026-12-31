"""Purpose: The state that `Observatory` and its children share.

Description: `ControlContext` holds what every part of `observatory` needs:
the configuration, the `DiskButler` that stores records, the correction
settings, the safety monitor, the shared `Astrometrics` handle, the store
of alignment and guiding records, and the hardware drivers. The drivers
are built on first use, so building a context never touches hardware.

`Observatory` builds one context and hands it to each of its six
children. The children and the task functions under
`wayfindinglib.observatory` read the context; none of them holds
a reference back to `observatory`. Setting a driver on `observatory` (as tests
and the backend do) sets it here, so every child sees the change.

The context also answers the small lookups several children need: the
active equipment, the saved guider and focus models, the delegation
policy, and the observer location.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

from astrometricslib.drivers import VersionedCache
from wayfindinglib.data_access.delegation_policy_reader import get_delegation_policy
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.session.correction_config import CorrectionConfig
from wayfindinglib.observatory.control.camera_warm_up import CameraWarmUp
from wayfindinglib.observatory.control.capture_runs import CaptureRuns
from wayfindinglib.observatory.control.external_alignment import ExternalRecorder, store_external_records
from wayfindinglib.observatory.control.live_guiding import LiveGuidingMonitor
from wayfindinglib.observatory.control.park_watch import ParkWatch
from wayfindinglib.observatory.control.safety_monitor import SafetyMonitor
from wayfindinglib.shared.night_index import TargetFrameMemo
from wayfindinglib.shared.session_memory import SessionMemory

if TYPE_CHECKING:
    from astrometricslib import AppConfiguration, Astrometrics, Camera, GuideScope, Telescope
    from wayfindinglib.drivers.control_record_store import ControlRecordStore
    from wayfindinglib.drivers.indi.diagnostics import IndiDiagnostics
    from wayfindinglib.drivers.indi_worker import IndiWorkerClient
    from wayfindinglib.drivers.interfaces.base_protocol_driver import ProtocolDriver
    from wayfindinglib.drivers.interfaces.camera_driver import CameraDriver
    from wayfindinglib.drivers.interfaces.enclosure_driver import EnclosureDriver
    from wayfindinglib.drivers.interfaces.filter_wheel_driver import FilterWheelDriver
    from wayfindinglib.drivers.interfaces.focuser_driver import FocuserDriver
    from wayfindinglib.drivers.interfaces.guiding_driver import GuidingDriver
    from wayfindinglib.drivers.interfaces.mount_driver import MountDriver
    from wayfindinglib.drivers.interfaces.remote_transfer_driver import RemoteTransferDriver
    from wayfindinglib.drivers.interfaces.switch_driver import SwitchDriver
    from wayfindinglib.drivers.interfaces.weather_driver import WeatherDriver
    from wayfindinglib.drivers.phd2.phd2_client import PHD2Client
    from wayfindinglib.drivers.ssh_port_forward import SshPortForward
    from wayfindinglib.models.equipment_and_site.enclosure import Enclosure
    from wayfindinglib.models.equipment_and_site.focus_model import FocusModel
    from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
    from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
    from wayfindinglib.models.policy.delegation import DelegationPolicy
    from wayfindinglib.models.session.ekos_session import EkosSessionContext
    from wayfindinglib.models.session.guiding_run import GuidingRunSummary
    from wayfindinglib.models.session.telemetry import GuidingSpectrumAnalysis

__all__ = ["ControlChild", "ControlContext", "require_text"]

logger = logging.getLogger(__name__)

PERFORMANCE_CACHE_ENTRIES = 1000
"""How many results of `observatory.performance` are kept. Each night has at
most seven, so this is enough for about 140 nights. A night's results are small
except for its guide samples: about 40 MB for the 47,000 samples of the
library measured on 2026-12-22. Design estimate."""


class MotionStop:
    """Counts the stops, so a centering loop knows of each one after it began.

    A flag would have to be cleared by the next loop, and could then hide a
    stop from the loop it was meant for.
    """

    def __init__(self) -> None:
        """Start with no stop."""
        self.count = 0
        self.by_park = False
        """Whether the last one was a park, which goes on moving the mount."""

    def set(self, *, by_park: bool = False) -> None:
        """Count one stop, or a park, which ends a centering as well.

        Parameters
        ----------
        by_park : `bool`, optional
            Whether it is a park.
        """
        self.by_park = by_park
        self.count += 1

    def is_set(self, since: int) -> bool:
        """Say whether the mount was stopped after some moment.

        Parameters
        ----------
        since : `int`
            The count at that moment.

        Returns
        -------
        is_set : `bool`
            `True` when there was another stop.
        """
        return self.count != since


class ControlContext:
    """Configuration, storage and drivers the groups of `observatory` share.

    Parameters
    ----------
    config : `AppConfiguration`
        The application configuration.
    driver : `Any`, optional
        The INDI session (`IndiInterface` or `SimulatorIndiInterface`).
        Built on first use when omitted.
    butler : `DiskButler`, optional
        Stores the wayfinding records. Built over `config` when omitted.
    correction_config : `CorrectionConfig`, optional
        Limits and gains for the computed corrections.
    astrometrics : `Astrometrics`, optional
        The science library handle shared with the rest of the
        `Wayfinder`. Built over `config` on first use when omitted.
    simulated : `bool`, optional
        Build the simulated INDI session instead of the real one. When
        omitted, the simulator is used if ``ASTROMETRICS_TESTING`` is set.
    separate_process : `bool`, optional
        Run the INDI session in a process of its own (see
        `wayfindinglib.drivers.indi_worker`). `False` by default.
    open_port_forwards : `bool`, optional
        Allow this context to open live SSH port forwards, such as the one
        to PHD2 on the observatory computer. `False` by default: each
        process would otherwise open its own SSH connection, and the
        backend is the one process that should hold live links.
    """

    def __init__(
        self,
        config: AppConfiguration,
        driver: Any | None = None,
        butler: DiskButler | None = None,
        correction_config: CorrectionConfig | None = None,
        astrometrics: Astrometrics | None = None,
        simulated: bool | None = None,
        separate_process: bool = False,
        open_port_forwards: bool = False,
    ) -> None:
        """Store the shared inputs. No driver is built yet."""
        self.config = config
        self.butler = butler or DiskButler(app_config=config)
        self.correction_config = correction_config or CorrectionConfig()
        self.safety_monitor = SafetyMonitor()
        self.live_guiding = LiveGuidingMonitor()
        self.capture_runs = CaptureRuns()
        self.camera_warm_up = CameraWarmUp()
        """The warm-up of the camera this app has going, if any."""
        self.night_session = SessionMemory()
        logs = getattr(config, "get_logs_db_path", None)
        if logs is not None:
            self.night_session.progress.keep_setup_times(logs())
        """What was last seen of the night the telescope runs itself."""
        self.add_to_tonight: Callable[..., ObservationSchedule] | None = None
        """Puts an observation on tonight's schedule; set by `Wayfinder`,
        which holds the planner."""
        self.planned_night: Callable[[str], ObservationSchedule] | None = None
        """Gives a night's schedule with its forecast, as the apps read it;
        set by `Wayfinder`, which holds the planner."""
        self.read_session: Callable[[], Any] | None = None
        """Reads the night the telescope runs; set by `Observatory`."""
        self.temperature_change: Callable[[], float | None] | None = None
        """How far the focuser temperature moved since the last focus; set by
        `Observatory`."""
        self._astrometrics = astrometrics
        self._records: ControlRecordStore | None = None
        self._driver = driver
        self._simulated = simulated
        self._separate_process = separate_process
        self._open_port_forwards = open_port_forwards
        self._worker_client: IndiWorkerClient | None = None
        # Builds the INDI session once, even when callers on several
        # threads ask for it at the same moment (two would mean two
        # worker processes).
        self._driver_lock = threading.Lock()
        self._mount_driver: MountDriver | None = None
        self._focuser_driver: FocuserDriver | None = None
        self._filter_wheel_driver: FilterWheelDriver | None = None
        self._camera_driver: CameraDriver | None = None
        self._guide_camera_driver: CameraDriver | None = None
        self._enclosure_driver: EnclosureDriver | None = None
        self._switch_driver: SwitchDriver | None = None
        self._weather_driver: WeatherDriver | None = None
        self._remote_transfer_driver: RemoteTransferDriver | None = None
        # The (driver name, host, pictures path) the cached remote transfer
        # driver was built from. `None` when no driver is cached or when one
        # was set by hand, which is never replaced.
        self._remote_transfer_settings: tuple[str, str, str] | None = None
        # Builds or replaces the remote transfer driver, one thread at a time.
        # Never held while taking `_guiding_driver_lock`. Building the guiding
        # driver holds `_guiding_driver_lock` and asks for this driver, so
        # that path uses `_current_remote_transfer_driver`, which takes this
        # lock but never takes `_guiding_driver_lock`. Only the public
        # `remote_transfer_driver` getter drops the forward, and it does so
        # after releasing this lock.
        self._remote_transfer_lock = threading.Lock()
        self._guiding_driver: GuidingDriver | None = None
        self._phd2_port_forward: SshPortForward | None = None
        # Builds the guiding driver once, even when callers on several
        # threads ask for it at the same moment.
        self._guiding_driver_lock = threading.Lock()
        self.review_cache = VersionedCache()
        """Slow reads of the recorded nights, kept until their data changes."""
        self.performance_cache = VersionedCache(maximum_entries=PERFORMANCE_CACHE_ENTRIES)
        """What `observatory.performance` worked out for each night, kept until
        the night's data change. It holds every night, so it is a cache of its
        own."""
        self.night_frame_memo = TargetFrameMemo()
        """Each target's frames in their nights, for `NightIndex`."""
        self._indi_diagnostics: IndiDiagnostics | None = None
        self.motion_stop = MotionStop()
        """Counts the calls of `observatory.mount.stop`, which end a centering
        loop that began before them."""
        self.mount_commands = 0
        """How many commands this app gave the mount."""
        self.own_alignment: tuple[float, float] | None = None
        """When the last centering that this app asked Ekos for began and
        ended, in seconds since 1970. Its end is infinite while it runs."""
        self.park_watch = ParkWatch()
        """Follows the last park until the mount stands at its position."""
        self.external_recorder = ExternalRecorder(lambda: store_external_records(self))
        """Stores, on its own thread, what other programs did to the mount."""

    @property
    def is_simulated(self) -> bool:
        """Whether the built-in test telescope stands in for the real one."""
        if self._simulated is not None:
            return self._simulated
        return bool(os.getenv("ASTROMETRICS_TESTING"))

    # -- Shared handles --------------------------------------------------

    @property
    def astrometrics(self) -> Astrometrics:
        """The shared `Astrometrics` handle, built on first use if not given.

        Returns
        -------
        astrometrics : `astrometricslib.Astrometrics`
            The science library handle.
        """
        if self._astrometrics is None:
            from astrometricslib import Astrometrics

            self._astrometrics = Astrometrics(self.config)
        return self._astrometrics

    @property
    def records(self) -> ControlRecordStore:
        """The store of alignment attempts, guiding samples and polar runs.

        Built on first use, in the butler's ``wayfinding.db``, so a test
        configuration is never asked for a library folder unless a method
        needs the records.

        Returns
        -------
        records : `ControlRecordStore`
            The shared record store.
        """
        if self._records is None:
            self._records = self.butler.control_records
        return self._records

    @records.setter
    def records(self, records: ControlRecordStore) -> None:
        """Set the record store (tests use this to inject one)."""
        self._records = records

    # -- Drivers ---------------------------------------------------------

    @property
    def driver(self) -> Any:
        """The INDI session that every INDI device driver wraps.

        Returns
        -------
        driver : `IndiInterface`, `SimulatorIndiInterface` or `IndiWorkerProxy`
            The simulator when it was asked for (or ``ASTROMETRICS_TESTING``
            is set), otherwise the real INDI client. With
            ``separate_process`` it is a proxy to a process that holds
            the simulator or the real client.
        """
        with self._driver_lock:
            if self._driver is None:
                simulated = (
                    self._simulated
                    if self._simulated is not None
                    else bool(os.getenv("ASTROMETRICS_TESTING"))
                )
                if self._separate_process:
                    from wayfindinglib.drivers.indi_worker import IndiWorkerClient, IndiWorkerProxy

                    self._worker_client = IndiWorkerClient(
                        testing=simulated, on_external_record=self.external_recorder.note
                    )
                    self._driver = IndiWorkerProxy(self._worker_client)
                elif simulated:
                    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

                    self._driver = SimulatorIndiInterface(config=self.config)
                else:
                    from wayfindinglib.drivers.indi_interface import IndiInterface

                    self._driver = IndiInterface(config=self.config)
                if self._worker_client is None:
                    self._driver.on_external_record = self.external_recorder.note
                # A new session has to know the mode before it is used.
                self._tell_mount_authority(self._driver)
            return self._driver

    def hand_down_mount_authority(self) -> None:
        """Tell the INDI session what this app may command.

        The session is where every write goes out, and its motion watch stops
        the mount by itself, so it has to know. Called when the policy
        changes. A session that was not built yet is told when it is built.
        """
        with self._driver_lock:
            driver = self._driver
        self._tell_mount_authority(driver)

    def _tell_mount_authority(self, driver: Any) -> None:
        """Tell one session what this app may command.

        Parameters
        ----------
        driver : `Any`
            The session, or `None`. One that cannot be told is left alone.
        """
        hand_down = getattr(driver, "set_commands_allowed", None)
        if hand_down is None:
            return
        from astrometricslib.exceptions import StorageError
        from wayfindinglib.models.policy.delegation import ObservatoryCapability

        try:
            policy = self.delegation_policy()
            mount = policy.is_authoritative(ObservatoryCapability.MOUNT_CONTROL)
            any_device = any(map(policy.is_authoritative, ObservatoryCapability))
        except (StorageError, sqlite3.Error) as error:
            # A read of the devices still works; it is treated as monitor mode.
            logger.info("The delegation policy could not be read, so nothing is commanded: %s", error)
            mount = any_device = False
        hand_down(mount, any_device)

    @driver.setter
    def driver(self, driver: Any) -> None:
        """Set the INDI session."""
        self._driver = driver

    @property
    def mount_driver(self) -> MountDriver:
        """The mount driver for the active telescope's `mount_protocol`.

        Returns
        -------
        mount_driver : `MountDriver`
            The active mount driver.
        """
        if self._mount_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_mount_driver_registry

            telescope = self.active_telescope()
            protocol = telescope.mount_protocol if telescope else "indi"
            self._mount_driver = self._build_protocol_driver(build_mount_driver_registry(), protocol)
        return self._mount_driver

    @mount_driver.setter
    def mount_driver(self, mount_driver: MountDriver) -> None:
        """Set the mount driver."""
        self._mount_driver = mount_driver

    @property
    def focuser_driver(self) -> FocuserDriver:
        """The focuser driver for the active telescope's `focuser_protocol`.

        Returns
        -------
        focuser_driver : `FocuserDriver`
            The active focuser driver.
        """
        if self._focuser_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_focuser_driver_registry

            telescope = self.active_telescope()
            protocol = telescope.focuser_protocol if telescope else "indi"
            self._focuser_driver = self._build_protocol_driver(build_focuser_driver_registry(), protocol)
        return self._focuser_driver

    @focuser_driver.setter
    def focuser_driver(self, focuser_driver: FocuserDriver) -> None:
        """Set the focuser driver."""
        self._focuser_driver = focuser_driver

    @property
    def filter_wheel_driver(self) -> FilterWheelDriver:
        """The filter wheel driver for the active telescope's protocol.

        Returns
        -------
        filter_wheel_driver : `FilterWheelDriver`
            The active filter wheel driver.
        """
        if self._filter_wheel_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_filter_wheel_driver_registry

            telescope = self.active_telescope()
            protocol = telescope.filter_wheel_protocol if telescope else "indi"
            self._filter_wheel_driver = self._build_protocol_driver(
                build_filter_wheel_driver_registry(), protocol
            )
        return self._filter_wheel_driver

    @filter_wheel_driver.setter
    def filter_wheel_driver(self, filter_wheel_driver: FilterWheelDriver) -> None:
        """Set the filter wheel driver."""
        self._filter_wheel_driver = filter_wheel_driver

    @property
    def camera_driver(self) -> CameraDriver:
        """The main camera driver for the active camera's `protocol`.

        Returns
        -------
        camera_driver : `CameraDriver`
            The active main camera driver (``role="main"``).
        """
        if self._camera_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_camera_driver_registry

            camera = self.active_camera()
            protocol = camera.protocol if camera else "indi"
            self._camera_driver = self._build_protocol_driver(
                build_camera_driver_registry(), protocol, role="main"
            )
        return self._camera_driver

    @camera_driver.setter
    def camera_driver(self, camera_driver: CameraDriver) -> None:
        """Set the main camera driver."""
        self._camera_driver = camera_driver

    @property
    def guide_camera_driver(self) -> CameraDriver:
        """The guide camera driver.

        Always INDI today: the guide camera has no catalog entry that
        could name another protocol.

        Returns
        -------
        guide_camera_driver : `CameraDriver`
            The active guide camera driver (``role="guide"``).
        """
        if self._guide_camera_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_camera_driver_registry

            self._guide_camera_driver = self._build_protocol_driver(
                build_camera_driver_registry(), "indi", role="guide"
            )
        return self._guide_camera_driver

    @guide_camera_driver.setter
    def guide_camera_driver(self, guide_camera_driver: CameraDriver) -> None:
        """Set the guide camera driver."""
        self._guide_camera_driver = guide_camera_driver

    @property
    def enclosure_driver(self) -> EnclosureDriver:
        """The enclosure driver for the configured enclosure's `protocol`.

        Returns
        -------
        enclosure_driver : `EnclosureDriver`
            The active enclosure driver.
        """
        if self._enclosure_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_enclosure_driver_registry

            enclosure = self.active_enclosure()
            protocol = enclosure.protocol if enclosure else "indi"
            self._enclosure_driver = self._build_protocol_driver(build_enclosure_driver_registry(), protocol)
        return self._enclosure_driver

    @enclosure_driver.setter
    def enclosure_driver(self, enclosure_driver: EnclosureDriver) -> None:
        """Set the enclosure driver."""
        self._enclosure_driver = enclosure_driver

    @property
    def switch_driver(self) -> SwitchDriver:
        """The power switch driver. Always INDI today.

        Returns
        -------
        switch_driver : `SwitchDriver`
            The active power switch driver.
        """
        if self._switch_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_switch_driver_registry

            self._switch_driver = self._build_protocol_driver(build_switch_driver_registry(), "indi")
        return self._switch_driver

    @switch_driver.setter
    def switch_driver(self, switch_driver: SwitchDriver) -> None:
        """Set the power switch driver."""
        self._switch_driver = switch_driver

    @property
    def weather_driver(self) -> WeatherDriver:
        """The weather sensor driver. Always INDI today.

        Returns
        -------
        weather_driver : `WeatherDriver`
            The active weather sensor driver.
        """
        if self._weather_driver is None:
            from wayfindinglib.drivers.interfaces.registry import build_weather_driver_registry

            self._weather_driver = self._build_protocol_driver(build_weather_driver_registry(), "indi")
        return self._weather_driver

    @weather_driver.setter
    def weather_driver(self, weather_driver: WeatherDriver) -> None:
        """Set the weather sensor driver."""
        self._weather_driver = weather_driver

    @property
    def remote_transfer_driver(self) -> RemoteTransferDriver:
        """The driver that copies files from the observatory computer.

        Chosen by `AppConfiguration.get_remote_transfer_driver_name`
        (``"stellarmate"`` by default). File transfer is not part of INDI,
        so this choice is separate from the device protocols. The driver
        is cached, but each access compares the configured driver name,
        host and pictures folder with the ones it was built from. If any
        changed, a new driver replaces it, so a settings change takes effect
        without a restart. A changed host also stops the PHD2 port forward
        built from the old one; a changed pictures folder does not. A driver
        set by hand is never replaced.

        Returns
        -------
        remote_transfer_driver : `RemoteTransferDriver`
            The active remote transfer driver.

        Notes
        -----
        Only ``"stellarmate"`` has construction code today; any other
        configured driver name raises `NotImplementedError`.
        """
        driver, host_changed = self._current_remote_transfer_driver()
        if host_changed:
            self._drop_phd2_port_forward()
        return driver

    def _current_remote_transfer_driver(self) -> tuple[RemoteTransferDriver, bool]:
        """Return the remote transfer driver, rebuilding it on a change.

        This never touches the PHD2 forward or `_guiding_driver_lock`, so
        code that already holds that lock (building the guiding driver) can
        call it without a deadlock.

        Returns
        -------
        driver : `RemoteTransferDriver`
            The active driver.
        host_changed : `bool`
            `True` when this call replaced a driver built for another host.
            Only then is a PHD2 forward built for the old host out of date.
            A changed pictures folder alone does not make it so.

        Raises
        ------
        NotImplementedError
            If the configured driver has no construction code yet.
        """
        driver_name = self.config.get_remote_transfer_driver_name()
        host = self.config.get_telescope_hostname()
        pictures_path = self.config.get_remote_pictures_path()
        settings = (driver_name, host, pictures_path)
        host_changed = False
        with self._remote_transfer_lock:
            cached_settings = self._remote_transfer_settings
            hand_set = self._remote_transfer_driver is not None and cached_settings is None
            if self._remote_transfer_driver is not None and (hand_set or cached_settings == settings):
                return self._remote_transfer_driver, False
            from wayfindinglib.drivers.interfaces.registry import build_remote_transfer_driver_registry

            driver_class = cast(
                "Callable[..., RemoteTransferDriver]", build_remote_transfer_driver_registry()[driver_name]
            )
            if driver_name != "stellarmate":
                raise NotImplementedError(
                    f"No constructor wiring yet for remote transfer driver '{driver_name}'"
                )
            if cached_settings is not None:
                host_changed = cached_settings[1] != host
                logger.info(
                    "Remote transfer settings changed (%s -> %s); building a new driver",
                    cached_settings[1],
                    host,
                )
            self._remote_transfer_driver = driver_class(host_alias=host, remote_pictures_path=pictures_path)
            self._remote_transfer_settings = settings
            return self._remote_transfer_driver, host_changed

    def _drop_phd2_port_forward(self) -> None:
        """Stop the PHD2 SSH port forward and the guiding driver that uses it.

        Called when the observatory host changed. The forward was built for
        the old host, and the guiding driver's PHD2 client points at it, so
        both go. The next use of `guiding_driver` builds them again for the
        new host. Does nothing when no forward was started.
        """
        with self._guiding_driver_lock:
            port_forward, self._phd2_port_forward = self._phd2_port_forward, None
            if port_forward is None:
                return
            guiding_driver, self._guiding_driver = self._guiding_driver, None
        port_forward.stop()
        if guiding_driver is not None:
            guiding_driver.close()

    @remote_transfer_driver.setter
    def remote_transfer_driver(self, remote_transfer_driver: RemoteTransferDriver) -> None:
        """Set the remote transfer driver, which is then kept as given."""
        with self._remote_transfer_lock:
            self._remote_transfer_driver = remote_transfer_driver
            self._remote_transfer_settings = None

    @property
    def has_guiding_driver(self) -> bool:
        """Whether the guiding driver, which connects to a guider, is built."""
        return self._guiding_driver is not None

    @property
    def guiding_driver(self) -> GuidingDriver:
        """The guiding driver for the active telescope's `guiding_protocol`.

        ``"phd2"`` reads PHD2's guide steps (and the mount's pulses when
        PHD2 is quiet), ``"internal"`` reads the pulses KStars/Ekos sends
        the mount, and ``"simulator"`` reads a simulated mount's.
        ``"phd2"`` when no telescope is active. Built on first use, once,
        by `_build_guiding_driver`, which raises `ConfigurationError` for a
        protocol with no guiding driver.

        Note: a changed observatory host rebuilds it (see
        `remote_transfer_driver`), but a changed ``phd2_location`` does not;
        that takes a restart.

        Returns
        -------
        guiding_driver : `GuidingDriver`
            The active guiding driver.
        """
        if self._guiding_driver is not None:
            return self._guiding_driver
        with self._guiding_driver_lock:
            if self._guiding_driver is None:
                self._guiding_driver = self._build_guiding_driver()
        return self._guiding_driver

    def phd2_client(self) -> PHD2Client | None:
        """Give the client of the PHD2 that guides.

        Returns
        -------
        client : `PHD2Client` or `None`
            The guiding driver's own client, so that no second connection to
            the telescope computer is made. `None` with another guider.
        """
        from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver

        driver = self.guiding_driver
        return driver._phd2._client if isinstance(driver, Phd2GuidingDriver) else None

    def _build_guiding_driver(self) -> GuidingDriver:
        """Build the guiding driver the active telescope's protocol names.

        Returns
        -------
        guiding_driver : `GuidingDriver`
            The new driver.

        Raises
        ------
        ConfigurationError
            If the protocol has no guiding driver.
        """
        from astrometricslib.exceptions import ConfigurationError
        from wayfindinglib.drivers.indi.guiding_driver import IndiGuidingDriver
        from wayfindinglib.drivers.interfaces.registry import build_guiding_driver_registry

        telescope = self.active_telescope()
        protocol = telescope.guiding_protocol if telescope else "phd2"
        registry = cast("dict[str, Callable[..., GuidingDriver]]", build_guiding_driver_registry())
        if protocol not in registry:
            raise ConfigurationError(
                f"No guiding driver for guiding_protocol '{protocol}'. Choose from {sorted(registry)}."
            )
        pulses = IndiGuidingDriver(session=self.driver)
        if protocol == "internal":
            return pulses
        if protocol == "phd2":
            from wayfindinglib.drivers.phd2.phd2_guiding_service import PHD2GuidingService

            service = PHD2GuidingService(
                self._build_phd2_client(),
                on_sample=self.external_recorder.note,
                pixel_scale=self.guider_plate_scale_arcsec_per_px,
            )
            return registry[protocol](service, fallback=pulses)
        return registry[protocol](fallback=pulses)

    def _build_phd2_client(self) -> PHD2Client:
        """Build the PHD2 client for where PHD2 runs.

        When PHD2 runs on the observatory computer its event server accepts
        only local connections, so this starts an SSH port forward (once)
        and points the client at the forwarded local port, but only when
        the context was built with ``open_port_forwards``. Without it the
        client uses ``localhost:4400`` (it warns once, and guiding falls
        back to the mount's guide pulses). When PHD2 runs here, the client
        uses ``localhost`` and the configured ``phd2_port`` (4400 unless the
        setting says otherwise), so a stand-in PHD2 can listen on another port.

        Returns
        -------
        client : `PHD2Client`
            The new client.
        """
        from wayfindinglib.drivers.phd2.phd2_client import PHD2Client

        if self.config.get_phd2_location() != "observatory":
            return PHD2Client(port=self.config.get_phd2_remote_port())
        if not self._open_port_forwards:
            logger.info("PHD2 is on the observatory computer; the SSH tunnel is left to the backend")
            return PHD2Client()
        from wayfindinglib.drivers.ssh_port_forward import SshPortForward

        remote_port = self.config.get_phd2_remote_port()
        # Not the public getter: that one may stop the forward, and this code
        # already holds `_guiding_driver_lock`, which that stop would need.
        remote_transfer_driver, _ = self._current_remote_transfer_driver()
        if self._phd2_port_forward is not None:
            self._phd2_port_forward.stop()
        port_forward = SshPortForward(
            lambda local_port: remote_transfer_driver.port_forward_command(local_port, remote_port)
        )
        port_forward.start()
        self._phd2_port_forward = port_forward
        return PHD2Client(host="127.0.0.1", port=port_forward.local_port)

    @guiding_driver.setter
    def guiding_driver(self, guiding_driver: GuidingDriver) -> None:
        """Set the guiding driver."""
        self._guiding_driver = guiding_driver

    def close(self) -> None:
        """Stop the background work of the drivers built so far, for good.

        Builds nothing: a driver that was never asked for has nothing
        running. This includes the INDI worker process or the connection
        this process holds itself, and a capture or a
        run of a schedule. Safe to call more than once.
        """
        self.capture_runs.request_stop()
        # The driver's ramp goes on by itself; only the following of it ends.
        self.camera_warm_up.close()
        self.external_recorder.close()
        with self._guiding_driver_lock:
            guiding_driver = self._guiding_driver
            port_forward, self._phd2_port_forward = self._phd2_port_forward, None
        if guiding_driver is not None:
            guiding_driver.close()
        if port_forward is not None:
            port_forward.stop()
        with self._driver_lock:
            worker_client = self._worker_client
            self._worker_client = None
            driver = self._driver
        if worker_client is not None:
            worker_client.stop()
        elif not self._separate_process and hasattr(driver, "close_session"):
            driver.close_session()

    @property
    def indi_diagnostics(self) -> IndiDiagnostics | None:
        """Raw INDI device and property inspection, or `None` off INDI.

        Returns
        -------
        indi_diagnostics : `IndiDiagnostics` or `None`
            Inspection over the shared session, or `None` when the active
            mount protocol is not ``"indi"``.
        """
        telescope = self.active_telescope()
        protocol = telescope.mount_protocol if telescope else "indi"
        if protocol != "indi":
            return None
        if self._indi_diagnostics is None:
            from wayfindinglib.drivers.indi.diagnostics import IndiDiagnostics

            self._indi_diagnostics = IndiDiagnostics(session=self.driver)
        return self._indi_diagnostics

    def _build_protocol_driver(
        self, registry: dict[str, type], protocol: str, **extra_kwargs: Any
    ) -> ProtocolDriver:
        """Build the driver for `protocol` from `registry`.

        Only ``"indi"`` has construction code today: it wraps the shared
        `driver` session. Another protocol adds its own branch here,
        because it needs different arguments (for example a network
        address instead of a session).

        Parameters
        ----------
        registry : `dict` [`str`, `type`]
            Protocol name to driver class.
        protocol : `str`
            The protocol to build.
        **extra_kwargs : `Any`
            Device-specific constructor arguments, such as a camera's
            ``role``.

        Returns
        -------
        driver : `ProtocolDriver`
            The new driver.

        Raises
        ------
        NotImplementedError
            If `protocol` has no construction code yet.
        """
        driver_class = registry[protocol]
        if protocol == "indi":
            return driver_class(session=self.driver, **extra_kwargs)
        raise NotImplementedError(f"No constructor wiring yet for protocol '{protocol}'")

    # -- Active equipment and saved models -------------------------------

    def active_telescope(self) -> Telescope | None:
        """Return the active telescope, or `None` if none is selected.

        Returns
        -------
        telescope : `Telescope` or `None`
            The active telescope.
        """
        return get_equipment_catalog(self.config).active_telescope()

    def active_camera(self) -> Camera | None:
        """Return the active main camera, or `None` if none is selected.

        Returns
        -------
        camera : `Camera` or `None`
            The active main camera.
        """
        return get_equipment_catalog(self.config).active_camera()

    def active_guide_scope(self) -> GuideScope | None:
        """Return the active guide scope, or `None` if none is configured.

        Returns
        -------
        guide_scope : `GuideScope` or `None`
            The active guide scope.
        """
        return get_equipment_catalog(self.config).active_guide_scope()

    def active_guide_camera(self) -> Camera | None:
        """Return the active guide camera, or `None` if the main camera guides.

        Returns
        -------
        guide_camera : `Camera` or `None`
            The camera that sees the guide star.
        """
        return get_equipment_catalog(self.config).active_guide_camera()

    def active_enclosure(self) -> Enclosure | None:
        """Return the configured enclosure, or `None` if none is recorded.

        Returns
        -------
        enclosure : `Enclosure` or `None`
            The first recorded enclosure.
        """
        enclosures = self.butler.get_all("enclosure")
        return enclosures[0] if enclosures else None

    def guider_plate_scale_arcsec_per_px(self) -> float | None:
        """Return the guide camera's plate scale.

        Uses the guide scope's focal length and the guide camera's pixel
        size when those are configured, and the main telescope and camera
        otherwise.

        Returns
        -------
        plate_scale : `float` or `None`
            Arcseconds per pixel, or `None` if no telescope and camera are
            both active.
        """
        telescope = self.active_telescope()
        camera = self.active_camera()
        if telescope is None or camera is None:
            return None
        from astrometricslib import ObservatoryConfiguration

        configuration = ObservatoryConfiguration(telescope=telescope, camera=camera)
        return configuration.guider_plate_scale_arcsec_per_px(
            self.active_guide_scope(), self.active_guide_camera()
        )

    def active_guider_calibration(self) -> GuiderCalibration | None:
        """Return the saved guider calibration for the active equipment.

        Returns
        -------
        calibration : `GuiderCalibration` or `None`
            The calibration for the active telescope and camera, or `None`.
        """
        telescope = self.active_telescope()
        camera = self.active_camera()
        if telescope is None or camera is None:
            return None
        for calibration in self.butler.get_all("guider_calibration"):
            if calibration.telescope_id == telescope.id and calibration.camera_id == camera.id:
                return calibration
        return None

    def active_focus_model(self) -> FocusModel | None:
        """Return the saved focus model for the active equipment.

        Returns
        -------
        focus_model : `FocusModel` or `None`
            The focus model for the active telescope and camera, or `None`.
        """
        telescope = self.active_telescope()
        camera = self.active_camera()
        if telescope is None or camera is None:
            return None
        for focus_model in self.butler.get_all("focus_model"):
            if focus_model.telescope_id == telescope.id and focus_model.camera_id == camera.id:
                return focus_model
        return None

    def active_guiding_spectrum_analysis(self) -> GuidingSpectrumAnalysis | None:
        """Return the saved periodic error model of the active mount.

        Returns
        -------
        analysis : `GuidingSpectrumAnalysis` or `None`
            The latest saved analysis for the active telescope, or `None`.
        """
        telescope = self.active_telescope()
        if telescope is None:
            return None
        return self.butler.get("guiding_spectrum_analysis", {"id": telescope.id})

    def delegation_policy(self) -> DelegationPolicy:
        """Return the saved delegation policy.

        Returns
        -------
        policy : `DelegationPolicy`
            Which capabilities this app may command.
        """
        return get_delegation_policy(self.butler)

    def observer_location(self) -> dict[str, float] | None:
        """Return the observatory's latitude, longitude and elevation.

        Asks the mount first, then the configuration.

        Returns
        -------
        location : `dict` [`str`, `float`] or `None`
            ``latitude``, ``longitude`` and ``elevation``, or `None` if
            neither source gives one.
        """
        from wayfindinglib.observatory.control import hardware_operations

        return hardware_operations.observer_location(self)

    def observer_latitude_deg(self) -> float:
        """Return the observer latitude.

        Returns
        -------
        latitude_deg : `float`
            Latitude in degrees.

        Notes
        -----
        Raises `ConfigurationError` if neither the mount nor the
        configuration gives a site.
        """
        return self._required_location()["latitude"]

    def observer_longitude_deg(self) -> float:
        """Return the observer longitude.

        Returns
        -------
        longitude_deg : `float`
            Longitude in degrees, east positive.

        Notes
        -----
        Raises `ConfigurationError` if neither the mount nor the
        configuration gives a site.
        """
        return self._required_location()["longitude"]

    def _required_location(self) -> dict[str, float]:
        """Return the observer location, or refuse when there is none.

        Returns
        -------
        location : `dict` [`str`, `float`]
            As `observer_location` gives it.

        Raises
        ------
        ConfigurationError
            If neither the mount nor the configuration gives a site.
        """
        location = self.observer_location()
        if not location:
            from astrometricslib.exceptions import ConfigurationError
            from wayfindinglib.data_access.site_profile_reader import SITE_NOT_SET

            raise ConfigurationError(SITE_NOT_SET)
        return location

    def ekos_log_directory(self) -> str:
        """Return the local folder that holds downloaded Ekos logs.

        Returns
        -------
        directory : `str`
            ``ekos_logs`` inside the wayfinding library's data folder.
        """
        return str(self.butler.library_path / "ekos_logs")

    # -- Record writes shared by several children and tasks --------------

    def save_guiding_spectrum_analysis(self, analysis: GuidingSpectrumAnalysis) -> None:
        """Save `analysis` as the active mount's periodic error model.

        Periodic error and backlash belong to the mount, so the record is
        keyed by the active telescope and replaced on every refit.

        Parameters
        ----------
        analysis : `GuidingSpectrumAnalysis`
            The fitted model.
        """
        telescope = self.active_telescope()
        analysis_id = telescope.id if telescope else "default"
        telescope_id = telescope.id if telescope else ""
        saved = analysis.model_copy(update={"id": analysis_id, "telescope_id": telescope_id})
        self.butler.put(saved, "guiding_spectrum_analysis", {"id": analysis_id})

    def save_ekos_session_context(self, context: EkosSessionContext) -> None:
        """Save one Ekos session record, replacing an earlier read of it.

        Every log sync reads every log again. A record that is stored already
        is not written, so nothing is worked out again because of it.

        Parameters
        ----------
        context : `EkosSessionContext`
            The session record, keyed by its analyze file's name.
        """
        if self.butler.get("ekos_session_context", {"id": context.id}) != context:
            self.butler.put(context, "ekos_session_context", {"id": context.id})

    def save_guiding_run(self, run: GuidingRunSummary) -> None:
        """Save one guiding run, replacing an earlier read of the same run.

        A run that is stored already is not written, as for
        `save_ekos_session_context`.

        Parameters
        ----------
        run : `GuidingRunSummary`
            The run, keyed by its guide log's name and its place in it.
        """
        if self.butler.get("guiding_run", {"id": run.id}) != run:
            self.butler.put(run, "guiding_run", {"id": run.id})


def require_text(**texts: str) -> None:
    """Refuse a record whose required text is empty.

    Parameters
    ----------
    **texts : `str`
        Argument name and value pairs to check.

    Raises
    ------
    InvalidArgumentError
        If a value is empty or only spaces.
    """
    from astrometricslib.exceptions import InvalidArgumentError

    for name, value in texts.items():
        if not value.strip():
            raise InvalidArgumentError(f"{name} must not be empty.")


class ControlChild:
    """Base of the `observatory` children: each holds the shared context.

    Parameters
    ----------
    context : `ControlContext`
        The state shared by `observatory` and all its children.
    """

    def __init__(self, context: ControlContext) -> None:
        """Keep the shared context, and no reference to `observatory`."""
        self._context = context
