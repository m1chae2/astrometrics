"""Purpose: Tests for taking one guide camera picture over INDI.

Description: A real `IndiInterface` with no server runs against fake camera
devices. Pictures are received only while asked for, only from the guide
camera; its gain is put back and pictures are switched off again, also when
something fails. A camera that would write a file on the telescope computer,
or may be the main camera, is refused. No hardware is involved.
"""

import asyncio
from typing import Any

import pytest

from astrometricslib.exceptions import ConflictError, HardwareError
from wayfindinglib.drivers.indi.camera_controller import CameraController
from wayfindinglib.drivers.indi.camera_driver import IndiCameraDriver
from wayfindinglib.drivers.indi.device_discovery import DeviceDiscovery
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi_interface import IndiInterface

GUIDE = "ZWO CCD Guide"
MAIN = "ZWO CCD Big"


class _Element:
    """One element of a fake number or switch property."""

    def __init__(self, name: str, value: float = 0.0, is_on: bool = False) -> None:
        """Keep the name, value and switch state."""
        self.name = name
        self.value = value
        self.is_on = is_on

    def getName(self) -> str:  # ruff: ignore[invalid-function-name]
        """Give the name.

        Returns
        -------
        name : `str`
            The element's name.
        """
        return self.name

    def getValue(self) -> float:  # ruff: ignore[invalid-function-name]
        """Give the value.

        Returns
        -------
        value : `float`
            The number.
        """
        return self.value

    def getState(self) -> int:  # ruff: ignore[invalid-function-name]
        """Say whether a switch is on.

        Returns
        -------
        state : `int`
            ``ISS_ON`` or ``ISS_OFF``.
        """
        return PyIndi.ISS_ON if self.is_on else PyIndi.ISS_OFF


class _Vector(list):
    """A fake property: a list of elements with a state."""

    def __init__(self, name: str, elements: list[_Element], state: int = PyIndi.IPS_OK) -> None:
        """Keep the elements."""
        super().__init__(elements)
        self.name = name
        self.state = state

    def getState(self) -> int:  # ruff: ignore[invalid-function-name]
        """Give the property's state.

        Returns
        -------
        state : `int`
            An ``IPS_*`` value.
        """
        return self.state


class _Blob:
    """A fake picture element."""

    def __init__(self, data: bytes) -> None:
        """Keep the bytes."""
        self.data = data

    def getblobdata(self) -> bytes:
        """Give the bytes.

        Returns
        -------
        data : `bytes`
            The picture.
        """
        return self.data


class _Device:
    """A fake camera."""

    def __init__(self, name: str, pixels: int, upload: str = "UPLOAD_CLIENT") -> None:
        """Build the usual properties of a ZWO camera."""
        self.name = name
        self.blob: list[_Blob] | None = None
        side = int(pixels**0.5)
        self.numbers = {
            "CCD_EXPOSURE": _Vector("CCD_EXPOSURE", [_Element("CCD_EXPOSURE_VALUE")]),
            "CCD_CONTROLS": _Vector("CCD_CONTROLS", [_Element("Gain", 120.0), _Element("Offset", 8.0)]),
            "CCD_INFO": _Vector("CCD_INFO", [_Element("CCD_MAX_X", side), _Element("CCD_MAX_Y", side)]),
        }
        self.switches = {
            "UPLOAD_MODE": _Vector(
                "UPLOAD_MODE",
                [
                    _Element(mode, is_on=mode == upload)
                    for mode in ("UPLOAD_CLIENT", "UPLOAD_LOCAL", "UPLOAD_BOTH")
                ],
            )
        }

    def getDeviceName(self) -> str:  # ruff: ignore[invalid-function-name]
        """Give the name.

        Returns
        -------
        name : `str`
            The device name.
        """
        return self.name

    def getNumber(self, name: str) -> _Vector | None:  # ruff: ignore[invalid-function-name]
        """Give a number property.

        Returns
        -------
        vector : `_Vector` or `None`
            The property, if the camera has it.
        """
        return self.numbers.get(name)

    def getSwitch(self, name: str) -> _Vector | None:  # ruff: ignore[invalid-function-name]
        """Give a switch property.

        Returns
        -------
        vector : `_Vector` or `None`
            The property, if the camera has it.
        """
        return self.switches.get(name)

    def getBLOB(self, name: str) -> list[_Blob] | None:  # ruff: ignore[invalid-function-name]
        """Give the picture property.

        Returns
        -------
        blob : `list` or `None`
            The last picture.
        """
        return self.blob if name == "CCD1" else None


class _PictureProperty:
    """A fake BLOB update, as the client library hands it over."""

    def __init__(self, device: str) -> None:
        """Keep the device name."""
        self.device = device

    def getType(self) -> int:  # ruff: ignore[invalid-function-name]
        """Say it is a picture.

        Returns
        -------
        type : `int`
            ``INDI_BLOB``.
        """
        return PyIndi.INDI_BLOB

    def getDeviceName(self) -> str:  # ruff: ignore[invalid-function-name]
        """Give the device.

        Returns
        -------
        name : `str`
            The device name.
        """
        return self.device

    def getName(self) -> str:  # ruff: ignore[invalid-function-name]
        """Give the property.

        Returns
        -------
        name : `str`
            ``CCD1``.
        """
        return "CCD1"


class _Session(IndiInterface):
    """An `IndiInterface` with fake cameras and no server.

    Every message it would send is kept in `log`. An exposure delivers a
    picture at once, but only while pictures are switched on.
    """

    def __init__(self, *devices: _Device) -> None:
        """Put the fake cameras in place of the server's devices."""
        self.config = None
        self.deviceMap = {device.name: device for device in devices}
        self.device_discovery = DeviceDiscovery(self)
        self.camera_controller = CameraController(self)
        self.status = {}
        self._init_runtime_state()
        self.log: list[tuple[Any, ...]] = []
        self.receiving: set[str] = set()
        self.delivers = True
        self.starts = True
        self.announces_only = False
        self.exposures_taken = 0

    def isServerConnected(self) -> bool:  # ruff: ignore[invalid-function-name]
        """Say the server is there.

        Returns
        -------
        connected : `bool`
            `True`.
        """
        return True

    def getDevices(self) -> list[_Device]:  # ruff: ignore[invalid-function-name]
        """Give the fake devices.

        Returns
        -------
        devices : `list`
            The cameras.
        """
        return list(self.deviceMap.values())

    def _ensure_connection(self) -> None:
        """Do nothing: there is no server."""

    def setBLOBMode(self, mode: int, device: str, property: str | None = None) -> None:  # ruff: ignore[invalid-function-name]
        """Keep what was asked about pictures."""
        self.log.append(("blob", mode, device, property))
        if mode == PyIndi.B_ALSO:
            self.receiving.add(device)
        else:
            self.receiving.discard(device)

    def sendNewNumber(self, vector: _Vector) -> None:  # ruff: ignore[invalid-function-name]
        """Take a number, and answer an exposure with a picture."""
        device = next(d for d in self.deviceMap.values() if d.numbers.get(vector.name) is vector)
        self.log.append(("number", device.name, vector.name, tuple(element.value for element in vector)))
        if vector.name == "CCD_EXPOSURE" and device.name in self.receiving:
            if self.announces_only:
                self.updateProperty(_PictureProperty(device.name))
            elif self.delivers:
                self.exposures_taken += 1
                device.blob = [_Blob(b"SIMPLE picture %d" % self.exposures_taken)]
                self.updateProperty(_PictureProperty(device.name))

    def guide_expose(self, exposure_s: float, gain: float | None = None) -> bool:
        """Expose, unless the camera is to refuse.

        Returns
        -------
        success : `bool`
            `False` when `starts` is off.
        """
        return super().guide_expose(exposure_s, gain) if self.starts else False

    def abort_guide_exposure(self) -> bool:
        """Keep an abort.

        Returns
        -------
        success : `bool`
            `True`.
        """
        self.log.append(("abort",))
        return True


def _take(session: _Session, gain: float | None = None, timeout_s: float = 0.3, role: str = "guide") -> Any:
    """Take one picture through the camera driver.

    Returns
    -------
    picture : `CameraPicture`
        The picture.
    """
    return asyncio.run(IndiCameraDriver(session, role=role).capture_picture(0.5, gain, timeout_s))


def _gain_of(device: _Device) -> float:
    """Read a fake camera's gain.

    Returns
    -------
    gain : `float`
        The value.
    """
    return device.numbers["CCD_CONTROLS"][0].value


def test_a_picture_is_received_only_while_asked_and_only_from_the_guide_camera() -> None:
    """Pictures on, expose, pictures off; the main camera is never touched."""
    guide, main = _Device(GUIDE, 1_000_000), _Device(MAIN, 9_000_000)
    session = _Session(main, guide)

    picture = _take(session)

    assert picture.data == b"SIMPLE picture 1" and picture.gain == pytest.approx(120.0)
    assert session.log == [
        ("blob", PyIndi.B_ALSO, GUIDE, "CCD1"),
        ("number", GUIDE, "CCD_EXPOSURE", (0.5,)),
        ("blob", PyIndi.B_NEVER, GUIDE, "CCD1"),
    ]
    assert session.receiving == set()


def test_a_gain_is_set_for_one_picture_and_put_back() -> None:
    """The camera ends with the gain it had."""
    guide = _Device(GUIDE, 1_000_000)
    session = _Session(_Device(MAIN, 9_000_000), guide)

    picture = _take(session, gain=300.0)

    assert picture.gain == pytest.approx(300.0)
    sent_gains = [
        entry[3][0] for entry in session.log if entry[:1] == ("number",) and entry[2] == "CCD_CONTROLS"
    ]
    assert sent_gains == [300.0, 120.0]
    assert _gain_of(guide) == pytest.approx(120.0)


def test_a_picture_that_never_comes_is_a_timeout_and_everything_is_put_back() -> None:
    """The exposure is aborted, the gain restored, pictures switched off."""
    guide = _Device(GUIDE, 1_000_000)
    session = _Session(_Device(MAIN, 9_000_000), guide)
    session.delivers = False

    with pytest.raises(HardwareError) as caught:
        _take(session, gain=300.0)

    assert caught.value.details["reason"] == "picture_timeout"
    assert ("abort",) in session.log
    assert _gain_of(guide) == pytest.approx(120.0)
    assert session.log[-1] == ("blob", PyIndi.B_NEVER, GUIDE, "CCD1")


def test_an_exposure_that_does_not_start_is_not_aborted() -> None:
    """Pictures are still switched off and the gain kept."""
    session = _Session(_Device(MAIN, 9_000_000), _Device(GUIDE, 1_000_000))
    session.starts = False

    with pytest.raises(HardwareError):
        _take(session)

    assert ("abort",) not in session.log
    assert session.log[-1] == ("blob", PyIndi.B_NEVER, GUIDE, "CCD1")


@pytest.mark.parametrize("upload", ["UPLOAD_LOCAL", "UPLOAD_BOTH"])
def test_a_camera_that_would_write_a_file_is_refused(upload: str) -> None:
    """The upload mode is read, never changed."""
    guide = _Device(GUIDE, 1_000_000, upload=upload)
    session = _Session(_Device(MAIN, 9_000_000), guide)

    with pytest.raises(HardwareError, match="upload mode"):
        _take(session)

    assert session.log == []


@pytest.mark.parametrize(
    ("property_name", "element"),
    [("CCD_VIDEO_STREAM", "STREAM_ON"), ("CCD_FAST_TOGGLE", "INDI_ENABLED")],
)
def test_a_streaming_or_repeating_camera_is_refused(property_name: str, element: str) -> None:
    """One exposure command must make one picture."""
    guide = _Device(GUIDE, 1_000_000)
    guide.switches[property_name] = _Vector(property_name, [_Element(element, is_on=True)])
    session = _Session(_Device(MAIN, 9_000_000), guide)

    with pytest.raises(ConflictError):
        _take(session)

    assert session.log == []


def test_a_camera_that_is_exposing_is_refused() -> None:
    """Someone else, such as Ekos, is using it."""
    guide = _Device(GUIDE, 1_000_000)
    guide.numbers["CCD_EXPOSURE"].state = PyIndi.IPS_BUSY
    session = _Session(_Device(MAIN, 9_000_000), guide)

    with pytest.raises(ConflictError):
        _take(session)

    assert session.log == []


def test_the_only_camera_is_not_taken_for_the_guide_camera() -> None:
    """With the guide camera unplugged, the main camera is left alone."""
    session = _Session(_Device(MAIN, 9_000_000))

    with pytest.raises(HardwareError, match="main camera"):
        _take(session)

    assert session.log == []
    assert session.set_guide_pictures(True) is False
    assert session.log == []


def test_a_lone_camera_named_guide_is_used() -> None:
    """Its name says what it is."""
    session = _Session(_Device("Guide Simulator", 1_000_000))

    assert _take(session).data == b"SIMPLE picture 1"


def test_no_camera_and_the_main_role_are_refused() -> None:
    """There is nothing to take a picture with."""
    with pytest.raises(HardwareError, match="No guide camera"):
        _take(_Session())
    with pytest.raises(HardwareError, match="guide camera only"):
        _take(_Session(_Device(GUIDE, 1_000_000)), role="main")


def test_an_older_picture_does_not_answer_a_new_exposure() -> None:
    """Only a picture that arrives after the exposure counts."""
    guide = _Device(GUIDE, 1_000_000)
    session = _Session(_Device(MAIN, 9_000_000), guide)
    _take(session)
    session.delivers = False

    with pytest.raises(HardwareError):
        _take(session)


def test_an_update_without_new_data_does_not_hand_over_the_old_picture() -> None:
    """Some camera drivers report the property before the picture is there."""
    session = _Session(_Device(MAIN, 9_000_000), _Device(GUIDE, 1_000_000))
    assert _take(session).data == b"SIMPLE picture 1"
    session.announces_only = True

    with pytest.raises(HardwareError) as caught:
        _take(session)

    assert caught.value.details["reason"] == "picture_timeout"
    session.announces_only = False
    assert _take(session).data == b"SIMPLE picture 2"


def test_a_picture_update_is_counted_for_its_device() -> None:
    """The client library reports a picture as a property update."""
    session = _Session()

    session.updateProperty(_PictureProperty(GUIDE))
    session.updateProperty(_PictureProperty(GUIDE))

    assert session._picture_counts == {GUIDE: 2}
