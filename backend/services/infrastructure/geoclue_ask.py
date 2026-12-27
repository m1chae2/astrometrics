"""Purpose: Ask this computer's location service (GeoClue 2) where it is.

Description: This file is run by the system's Python, which has Gio; the
app's own environment does not. GeoClue forgets a client when its bus
connection closes, so one program has to stay connected for the whole
question, which ``busctl`` and ``gdbus`` cannot. It prints one line of JSON
and nothing else: ``{"available": true}`` for ``check``; for ``ask``, the
position and how exact it is, or ``{}`` when there is none. It writes no
value anywhere else.
"""

import json
import sys

from gi.repository import Gio, GLib  # pyrefly: ignore[missing-import] -- the system's Python has it, not the project's

BUS_NAME = "org.freedesktop.GeoClue2"
MANAGER_PATH = "/org/freedesktop/GeoClue2/Manager"
PROPERTIES = "org.freedesktop.DBus.Properties"
EXACT = 8
"""GeoClue's accuracy level for an exact position."""
CALL_TIMEOUT_MS = 5000


def call(bus: Gio.DBusConnection, path: str, interface: str, method: str, arguments: object = None) -> list:
    """Call one method of GeoClue.

    Returns
    -------
    reply : `list`
        The values of the reply.
    """
    reply = bus.call_sync(
        BUS_NAME, path, interface, method, arguments, None, Gio.DBusCallFlags.NONE, CALL_TIMEOUT_MS, None
    )
    return list(reply.unpack())


def is_there() -> bool:
    """Say whether the computer has GeoClue, without starting it or asking.

    Returns
    -------
    is_there : `bool`
        `True` when the service is running or can be started.
    """
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    for method in ("ListNames", "ListActivatableNames"):
        names = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            method,
            None,
            None,
            Gio.DBusCallFlags.NONE,
            CALL_TIMEOUT_MS,
            None,
        ).unpack()[0]
        if BUS_NAME in names:
            return True
    return False


def ask(desktop_id: str, seconds: float) -> dict:
    """Ask once for an exact position, and stop the client afterwards.

    Returns
    -------
    position : `dict`
        ``latitude``, ``longitude``, ``accuracy_m`` and, when known,
        ``elevation``; empty when none came in time.
    """
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    manager = f"{BUS_NAME}.Manager"
    client = call(bus, MANAGER_PATH, manager, "CreateClient")[0]
    loop = GLib.MainLoop()
    found: dict = {}

    def on_update(_bus, _sender, _path, _interface, _signal, parameters) -> None:  # ruff: ignore[missing-type-function-argument]
        """Read the new position and end the wait."""
        place = parameters.unpack()[1]
        values = call(bus, place, PROPERTIES, "GetAll", GLib.Variant("(s)", (f"{BUS_NAME}.Location",)))[0]
        found.update(
            latitude=values["Latitude"], longitude=values["Longitude"], accuracy_m=values["Accuracy"]
        )
        # GeoClue gives the lowest number there is when it does not know.
        if values.get("Altitude", -1e300) > -1e6:
            found["elevation"] = values["Altitude"]
        loop.quit()

    try:
        for name, value in (
            ("DesktopId", GLib.Variant("s", desktop_id)),
            ("RequestedAccuracyLevel", GLib.Variant("u", EXACT)),
        ):
            call(
                bus,
                client,
                PROPERTIES,
                "Set",
                GLib.Variant("(ssv)", (f"{BUS_NAME}.Client", name, value)),
            )
        bus.signal_subscribe(
            BUS_NAME,
            f"{BUS_NAME}.Client",
            "LocationUpdated",
            client,
            None,
            Gio.DBusSignalFlags.NONE,
            on_update,
        )
        call(bus, client, f"{BUS_NAME}.Client", "Start")
        GLib.timeout_add(int(seconds * 1000), loop.quit)
        loop.run()
        call(bus, client, f"{BUS_NAME}.Client", "Stop")
    finally:
        call(bus, MANAGER_PATH, manager, "DeleteClient", GLib.Variant("(o)", (client,)))
    return found


def main(arguments: list[str]) -> None:
    """Run ``check``, or ``ask <desktop id> <seconds>``, and print it."""
    try:
        answer = (
            {"available": is_there()} if arguments[0] == "check" else ask(arguments[1], float(arguments[2]))
        )
    except GLib.Error:
        # Refused, switched off or gone: there is no position.
        answer = {}
    sys.stdout.write(json.dumps(answer) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
