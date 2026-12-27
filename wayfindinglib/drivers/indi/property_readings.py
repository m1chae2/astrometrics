"""Purpose: Remember what each INDI device last reported.

Description: The INDI client library keeps one copy of each property, and
code that sends a command writes the new value into that same copy first. So
the copy can hold what was asked for instead of what the device said. This
module keeps the device's own reports apart, each with the time it came. The
mount gate reads only these reports.
"""

import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from .coordinate_utils import equatorial_place
from .pyindi_compatibility import INDI_ERRORS, PyIndi

__all__ = ["PropertyReading", "PropertyReadings", "private_copy", "read_elements", "typed_property"]

ElementValue = float | bool | str

# The properties that say where a mount points, as reported by it.
_MOUNT_PLACES = ("EQUATORIAL_EOD_COORD", "EQUATORIAL_COORD")

_TYPED_WRAPPERS = {
    getattr(PyIndi, type_name): getattr(PyIndi, wrapper_name)
    for type_name, wrapper_name in (
        ("INDI_NUMBER", "PropertyNumber"),
        ("INDI_SWITCH", "PropertySwitch"),
        ("INDI_TEXT", "PropertyText"),
    )
    if hasattr(PyIndi, type_name) and hasattr(PyIndi, wrapper_name)
}


@dataclass(frozen=True)
class PropertyReading:
    """One report of one property.

    Attributes
    ----------
    values : `dict` [`str`, `float` or `bool` or `str`]
        Element name to value. A switch element is `True` when it is on.
    state : `int` or `None`
        The property's INDI state (idle, ok, busy or alert).
    monotonic : `float`
        When it came, on the clock that only counts forward.
    observed_at : `datetime`
        When it came, in UTC.
    changed_at : `datetime` or `None`
        When the values last became different from the report before, in UTC.
        `PropertyReadings` fills it in.
    replaced : `bool`
        Whether an earlier report had other values. The first report may
        repeat something the driver was told long ago; a later change comes
        when it happens. `PropertyReadings` fills it in.
    state_since : `datetime` or `None`
        When the first report with this state came, in UTC.
        `PropertyReadings` fills it in.
    maximums : `dict` [`str`, `float`]
        The largest value each number may take, as the driver declares it. It
        tells an angle from a count of motor steps with the same name.
    """

    values: dict[str, ElementValue]
    state: int | None = None
    monotonic: float = field(default_factory=time.monotonic)
    observed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    changed_at: datetime | None = None
    replaced: bool = False
    state_since: datetime | None = None
    maximums: dict[str, float] = field(default_factory=dict)


def typed_property(property_object: Any) -> Any:
    """Turn a general INDI property into its number, switch or text form.

    Parameters
    ----------
    property_object : `Any`
        A PyIndi property.

    Returns
    -------
    typed : `Any`
        The typed property, or `None` for a light, an image or an unknown
        type.
    """
    wrapper = _TYPED_WRAPPERS.get(property_object.getType())
    return wrapper(property_object) if wrapper is not None else None


def _element_value(element: Any) -> ElementValue:
    """Read the value of one element.

    Parameters
    ----------
    element : `Any`
        A number, switch or text element.

    Returns
    -------
    value : `float`, `bool` or `str`
        The value.
    """
    if hasattr(element, "getState"):
        return element.getState() == PyIndi.ISS_ON
    if hasattr(element, "getValue"):
        return float(element.getValue())
    return str(element.getText())


def read_elements(vector: Any) -> dict[str, ElementValue]:
    """Read every element of a number, switch or text property.

    Parameters
    ----------
    vector : `Any`
        The typed property.

    Returns
    -------
    values : `dict` [`str`, `float` or `bool` or `str`]
        Element name to value.
    """
    return {element.getName(): _element_value(element) for element in _elements(vector)}


def _read_property(typed: Any) -> PropertyReading:
    """Read a whole property.

    Parameters
    ----------
    typed : `Any`
        The typed property.

    Returns
    -------
    reading : `PropertyReading`
        Its values, state and, for numbers, limits.
    """
    maximums = {
        element.getName(): float(element.getMax())
        for element in _elements(typed)
        if hasattr(element, "getMax")
    }
    values = read_elements(typed)
    if (
        typed.getName() in _MOUNT_PLACES
        and equatorial_place(values.get("RA", 0.0), values.get("DEC", 0.0)) is None
    ):
        # Not a number: where the mount points is not known. A declination
        # past 90 stays: with the side of the pier it tells the motion checks
        # how the axes stand, which the place on the sky does not.
        values = {name: value for name, value in values.items() if name not in ("RA", "DEC")}
    return PropertyReading(values, typed.getState(), maximums=maximums)


def private_copy(vector: Any, values: Mapping[str, ElementValue]) -> Any:
    """Build a property to send that no other thread can change.

    The client library keeps one copy of each property. A report from the
    device overwrites it at any moment, and two commands would share it. The
    new object has the names of that copy and only the given values.

    Parameters
    ----------
    vector : `Any`
        The client library's copy.
    values : `~collections.abc.Mapping`
        The value of every element.

    Returns
    -------
    copy : `Any`
        A property of the same type.
    """
    kind = vector.getType()
    copy = _TYPED_WRAPPERS[kind](len(values))
    copy.setDeviceName(vector.getDeviceName())
    copy.setName(vector.getName())
    if kind == PyIndi.INDI_SWITCH:
        copy.setRule(vector.getRule())
    for index, (name, value) in enumerate(values.items()):
        element = copy[index]
        element.setName(name)
        if isinstance(value, bool):
            element.setState(PyIndi.ISS_ON if value else PyIndi.ISS_OFF)
        elif isinstance(value, str):
            element.setText(value)
        else:
            element.setValue(float(value))
    return copy


def _elements(vector: Any) -> Iterator[Any]:
    """Go through the elements of a property.

    Parameters
    ----------
    vector : `Any`
        The typed property.

    Yields
    ------
    element : `Any`
        One element.
    """
    for index in range(len(vector)):
        yield vector[index]


class PropertyReadings:
    """The last report of every property of every device.

    The client library's own thread writes it and command threads read it,
    so every access takes a lock.
    """

    def __init__(self) -> None:
        """Start with nothing known."""
        self._lock = threading.Lock()
        self._readings: dict[str, dict[str, PropertyReading]] = {}
        self._last_message: dict[str, float] = {}

    def record(self, property_object: Any) -> None:
        """Store what a device just reported.

        A light or image property only counts as a sign of life. A property
        that cannot be read is forgotten, so an old value is never used in
        its place.

        Parameters
        ----------
        property_object : `Any`
            The PyIndi property that came in.
        """
        try:
            device_name = property_object.getDeviceName()
            property_name = property_object.getName()
        except INDI_ERRORS:
            return
        try:
            typed = typed_property(property_object)
            reading = _read_property(typed) if typed is not None else None
        except INDI_ERRORS:
            self.forget(device_name, property_name)
            return
        if reading is not None:
            self.store(device_name, property_name, reading)
            return
        with self._lock:
            self._last_message[device_name] = time.monotonic()

    def store(self, device_name: str, property_name: str, reading: PropertyReading) -> None:
        """Store a report, and since when the property has had its values.

        Parameters
        ----------
        device_name, property_name : `str`
            What was reported.
        reading : `PropertyReading`
            The report.
        """
        with self._lock:
            self._last_message[device_name] = reading.monotonic
            reported = self._readings.setdefault(device_name, {})
            before = reported.get(property_name)
            unchanged = before is not None and before.values == reading.values
            reported[property_name] = replace(
                reading,
                changed_at=before.changed_at if unchanged else reading.observed_at,
                replaced=before.replaced if unchanged else before is not None,
                state_since=(
                    before.state_since
                    if before is not None and before.state == reading.state
                    else reading.observed_at
                ),
            )

    def forget(self, device_name: str, property_name: str | None = None) -> None:
        """Drop what is known about a property, or about a whole device.

        Parameters
        ----------
        device_name : `str`
            The device.
        property_name : `str`, optional
            The property. The whole device when omitted.
        """
        with self._lock:
            if property_name is None:
                self._readings.pop(device_name, None)
                self._last_message.pop(device_name, None)
            else:
                self._readings.get(device_name, {}).pop(property_name, None)

    def clear(self) -> None:
        """Forget everything, as when the server connection is lost."""
        with self._lock:
            self._readings.clear()
            self._last_message.clear()

    def get(self, device_name: str, property_name: str) -> PropertyReading | None:
        """Return the last report of a property.

        Parameters
        ----------
        device_name, property_name : `str`
            What to look up.

        Returns
        -------
        reading : `PropertyReading` or `None`
            The report, or `None` when there is none.
        """
        with self._lock:
            return self._readings.get(device_name, {}).get(property_name)

    def property_names(self, device_name: str) -> set[str]:
        """Return the names of the properties a device has reported.

        Parameters
        ----------
        device_name : `str`
            The device.

        Returns
        -------
        names : `set` [`str`]
            The names, empty for an unknown device.
        """
        with self._lock:
            return set(self._readings.get(device_name, {}))

    def device_names(self) -> list[str]:
        """Return the names of the devices that have reported something.

        Returns
        -------
        names : `list` [`str`]
            The device names.
        """
        with self._lock:
            return list(self._readings)

    def last_message_at(self, device_name: str) -> float | None:
        """Return when a device last reported anything.

        Parameters
        ----------
        device_name : `str`
            The device.

        Returns
        -------
        monotonic : `float` or `None`
            On the clock that only counts forward, `None` when it never did.
        """
        with self._lock:
            return self._last_message.get(device_name)

    def seconds_since_message(self, device_name: str) -> float | None:
        """Return how long ago a device last reported anything.

        Parameters
        ----------
        device_name : `str`
            The device.

        Returns
        -------
        seconds : `float` or `None`
            The age of its last message, `None` when it never sent one.
        """
        with self._lock:
            last = self._last_message.get(device_name)
        return None if last is None else time.monotonic() - last
