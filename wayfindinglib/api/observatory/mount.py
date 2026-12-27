"""Purpose: `observatory.mount`, pointing and tracking.

Description: Commands the mount: slew (and
center by plate solving), stop, park, tracking, manual moves and the
slew rate. Its position is the ``mount`` part of
`observatory.get_status`. Each command
needs `MOUNT_CONTROL` (or, for a sync, `PLATE_SOLVE_ALIGNMENT`) to be
`AUTHORITATIVE` in the delegation policy. A command returns `None` and
raises when it fails. Ekos does the centering (`observation.execution`); the
rest is done in `observatory.control`.
"""

from astropy.coordinates import SkyCoord

from astrometricslib import SkyPosition, StellarObject, Target
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.observatory.control.context import ControlChild

__all__ = ["MountControl"]


class MountControl(ControlChild):
    """Point and track the telescope mount."""

    def slew(
        self,
        destination: Target | StellarObject | SkyCoord,
        *,
        center: bool = False,
        max_iterations: int | None = None,
        solar_filter_attached: bool = False,
    ) -> None:
        """Slew the mount to a target, a star or a sky position.

        With ``center=True`` Ekos then centers the target by plate solving:
        it takes a short frame, solves it, and while the pointing error is too
        large, syncs the mount to the solved position and slews again. How
        large is too large, the exposure, the gain and the filter are its own
        settings. Each round is recorded as an alignment attempt. `stop` and
        `park` end the rounds.

        The Sun, the Moon and the planets move, so a target named after one
        (``Target(id="Sun")``) means its position at this moment. A mount that
        can follows the Sun and the Moon at their own pace.

        Without a solar filter, sunlight through the telescope destroys the
        camera. So a slew that ends or passes within 10 degrees of the Sun,
        while it is up, is refused until you confirm the filter.

        Owner:
            wayfindinglib.observation.execution.ekos_align.center

        Parameters
        ----------
        destination : `Target`, `StellarObject` or `SkyCoord`
            Where to point. The mount is sent the current-epoch (JNow)
            equivalent of the position.
        center : `bool`, optional
            Refine the pointing by plate solving after the slew. Needs
            `CAPTURE_ORCHESTRATION` and `PLATE_SOLVE_ALIGNMENT` as well as
            `MOUNT_CONTROL`.
        max_iterations : `int`, optional
            Most solve-and-correct rounds. Used only with ``center=True``.
            3 by default.
        solar_filter_attached : `bool`, optional
            Say `True` only when a solar filter is attached to the telescope
            and to the guide telescope. It holds until the telescope leaves
            the Sun, is parked or loses its connection.

        Raises
        ------
        InvalidArgumentError
            If `max_iterations` is given without ``center=True``, the
            destination has no coordinates, or the Sun or the Moon is to be
            centered by plate solving.

        Notes
        -----
        Raises `PermissionDeniedError` in monitor mode; `UnsafeMotionError`,
        with the reason in ``details``, if the slew is not known to be safe,
        such as a target below the horizon. Near the Sun,
        ``details["confirm"]`` is ``"solar_filter"``; and
        `HardwareError` if the mount refuses the slew or Ekos could not
        center the target. With ``center=True`` it also raises `ConflictError`
        while a night runs or KStars is closed.
        """
        if center:
            from wayfindinglib.observation.execution import ekos_align

            ekos_align.center(
                self._context,
                destination,
                max_iterations=max_iterations,
                solar_filter=solar_filter_attached,
            )
            return
        if max_iterations is not None:
            raise InvalidArgumentError("max_iterations is used only with center=True.")
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.slew_to(self._context, destination, solar_filter=solar_filter_attached)

    def stop(self) -> None:
        """Stop all mount motion now, and any centering run.

        Monitor mode refuses a stop too, whether or not anything moves.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.stop_mount

        Notes
        -----
        Raises `PermissionDeniedError` unless `MOUNT_CONTROL` is
        `AUTHORITATIVE`, and `HardwareError` if the mount refuses the abort.
        """
        from wayfindinglib.observatory.control import hardware_operations

        # A Start that is under way gives up.
        self._context.night_session.stops += 1
        self._context.night_session.stop_parks = False
        hardware_operations.stop_mount(self._context)

    def move(self, direction: str, *, start: bool = True) -> None:
        """Start or stop moving the mount in one direction.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.manual_move

        Parameters
        ----------
        direction : `str`
            ``"north"``, ``"south"``, ``"east"`` or ``"west"``.
        start : `bool`, optional
            `True` to start moving, `False` to stop.

        Notes
        -----
        Raises `HardwareError` if the mount refuses the move. The start of a
        move raises `UnsafeMotionError`, with the reason in ``details``, if it
        is not known to be safe. A move that is not stopped ends by itself
        before the telescope can reach the horizon.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.manual_move(self._context, direction, start)

    def park(self) -> None:
        """Park the mount.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.park

        Notes
        -----
        Raises `HardwareError` if the mount refuses the park command, and
        `UnsafeMotionError` if its park position is below the horizon or the
        app cannot work out where it is. The mount is then stopped where it is.
        """
        from wayfindinglib.observatory.control import hardware_operations

        # A Start that is under way gives up, and parks again.
        self._context.night_session.stops += 1
        self._context.night_session.stop_parks = True
        hardware_operations.park(self._context)

    def unpark(self) -> None:
        """Unpark the mount.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.unpark

        Notes
        -----
        Raises `HardwareError` if the mount refuses the unpark command, and
        `UnsafeMotionError`, with the reason in ``details``, if the mount may
        not track where it is parked. A slew unparks it as well.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.unpark(self._context)

    def set_tracking(self, on: bool) -> None:
        """Turn mount tracking on or off.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.set_tracking

        Parameters
        ----------
        on : `bool`
            `True` to track the sky.

        Notes
        -----
        Raises `HardwareError` if the mount refuses the command. Turning
        tracking on raises `UnsafeMotionError`, with the reason in
        ``details``, if it is not known to be safe. Tracking ends by itself
        when the target reaches the lowest altitude.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.set_tracking(self._context, on)

    def set_slew_rate(self, rate: int) -> None:
        """Choose the mount's slew rate.

        Owner:
            wayfindinglib.observatory.control.hardware_operations.set_slew_rate

        Parameters
        ----------
        rate : `int`
            Index into the mount's list of slew rates.

        Notes
        -----
        Raises `HardwareError` if the mount refuses the rate.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.set_slew_rate(self._context, rate)

    def _sync(self, position: SkyPosition | dict[str, float]) -> None:
        """Tell the mount it is pointing at a plate-solved position.

        Parameters
        ----------
        position : `SkyPosition` or `dict`
            The solved position, or ``{"ra_deg": ..., "dec_deg": ...}``,
            in ICRS (J2000). The mount is sent the current-epoch (JNow)
            equivalent.
        """
        from wayfindinglib.observatory.control import hardware_operations

        hardware_operations.sync_mount(self._context, hardware_operations.sky_position_from(position))
