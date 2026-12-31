"""Purpose: `Observatory`, the telescope and everything around it.

Description: `Wayfinder.observatory` is an `Observatory`. `get_status` says
what is happening now. `run` takes the observations of a night; `pause`,
`skip` and `stop` hold, move on or end it. Seven groups, built once with it,
do the rest, each on one topic:

- `mount`: pointing and tracking;
- `imaging`: the main camera, filter wheel and focuser;
- `guiding`: the guide camera and guiding;
- `safety`: who is allowed to command;
- `equipment`: the device connections and the equipment's settings;
- `remote`: the observatory computer's files and logs;
- `performance`: how the equipment did on past nights, and its usual limits.

The groups share one `ControlContext` (configuration, storage and
drivers) and hold no reference back to the `Observatory`. The driver
properties stay here, private, as the place where tests put in their own
drivers. Setting one updates the shared context, so every group sees it.
Callers never import `wayfindinglib.observation` or
`wayfindinglib.observatory` directly.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import TYPE_CHECKING, Any, Literal

from astrometricslib.jobs import background_job
from wayfindinglib.api.observatory.equipment import EquipmentControl
from wayfindinglib.api.observatory.guiding import GuidingControl
from wayfindinglib.api.observatory.imaging import ImagingControl
from wayfindinglib.api.observatory.mount import MountControl
from wayfindinglib.api.observatory.performance import EquipmentPerformance
from wayfindinglib.api.observatory.remote import RemoteControl
from wayfindinglib.api.observatory.safety import SafetyControl
from wayfindinglib.models.control_status import ObservatoryStatus

# The backend reads the type hints of `run` to turn a script's JSON into these
# models, so they are imported at run time.
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.observatory.control.context import ControlContext

if TYPE_CHECKING:
    from astrometricslib import AppConfiguration, Astrometrics, FrameRecord
    from wayfindinglib.drivers.butler import DiskButler
    from wayfindinglib.drivers.interfaces.camera_driver import CameraDriver
    from wayfindinglib.drivers.interfaces.enclosure_driver import EnclosureDriver
    from wayfindinglib.drivers.interfaces.filter_wheel_driver import FilterWheelDriver
    from wayfindinglib.drivers.interfaces.focuser_driver import FocuserDriver
    from wayfindinglib.drivers.interfaces.guiding_driver import GuidingDriver
    from wayfindinglib.drivers.interfaces.mount_driver import MountDriver
    from wayfindinglib.drivers.interfaces.remote_transfer_driver import RemoteTransferDriver
    from wayfindinglib.drivers.interfaces.switch_driver import SwitchDriver
    from wayfindinglib.drivers.interfaces.weather_driver import WeatherDriver
    from wayfindinglib.models.session.correction_config import CorrectionConfig
    from wayfindinglib.models.session.equipment_performance import ObservationPerformance

__all__ = ["Observatory"]


class Observatory:
    """Read the observatory's status, run a night and command the devices.

    Parameters
    ----------
    config : `AppConfiguration`, optional
        The application configuration. Loaded when omitted.
    driver : `Any`, optional
        The INDI session. Built on first use when omitted.
    butler : `DiskButler`, optional
        Stores the wayfinding records. Built over `config` when omitted.
    correction_config : `CorrectionConfig`, optional
        Limits and gains for the computed corrections.
    astrometrics : `Astrometrics`, optional
        The science library handle shared with the rest of the
        `Wayfinder`. Built over `config` on first use when omitted.
    simulated : `bool`, optional
        Use the simulated INDI session instead of the real one. When
        omitted, the simulator is used if ``ASTROMETRICS_TESTING`` is set.
    separate_process : `bool`, optional
        Run the INDI session in a process of its own, so a slow INDI
        call cannot freeze the caller. `Wayfinder.close` stops that process. An
        option for programs such as the backend, not for a script.
    open_port_forwards : `bool`, optional
        Allow live SSH port forwards, such as the one to PHD2 on the
        observatory computer. `False` by default: each process would
        otherwise open its own SSH connection, and the backend is the one
        process that should hold live links. `Wayfinder.close` stops them.

    Attributes
    ----------
    mount : `MountControl`
        Pointing and tracking.
    imaging : `ImagingControl`
        The main camera, filter wheel and focuser.
    guiding : `GuidingControl`
        The guide camera, guide pulses and guider models.
    remote : `RemoteControl`
        The observatory computer's files and logs.
    safety : `SafetyControl`
        Weather, the enclosure, and who is allowed to act.
    equipment : `EquipmentControl`
        The equipment profile and device connections.
    performance : `EquipmentPerformance`
        How the equipment did on past nights, and its usual limits.
    """

    mount: MountControl
    imaging: ImagingControl
    guiding: GuidingControl
    remote: RemoteControl
    safety: SafetyControl
    equipment: EquipmentControl
    performance: EquipmentPerformance

    def __init__(
        self,
        config: AppConfiguration | None = None,
        driver: Any | None = None,
        butler: DiskButler | None = None,
        correction_config: CorrectionConfig | None = None,
        astrometrics: Astrometrics | None = None,
        simulated: bool | None = None,
        separate_process: bool = False,
        open_port_forwards: bool = False,
    ) -> None:
        """Build the shared context and the seven groups."""
        if config is None:
            from astrometricslib import get_configuration

            config = get_configuration()
        self._context = ControlContext(
            config,
            driver=driver,
            butler=butler,
            correction_config=correction_config,
            astrometrics=astrometrics,
            simulated=simulated,
            separate_process=separate_process,
            open_port_forwards=open_port_forwards,
        )
        # What the status reads of a night comes from the part that follows it.
        context = self._context

        def read_session() -> Any:
            from wayfindinglib.observation.execution.night_state import (
                read_state,
            )

            return read_state(context)

        def temperature_change() -> float | None:
            from wayfindinglib.observation.execution.night_reading import (
                temperature_change_since_focus,
            )

            return temperature_change_since_focus(context)

        context.read_session = read_session
        context.temperature_change = temperature_change
        self.mount = MountControl(self._context)
        self.imaging = ImagingControl(self._context)
        self.guiding = GuidingControl(self._context)
        self.remote = RemoteControl(self._context)
        self.safety = SafetyControl(self._context)
        self.equipment = EquipmentControl(self._context)
        self.performance = EquipmentPerformance(self._context)

    def get_status(
        self,
        *,
        parts: Sequence[
            Literal[
                "run",
                "mount",
                "imaging",
                "guiding",
                "safety",
                "equipment",
                "remote",
                "session",
                "device_properties",
            ]
        ]
        | None = None,
    ) -> ObservatoryStatus:
        """Read what is happening at the observatory now.

        It switches no device on, commands nothing and stores nothing, in
        every mode. Each part reads its own devices, so naming only the
        parts you need keeps the call quick.

        Owner:
            wayfindinglib.observatory.control.control_status.read_observatory_status

        Parameters
        ----------
        parts : `~collections.abc.Sequence` [`str`], optional
            The parts to read:

            - ``"run"``: the night in progress (recent guiding, the latest
              exposures), from the newest log copied from the observatory
              computer;
            - ``"mount"``: position, tracking and polar alignment;
            - ``"imaging"``: main camera, filter wheel and focuser;
            - ``"guiding"``: the guiding now, and the saved guider models;
            - ``"safety"``: who may command, and the weather verdict;
            - ``"equipment"``: the equipment in use, the site and the
              connected devices;
            - ``"remote"``: whether the observatory computer answers;
            - ``"session"``: the night that the program on the telescope
              computer runs by itself;
            - ``"device_properties"``: every raw value of every INDI
              device, for finding a fault.

            Every part but ``"device_properties"`` when omitted.

        Returns
        -------
        status : `ObservatoryStatus`
            One field for each part. A part not asked for is `None`.

        Notes
        -----
        Raises `InvalidArgumentError` if `parts` names an unknown part.
        """
        from wayfindinglib.observatory.control.control_status import read_observatory_status

        return read_observatory_status(self._context, parts)

    @background_job("observation_run", grace_period_seconds=5.0)
    def start(
        self,
        plan: ObservationSchedule | Observation,
        in_daylight: bool = False,
        solar_filter_attached: bool = False,
    ) -> ObservationRunResult:
        """Start tonight's observations, as the app's Start button does.

        Given one observation, it is put at the end of tonight's schedule
        first (the schedule is made when there is none, and a suggestion is
        accepted), and then the schedule starts with whatever is on it.

        The missing exposures are sent to Ekos, the scheduler of KStars on
        the telescope computer, which takes the night by itself: the night
        goes on if the connection drops. KStars has to be open there. The
        call returns once the telescope has accepted the night, with
        ``outcome`` ``"ran"`` and a ``reason`` that says so; follow it with
        ``get_status(parts=["session"])``. Starting the same plan again while
        it runs sends what was changed of it, to go in when the target being
        taken ends, and resumes it when it is paused; that answer comes at
        once and holds no schedule. Targets outside the altitude
        limits for the next day, or with no position, are left out and named
        in ``notes``.

        Weather sensors are checked before the night is sent, not between
        its targets. Without a weather sensor the night starts, so watch the
        sky yourself.

        The call is recorded as a job. What was not taken stays planned, so
        starting the same plan again takes only what is missing.

        Owner:
            wayfindinglib.observation.execution.ekos_session.start_night

        Parameters
        ----------
        plan : `ObservationSchedule` or `Observation`
            Tonight's schedule, or one observation to add to it.
        in_daylight : `bool`, optional
            Start although the Sun is up. Everything unfinished is taken now,
            with no wait for dark and no focusing, plate solving or guiding,
            which need stars; the altitude limits and a set start time still
            hold. Without it a start while the Sun is up is refused.
        solar_filter_attached : `bool`, optional
            A solar filter covers the telescope. Without it a start is refused
            when a target, or the way to it, is at or near the Sun.

        Returns
        -------
        result : `ObservationRunResult`
            The job, the outcome, and the schedule and the observations as
            they are after the call.

        Notes
        -----
        Raises, before anything is sent, `PermissionDeniedError` in monitor
        mode; `ConflictError` if KStars is not open on the telescope
        computer, pictures are being taken, the weather is not safe, the Sun
        is up and `in_daylight` is not given
        (its details then hold ``daylight``), or a target is near the Sun and
        `solar_filter_attached` is not given (``solar_filter``, ``near_sun``);
        `InvalidArgumentError` if the plan is for another night or holds
        nothing that can be taken, or an observation is dismissed or
        complete; `ConfigurationError` for an observation when no site is set;
        `NotFoundError` if it is not stored; and `ExternalServiceError`, with
        nothing sent, if it cannot be told whether the telescope is running a
        night.
        """
        from wayfindinglib.observation.execution.ekos_session import start_night

        return start_night(
            self._context, plan, in_daylight=in_daylight, solar_filter_attached=solar_filter_attached
        )

    def take_darks(self, plan: ObservationSchedule) -> ObservationRunResult:
        """End the night, park, and take only the night's missing calibration.

        The night that runs is ended and the mount parked, at any time of day.
        Targets stay planned as they were. Then the darks, flats and biases
        that are missing wait for you, as after a night of calibration alone.
        With flats, put the light on the telescope and `start` the same plan;
        for darks and biases, cover the telescope and `start` it. The mount
        stays parked afterward. When calibration already waits, or none is
        missing, nothing is changed.

        Owner:
            wayfindinglib.observation.execution.ekos_session.take_darks

        Parameters
        ----------
        plan : `ObservationSchedule`
            Tonight's schedule.

        Returns
        -------
        result : `ObservationRunResult`
            The job, the outcome (``"skipped"`` when no calibration frame is
            missing), and the schedule as it is after the call.

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode, before anything is
        sent; `ConflictError` if KStars is not open on the telescope computer
        or pictures are being taken by this app; `InvalidArgumentError` if the
        plan is for another night; `NotFoundError` if it is not stored;
        `HardwareError` if the night did not end or the mount did not park;
        and `ExternalServiceError` if it cannot be told whether a night is
        running.
        """
        from wayfindinglib.observation.execution.ekos_session import take_darks

        return take_darks(self._context, plan)

    def pause(self) -> None:
        """Hold the night after what is being taken now.

        The night pauses after the picture being taken, which is never cut;
        `start` with the same plan resumes it. The mount and the guider go
        on. With no night going it does nothing.

        Owner:
            wayfindinglib.observation.execution.ekos_session.pause_night

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode; `ConflictError` when
        the telescope takes no picture within about ten seconds, when its
        night cannot be paused; and `ExternalServiceError` if it cannot be
        told whether a night is running.
        """
        from wayfindinglib.observation.execution.ekos_session import pause_night

        pause_night(self._context)

    def skip(self) -> None:
        """End the current target for good and go on with the next.

        The picture being taken is cut. The skip is kept with tonight's
        observations of the target, so no later `start` takes it; add the
        target to tonight anew to take it after all. After the last target
        the night ends and the mount is parked. With no night going on the
        telescope it does nothing.

        Owner:
            wayfindinglib.observation.execution.ekos_session.skip_target

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode; `ConflictError` with
        no current target or a night this app did not send;
        `ExternalServiceError` if it cannot be told whether a night is
        running; and `HardwareError` if the telescope did not go on. It is
        then parked.
        """
        from wayfindinglib.observation.execution.ekos_session import skip_target

        skip_target(self._context)

    def stop(self, *, park: bool = False) -> None:
        """End the exposure and the night now, and park the mount if asked.

        A night on the telescope is ended first, so that it moves nothing
        afterwards. Without `park` the mount goes on tracking. A slew that was
        under way is stopped where it is; some mounts then do not track until
        the next slew. With no night going, a capture of this app is ended.
        What was not taken stays planned.

        Owner:
            wayfindinglib.observation.execution.ekos_session.stop_night

        Parameters
        ----------
        park : `bool`, optional
            Also stop the guiding, PHD2's too, and park the mount.

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode, before anything is
        sent; `UnsafeMotionError`, with the reason in ``details``, if the
        park position is below the horizon or cannot be checked (the mount is
        then stopped where it is); `HardwareError` if the mount refuses a
        command, or the telescope's night could not be ended (the park is
        still sent); and `ExternalServiceError` if it cannot be told whether
        a night is running on the telescope (the park is still sent).
        """
        from wayfindinglib.observation.execution.ekos_session import stop_night

        stop_night(self._context, park)

    def _measure_observation(
        self,
        night: str,
        target_id: str,
        frames: Sequence[FrameRecord],
        other_frames: Sequence[FrameRecord],
    ) -> ObservationPerformance | None:
        """Say how the equipment did during one observation's exposures.

        `Wayfinder` hands this to the planner, which fills in
        `Observation.performance` with it and so needs no hardware code.

        Owner:
            wayfindinglib.observatory.performance.nights.performance_records.measure_observation

        Parameters
        ----------
        night, target_id : `str`
            The observing night and the target.
        frames, other_frames : `~collections.abc.Sequence` [`FrameRecord`]
            The observation's frames, and those of the night's others.

        Returns
        -------
        performance : `ObservationPerformance` or `None`
            The values, or `None` with no dated frame.
        """
        from wayfindinglib.observatory.performance.nights.performance_records import measure_observation

        return measure_observation(self._context, night, target_id, frames, other_frames)

    def _performance_version(self, night: str) -> Hashable | None:
        """Read the version of what `_measure_observation` reads for a night.

        Parameters
        ----------
        night : `str`
            The observing night.

        Returns
        -------
        version : `~collections.abc.Hashable` or `None`
            See `performance_records.performance_version`.
        """
        from wayfindinglib.observatory.performance.nights.performance_records import performance_version

        return performance_version(self._context, night)

    @property
    def _driver(self) -> Any:
        """The INDI session every INDI device driver wraps.

        Returns
        -------
        driver : `IndiInterface` or `SimulatorIndiInterface`
            Built on first use: the simulator when ``ASTROMETRICS_TESTING``
            is set, otherwise the real INDI client.
        """
        return self._context.driver

    @_driver.setter
    def _driver(self, driver: Any) -> None:
        """Set the INDI session."""
        self._context.driver = driver

    @property
    def _mount_driver(self) -> MountDriver:
        """The mount driver, built for the active telescope's protocol.

        Returns
        -------
        mount_driver : `MountDriver`
            The active mount driver.
        """
        return self._context.mount_driver

    @_mount_driver.setter
    def _mount_driver(self, mount_driver: MountDriver) -> None:
        """Set the mount driver."""
        self._context.mount_driver = mount_driver

    @property
    def _focuser_driver(self) -> FocuserDriver:
        """The focuser driver, built for the active telescope's protocol.

        Returns
        -------
        focuser_driver : `FocuserDriver`
            The active focuser driver.
        """
        return self._context.focuser_driver

    @_focuser_driver.setter
    def _focuser_driver(self, focuser_driver: FocuserDriver) -> None:
        """Set the focuser driver."""
        self._context.focuser_driver = focuser_driver

    @property
    def _filter_wheel_driver(self) -> FilterWheelDriver:
        """The filter wheel driver, built for the active telescope's protocol.

        Returns
        -------
        filter_wheel_driver : `FilterWheelDriver`
            The active filter wheel driver.
        """
        return self._context.filter_wheel_driver

    @_filter_wheel_driver.setter
    def _filter_wheel_driver(self, filter_wheel_driver: FilterWheelDriver) -> None:
        """Set the filter wheel driver."""
        self._context.filter_wheel_driver = filter_wheel_driver

    @property
    def _camera_driver(self) -> CameraDriver:
        """The main camera driver, built for the active camera's protocol.

        Returns
        -------
        camera_driver : `CameraDriver`
            The active main camera driver.
        """
        return self._context.camera_driver

    @_camera_driver.setter
    def _camera_driver(self, camera_driver: CameraDriver) -> None:
        """Set the main camera driver."""
        self._context.camera_driver = camera_driver

    @property
    def _guide_camera_driver(self) -> CameraDriver:
        """The guide camera driver.

        Returns
        -------
        guide_camera_driver : `CameraDriver`
            The active guide camera driver.
        """
        return self._context.guide_camera_driver

    @_guide_camera_driver.setter
    def _guide_camera_driver(self, guide_camera_driver: CameraDriver) -> None:
        """Set the guide camera driver."""
        self._context.guide_camera_driver = guide_camera_driver

    @property
    def _enclosure_driver(self) -> EnclosureDriver:
        """The enclosure driver, built for the configured enclosure's protocol.

        Returns
        -------
        enclosure_driver : `EnclosureDriver`
            The active enclosure driver.
        """
        return self._context.enclosure_driver

    @_enclosure_driver.setter
    def _enclosure_driver(self, enclosure_driver: EnclosureDriver) -> None:
        """Set the enclosure driver."""
        self._context.enclosure_driver = enclosure_driver

    @property
    def _switch_driver(self) -> SwitchDriver:
        """The power switch driver.

        Returns
        -------
        switch_driver : `SwitchDriver`
            The active power switch driver.
        """
        return self._context.switch_driver

    @_switch_driver.setter
    def _switch_driver(self, switch_driver: SwitchDriver) -> None:
        """Set the power switch driver."""
        self._context.switch_driver = switch_driver

    @property
    def _weather_driver(self) -> WeatherDriver:
        """The weather sensor driver.

        Returns
        -------
        weather_driver : `WeatherDriver`
            The active weather sensor driver.
        """
        return self._context.weather_driver

    @_weather_driver.setter
    def _weather_driver(self, weather_driver: WeatherDriver) -> None:
        """Set the weather sensor driver."""
        self._context.weather_driver = weather_driver

    @property
    def _guiding_driver(self) -> GuidingDriver:
        """The guiding driver, chosen by the telescope's guiding protocol.

        Returns
        -------
        guiding_driver : `GuidingDriver`
            The active guiding driver.
        """
        return self._context.guiding_driver

    @_guiding_driver.setter
    def _guiding_driver(self, guiding_driver: GuidingDriver) -> None:
        """Set the guiding driver."""
        self._context.guiding_driver = guiding_driver

    @property
    def _remote_transfer_driver(self) -> RemoteTransferDriver:
        """The driver that copies files from the observatory computer.

        Returns
        -------
        remote_transfer_driver : `RemoteTransferDriver`
            The active remote transfer driver.
        """
        return self._context.remote_transfer_driver

    @_remote_transfer_driver.setter
    def _remote_transfer_driver(self, remote_transfer_driver: RemoteTransferDriver) -> None:
        """Set the remote transfer driver."""
        self._context.remote_transfer_driver = remote_transfer_driver
