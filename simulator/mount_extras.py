"""Purpose: Add to the simulated mount what its real driver does not say.

Description: This is a second, very small INDI driver in the world's server.
It speaks for the same device as the mount's driver, and offers one property:

- ``EQUATORIAL_PE``: where the telescope really points. INDI's camera
  simulators, the main one and the guide one, draw the sky there instead of
  where the mount says it points. INDI's telescope simulator offers this
  itself; the real mount's driver does not. `simulator.mount_pointing` writes
  it, when the gears have play.

With ``--polar-nan`` it also sends the mount's polar alignment error as "not a
number" again and again, as the real mount did on the night of 29 December
2026.

It talks to the INDI server on its standard input and output, and needs only
the standard library. The simulator starts it with the other drivers.
"""

import argparse
import shlex
import sys
import threading
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import cast

__all__ = ["POLAR_PROPERTY", "TRUE_PLACE_PROPERTY", "MountExtras", "main", "write_program"]

#: The property the camera simulators read for where the telescope points.
TRUE_PLACE_PROPERTY = "EQUATORIAL_PE"
#: The mount driver's property with its estimate of the polar error.
POLAR_PROPERTY = "SYNCPOLARALIGN"
_TRUE_PLACE = (("RA_PE", "RA (hh:mm:ss)", 0, 24), ("DEC_PE", "DEC (dd:mm:ss)", -90, 90))
_POLAR = ("SYNCPOLARALIGN_ALT", "SYNCPOLARALIGN_AZ")
#: Seconds between two "not a number" reports of the polar error. The mount's
#: driver reports its own value when it changes, so this one comes back.
POLAR_SECONDS = 2.0


def write_program(path: Path, python: str, device: str, polar_nan: bool = False) -> None:
    """Write the program that the INDI server starts as this driver.

    Parameters
    ----------
    path : `pathlib.Path`
        The file to write.
    python : `str`
        The Python that runs it.
    device : `str`
        The name of the mount's device.
    polar_nan : `bool`, optional
        Turn on the fault that sends the polar error as "not a number".
    """
    command = [python, str(Path(__file__).resolve()), "--device", device]
    if polar_nan:
        command.append("--polar-nan")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        "# Written by simulator/mount_extras.py: adds to the mount what its driver does not say.\n"
        f"exec {shlex.join(command)}\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


class MountExtras:
    """Answers the INDI server for the added properties of one device.

    Parameters
    ----------
    device : `str`
        The name of the mount's device.
    send : `~collections.abc.Callable`
        Writes one XML element, as text, to the server.
    """

    def __init__(self, device: str, send: Callable[[str], object]) -> None:
        self.device = device
        self._send = send
        self._place = [0.0, 0.0]
        self._is_set = False

    def _vector(self, tag: str, attributes: dict[str, str], children: list[ElementTree.Element]) -> str:
        """Write one property as XML.

        Returns
        -------
        text : `str`
            The element.
        """
        vector = ElementTree.Element(tag, {"device": self.device, **attributes})
        vector.extend(children)
        return ElementTree.tostring(vector, encoding="unicode")

    def _definition(self) -> str:
        """Describe the true-place property.

        Returns
        -------
        text : `str`
            The ``defNumberVector``.
        """
        numbers = []
        for (name, label, low, high), value in zip(_TRUE_PLACE, self._place, strict=True):
            number = ElementTree.Element(
                "defNumber",
                name=name,
                label=label,
                format="%010.6m",
                min=str(low),
                max=str(high),
                step="0",
            )
            number.text = f"{value:.10f}"
            numbers.append(number)
        state = "Ok" if self._is_set else "Idle"
        return self._vector(
            "defNumberVector",
            {
                "name": TRUE_PLACE_PROPERTY,
                "label": "True position",
                "group": "Simulation",
                "state": state,
                "perm": "rw",
                "timeout": "60",
            },
            numbers,
        )

    def _report(self, property_name: str, values: list[tuple[str, str]]) -> str:
        """Report new values of a property.

        Returns
        -------
        text : `str`
            The ``setNumberVector``.
        """
        numbers = []
        for name, value in values:
            number = ElementTree.Element("oneNumber", name=name)
            number.text = value
            numbers.append(number)
        return self._vector("setNumberVector", {"name": property_name, "state": "Ok"}, numbers)

    def receive(self, element: ElementTree.Element) -> None:
        """Act on one element from the server.

        A request for properties is answered with the definition, and a new
        true place is reported back, which is what the cameras read.
        Everything else is for the mount's own driver and is left alone.

        Parameters
        ----------
        element : `xml.etree.ElementTree.Element`
            The element.
        """
        asked_device = element.get("device")
        if element.tag == "getProperties":
            if asked_device in (None, self.device) and element.get("name") in (None, TRUE_PLACE_PROPERTY):
                self._send(self._definition())
            return
        if (
            element.tag != "newNumberVector"
            or asked_device != self.device
            or element.get("name") != TRUE_PLACE_PROPERTY
        ):
            return
        given = {number.get("name"): (number.text or "").strip() for number in element}
        for index, (name, *_) in enumerate(_TRUE_PLACE):
            try:
                self._place[index] = float(given[name])
            except KeyError, ValueError:
                continue
        self._is_set = True
        self._send(
            self._report(
                TRUE_PLACE_PROPERTY,
                [(name, f"{value:.10f}") for (name, *_), value in zip(_TRUE_PLACE, self._place, strict=True)],
            )
        )

    def report_polar_nan(self) -> None:
        """Send the mount's polar error as "not a number"."""
        self._send(self._report(POLAR_PROPERTY, [(name, "nan") for name in _POLAR]))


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
    parser = argparse.ArgumentParser(description="Add properties to the simulated mount.")
    parser.add_argument("--device", required=True, help="the name of the mount's device")
    parser.add_argument("--polar-nan", action="store_true", help="send the polar error as not a number")
    options = parser.parse_args(arguments)
    lock = threading.Lock()

    def send(text: str) -> None:
        """Write one element to the server."""
        with lock:
            sys.stdout.write(f"{text}\n")
            sys.stdout.flush()

    extras = MountExtras(options.device, send)
    if options.polar_nan:

        def repeat() -> None:
            """Report the bad value again and again."""
            while True:
                time.sleep(POLAR_SECONDS)
                extras.report_polar_nan()

        threading.Thread(target=repeat, daemon=True).start()
    for element in _elements(iter(lambda: sys.stdin.buffer.read1(4096), b"")):
        extras.receive(element)
    return 0


if __name__ == "__main__":
    sys.exit(main())
