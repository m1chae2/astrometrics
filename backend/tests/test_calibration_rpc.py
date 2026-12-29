"""Purpose: Test the ``calibration:measure_sensor_noise`` RPC method.

Description: The method finds the camera the app names, builds a
`CaptureSetting` and hands both to the library's calibration catalog, which
measures the gain and read noise from the flat and bias frames. With
``save`` it calls ``processing.stacking.record_sensor_noise``. The tests
replace the catalog's methods with recording stand-ins, call the method
through the RPC registry, and check the arguments that reach the library and
that the reply is plain JSON.
"""

import asyncio
import json

import pytest

from astrometricslib import Camera, CaptureSetting, ObservatoryConfiguration, Telescope
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from astrometricslib.reports import MeasurementStatus
from backend.container import container
from backend.public_interface import RPC_METHODS
from backend.routers.rpc_router import rpc_registry
from backend.services import subject_resolver
from backend.services.processing import calibration_service
from backend.services.rpc_protocol import serialize_rpc_result

METHOD = "calibration:measure_sensor_noise"


def test_the_method_is_declared_and_served() -> None:
    """The method is in the public interface and has a handler."""
    assert METHOD in RPC_METHODS
    assert METHOD in rpc_registry._handlers


CAMERA = Camera(
    id="Test Camera", name="Test Camera", pixel_size_um=3.76, sensor_width_px=100, sensor_height_px=100
)
"""The camera the stand-in lookup finds."""


EQUIPMENT = ObservatoryConfiguration(
    name="test", telescope=Telescope(id="scope", name="Scope", focal_length_mm=400), camera=CAMERA
)
"""The equipment the camera is used in."""


@pytest.mark.parametrize("save", [False, True])
def test_the_arguments_reach_the_library_and_the_reply_is_json(
    monkeypatch: pytest.MonkeyPatch, save: bool
) -> None:
    """The camera and setting reach the library; the reply is JSON."""
    asked: list[object] = []

    def fake_measure(*arguments: object, **setting: object) -> dict[str, object]:
        """Record the arguments and give a result that measured nothing.

        Returns
        -------
        result : `dict` [`str`, `object`]
            A ``not_measured`` result, shaped like `SensorNoiseMeasurement`.
        """
        asked.extend([*arguments, *([setting] if setting else [])])
        return {"status": MeasurementStatus.NOT_MEASURED.value, "reason": "no flats", "gain_e_per_adu": None}

    monkeypatch.setattr(subject_resolver, "find_camera", lambda astrometrics, name: CAMERA)
    monkeypatch.setattr(calibration_service, "known_configurations", lambda astrometrics: [EQUIPMENT])
    if save:
        monkeypatch.setattr(container.astrometrics.processing.stacking, "record_sensor_noise", fake_measure)
    else:
        monkeypatch.setattr(container.astrometrics.calibration, "measure_sensor_noise", fake_measure)

    parameters = {"camera_id": "test camera", "gain": "0", "offset": 10, "binning": "1x1", "save": save}
    result = serialize_rpc_result(asyncio.run(rpc_registry.execute(METHOD, parameters)))

    if save:
        assert asked == [EQUIPMENT, {"gain": 0, "offset": 10, "binning": 1}]
    else:
        assert asked == [CAMERA, CaptureSetting(camera="Test Camera", gain=0, offset=10, binning=1)]
    assert result["status"] == "not_measured"
    assert result["reason"] == "no flats"
    assert result["gain_e_per_adu"] is None
    json.dumps(result)


def test_a_camera_in_no_equipment_is_still_saved_and_narrowing_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving reads only the camera; a temperature is for the preview."""
    saved: list[ObservatoryConfiguration] = []
    other = CAMERA.model_copy(update={"id": "Other", "name": "Other"})
    monkeypatch.setattr(subject_resolver, "find_camera", lambda astrometrics, name: other)
    monkeypatch.setattr(calibration_service, "known_configurations", lambda astrometrics: [EQUIPMENT])
    monkeypatch.setattr(
        container.astrometrics.processing.stacking,
        "record_sensor_noise",
        lambda configuration, **_: saved.append(configuration),
    )
    parameters = {"camera_id": "Other", "gain": 0, "offset": 10, "save": True}
    asyncio.run(rpc_registry.execute(METHOD, parameters))
    assert [item.camera.name for item in saved] == ["Other"]
    with pytest.raises(InvalidArgumentError, match="with save"):
        asyncio.run(rpc_registry.execute(METHOD, {**parameters, "temperature_c": -10.0}))


def test_an_unknown_camera_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A camera no listed camera matches is refused with a message."""
    monkeypatch.setattr(subject_resolver, "find_camera", lambda astrometrics, name: None)
    with pytest.raises(NotFoundError, match="camera"):
        asyncio.run(rpc_registry.execute(METHOD, {"camera_id": "Nope", "gain": 0, "offset": 10}))


def test_a_missing_camera_is_an_error() -> None:
    """The camera is required, so a call without it is refused."""
    with pytest.raises(InvalidArgumentError, match="camera_id"):
        asyncio.run(rpc_registry.execute(METHOD, {"gain": 0, "offset": 10}))
