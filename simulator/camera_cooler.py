"""Purpose: Add the cooler switch that the simulated camera does not have.

Description: INDI's camera simulator has a set temperature, a temperature
ramp and a cooler, but it never offers the cooler's switch (``CCD_COOLER``).
The real camera does, and the app warms only a camera whose cooler is on. This
is a second, very small INDI driver in the world's server. It speaks for the
same device as the camera simulator and offers that one switch. The server
also gives a switched position to the camera simulator, which acts on it: with
the cooler off the simulated sensor warms by itself.

The switch behaves as on the real camera: a new set temperature turns the
cooler on. The camera simulator also reports the cooler off by itself once the
sensor is at 0 C or above, which no real camera does. So this driver listens
to what the simulator says about the switch and states its own position again.

It talks to the INDI server on its standard input and output, and needs only
the standard library. The simulator starts it with the other drivers.
"""

import argparse
import shlex
import sys
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import cast

__all__ = ["COOLER_PROPERTY", "CameraCooler", "main", "write_program"]

#: The property of a cooled camera's switch.
COOLER_PROPERTY = "CCD_COOLER"
_ON, _OFF = "COOLER_ON", "COOLER_OFF"


def write_program(path: Path, python: str, device: str) -> None:
    """Write the program that the INDI server starts as this driver.

    Parameters
    ----------
    path : `pathlib.Path`
        The file to write.
    python : `str`
        The Python that runs it.
    device : `str`
        The name of the camera's device.
    """
    command = [python, str(Path(__file__).resolve()), "--device", device]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        "# Written by simulator/camera_cooler.py: adds the cooler switch of the camera.\n"
        f"exec {shlex.join(command)}\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


class CameraCooler:
    """Answers the INDI server for the cooler switch of one camera.

    Parameters
    ----------
    device : `str`
        The name of the camera's device.
    send : `~collections.abc.Callable`
        Writes one XML element, as text, to the server.
    """

    def __init__(self, device: str, send: Callable[[str], object]) -> None:
        """Start with the cooler off, as a camera is when it is switched on."""
        self.device = device
        self._send = send
        self.is_on = False

    def listen(self) -> None:
        """Ask the server for what the camera simulator says of the switch."""
        request = ElementTree.Element(
            "getProperties", {"version": "1.7", "device": self.device, "name": COOLER_PROPERTY}
        )
        self._send(ElementTree.tostring(request, encoding="unicode"))

    def _report(self) -> None:
        """Tell the server where the switch stands."""
        self._send(self._vector("setSwitchVector", "oneSwitch", {"state": "Ok"}))

    def _vector(self, tag: str, child: str, attributes: dict[str, str]) -> str:
        """Write the switch as XML.

        Parameters
        ----------
        tag, child : `str`
            The element of the whole property and of each switch in it.
        attributes : `dict` [`str`, `str`]
            Attributes of the whole property, besides its device and name.

        Returns
        -------
        text : `str`
            The element.
        """
        vector = ElementTree.Element(tag, {"device": self.device, "name": COOLER_PROPERTY, **attributes})
        for name, label, is_set in ((_ON, "ON", self.is_on), (_OFF, "OFF", not self.is_on)):
            switch = ElementTree.SubElement(vector, child, {"name": name})
            if child == "defSwitch":
                switch.set("label", label)
            switch.text = "On" if is_set else "Off"
        return ElementTree.tostring(vector, encoding="unicode")

    def receive(self, element: ElementTree.Element) -> None:
        """Act on one element from the server.

        A request for properties is answered with the definition. A new switch
        position is kept and reported back, and a new set temperature turns the
        switch on. A position the camera simulator reports that differs from
        this one is answered with this one. Everything else is for the camera's
        own driver and is left alone.

        Parameters
        ----------
        element : `xml.etree.ElementTree.Element`
            The element.
        """
        asked_device = element.get("device")
        if element.tag == "getProperties":
            if asked_device in (None, self.device) and element.get("name") in (None, COOLER_PROPERTY):
                self._send(
                    self._vector(
                        "defSwitchVector",
                        "defSwitch",
                        {
                            "label": "Cooler",
                            "group": "Main Control",
                            "state": "Ok",
                            "perm": "rw",
                            "rule": "OneOfMany",
                            "timeout": "60",
                        },
                    )
                )
            return
        if asked_device != self.device:
            return
        if element.tag == "newNumberVector" and element.get("name") == "CCD_TEMPERATURE":
            self.is_on = True
            self._report()
            return
        if element.get("name") != COOLER_PROPERTY:
            return
        given = {switch.get("name"): (switch.text or "").strip() == "On" for switch in element}
        if element.tag == "setSwitchVector":
            if given.get(_ON, self.is_on) != self.is_on:
                self._report()
        elif element.tag == "newSwitchVector":
            if given.get(_ON):
                self.is_on = True
            elif given.get(_OFF) or given.get(_ON) is False:
                self.is_on = False
            self._report()


def _elements(chunks: Iterable[bytes]) -> Iterator[ElementTree.Element]:
    """Split a stream of XML elements with no root into single elements.

    Yields
    ------
    element : `xml.etree.ElementTree.Element`
        Each element, once it is complete.
    """
    parser = ElementTree.XMLPullParser(("start", "end"))
    parser.feed("<stream>")
    root = None
    depth = 0
    for chunk in chunks:
        parser.feed(chunk)
        # Only "start" and "end" are asked for, and both come with an element.
        events = cast("Iterator[tuple[str, ElementTree.Element]]", parser.read_events())
        for event, element in events:
            if event == "start":
                root = element if root is None else root
                depth += 1
                continue
            depth -= 1
            if depth == 1:
                yield element
                root.clear()


def main(arguments: list[str] | None = None) -> int:
    """Run the driver until the server closes its input.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0.
    """
    parser = argparse.ArgumentParser(description="Add the cooler switch to the simulated camera.")
    parser.add_argument("--device", required=True, help="the name of the camera's device")
    options = parser.parse_args(arguments)

    def send(text: str) -> None:
        """Write one element to the server."""
        sys.stdout.write(f"{text}\n")
        sys.stdout.flush()

    cooler = CameraCooler(options.device, send)
    cooler.listen()
    for element in _elements(iter(lambda: sys.stdin.buffer.read1(4096), b"")):
        cooler.receive(element)
    return 0


if __name__ == "__main__":
    sys.exit(main())
