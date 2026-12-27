"""Purpose: A small stand-in for KStars on a private desktop bus.

Description: ``python fake_ekos.py`` takes the name ``org.kde.kstars`` on the
session bus named in its environment and answers a few calls, so that the
app's D-Bus code can be tested over a real SSH server. It never runs on the
user's own bus: the test starts it on a bus of its own.

``say`` gives a text back and ``count`` counts the texts of a list. Asked what
it offers, it gives the text of the file named in ``FAKE_EKOS_OFFERS``, and
every option is 1.5. Any other method answers with an error.
"""

import os
import sys
from pathlib import Path

from jeepney import DBusAddress, MessageType, new_error, new_method_call, new_method_return
from jeepney.io.blocking import open_dbus_connection

BUS = DBusAddress("/org/freedesktop/DBus", "org.freedesktop.DBus", "org.freedesktop.DBus")


def main() -> None:
    """Own the name and answer calls until the process is ended."""
    connection = open_dbus_connection(bus="SESSION")
    connection.send_and_get_reply(new_method_call(BUS, "RequestName", "su", ("org.kde.kstars", 0)))
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    while True:
        call = connection.receive()
        if call.header.message_type is not MessageType.method_call:
            continue
        name = next(value for field, value in call.header.fields.items() if field.name == "member")
        if name == "say":
            answer = new_method_return(call, "s", (call.body[0],))
        elif name == "count":
            answer = new_method_return(call, "i", (len(call.body[0]),))
        elif name == "Introspect":
            answer = new_method_return(call, "s", (Path(os.environ["FAKE_EKOS_OFFERS"]).read_text(),))
        elif name == "getOption":
            answer = new_method_return(call, "v", (("d", 1.5),))
        else:
            answer = new_error(call, "org.kde.kstars.Error", "s", ("it does not work",))
        connection.send(answer)


if __name__ == "__main__":
    main()
