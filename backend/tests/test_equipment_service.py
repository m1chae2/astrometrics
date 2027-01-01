"""Purpose: Test how the equipment service chooses a configuration.

Description: The screens choose a camera or a telescope on its own; the
library puts a whole observatory configuration in use. These tests give
`EquipmentService` a stand-in observatory and stand-in stored
configurations and check which configuration it makes the default, that a
choice no stored configuration has returns `False`, and that bad limits come
back as `ValueError`.
"""

from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import create_autospec

import pytest

from astrometricslib import Camera, ObservatoryConfiguration, Telescope
from astrometricslib.api.equipment import Equipment
from astrometricslib.exceptions import ConfigurationError, InvalidArgumentError
from backend.services.observatory.equipment_service import EquipmentService
from wayfindinglib._internal.observatory import ObservatoryCapability
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.observatory.equipment import EquipmentControl
from wayfindinglib.api.observatory.safety import SafetyControl
from wayfindinglib.observatory.control.capability_promotion import SafetyModeResult


def _configuration(
    identifier: str, camera: str, telescope: str, **fields: object
) -> ObservatoryConfiguration:
    """Build a stored configuration of one camera on one telescope.

    Parameters
    ----------
    identifier : `str`
        Its id.
    camera : `str`
        The camera's name.
    telescope : `str`
        The telescope's name.
    **fields
        Other fields.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        The configuration.
    """
    return ObservatoryConfiguration(
        id=identifier,
        telescope=Telescope(id=telescope, name=telescope, focal_length_mm=400.0),
        camera=Camera(id=camera, name=camera, pixel_size_um=3.76, sensor_width_px=10, sensor_height_px=10),
        **fields,
    )


MONO_REFRACTOR = _configuration("mono-refractor", "Mono Camera", "Refractor")
COLOR_REFRACTOR = _configuration("color-refractor", "Color Camera", "Refractor")
COLOR_LENS = _configuration("color-lens", "Color Camera", "Lens", valid_from=date(2026, 1, 1))


def _service(active: ObservatoryConfiguration | None) -> tuple[EquipmentService, Any, Any]:
    """Build the service over stand-ins, with one configuration in use.

    Parameters
    ----------
    active : `ObservatoryConfiguration` or `None`
        The default configuration.

    Returns
    -------
    service, observatory, configurations : `EquipmentService`, `Any`, `Any`
        The service and its two stand-ins.
    """
    observatory = create_autospec(Observatory, instance=True)
    observatory.equipment = create_autospec(EquipmentControl, instance=True)
    observatory.safety = create_autospec(SafetyControl, instance=True)
    everything = {item.id: item for item in (MONO_REFRACTOR, COLOR_REFRACTOR, COLOR_LENS)}
    configurations = create_autospec(Equipment, instance=True)
    configurations.query.side_effect = lambda **arguments: list(everything.values())
    configurations.get.side_effect = everything.get
    configurations.get_default.return_value = active
    return EquipmentService(observatory, configurations=configurations), observatory, configurations


def test_a_new_camera_keeps_the_telescope_in_use() -> None:
    """The color camera stays on the refractor, not the lens."""
    service, _, configurations = _service(MONO_REFRACTOR)
    assert service.set_active_camera("color camera") is True
    configurations.set_default.assert_called_once_with(COLOR_REFRACTOR)


def test_a_new_telescope_may_bring_another_camera() -> None:
    """Only the color camera is used on the lens, so the camera changes too."""
    service, _, configurations = _service(MONO_REFRACTOR)
    assert service.set_active_telescope("Lens") is True
    configurations.set_default.assert_called_once_with(COLOR_LENS)


def test_a_choice_no_configuration_has_is_refused() -> None:
    """A camera no stored configuration has returns `False`."""
    service, _, configurations = _service(MONO_REFRACTOR)
    assert service.set_active_camera("No Such Camera") is False
    configurations.set_default.assert_not_called()


def test_bad_limits_come_back_as_value_errors() -> None:
    """A refused limit, or a key that is not a limit, raises `ValueError`."""
    service, observatory, _ = _service(MONO_REFRACTOR)
    observatory.equipment.update_settings.side_effect = InvalidArgumentError("minimum above maximum")
    with pytest.raises(ValueError, match="minimum above maximum"):
        service.set_active_telescope("Refractor", {"min_altitude_deg": 80.0, "max_altitude_deg": 10.0})


def test_the_configurations_list_names_the_default() -> None:
    """The list has every stored configuration and the id of the active one."""
    service, _, _ = _service(COLOR_REFRACTOR)
    choices = service.list_configurations()
    assert choices["default_id"] == "color-refractor"
    assert [item["id"] for item in choices["configurations"]] == [
        "mono-refractor",
        "color-refractor",
        "color-lens",
    ]
    assert choices["configurations"][2] == {
        "id": "color-lens",
        "name": "",
        "camera": "Color Camera",
        "telescope": "Lens",
        "focal_length_mm": 400,
    }
    assert _service(None)[0].list_configurations()["default_id"] is None


def test_the_chosen_default_is_saved() -> None:
    """Choosing the default in Settings makes that configuration active."""
    service, _, configurations = _service(MONO_REFRACTOR)
    assert service.set_default_configuration("color-lens") is True
    configurations.set_default.assert_called_once_with(COLOR_LENS)
    assert service.set_default_configuration("no-such-id") is False


def test_the_telescope_in_use_shows_its_limits_without_asking_a_device() -> None:
    """The screens ask on a timer, so no device may be read for it."""
    service, observatory, _ = _service(MONO_REFRACTOR)
    observatory.equipment.get_settings.return_value.model_dump.return_value = {
        "min_altitude_deg": 25.0,
        "flip_hour_angle_deg": 10.0,
    }
    telescope = service.get_active_telescope()
    shown = (telescope.id, telescope.min_altitude_deg, telescope.flip_hour_angle_deg)
    assert shown == ("Refractor", 25.0, 10.0)
    observatory.get_status.assert_not_called()


def _policy(**states: str) -> SimpleNamespace:
    """Build a status whose policy has these states.

    Returns
    -------
    status : `types.SimpleNamespace`
        As `observatory.get_status(parts=["safety"])` answers.
    """
    entries = [SimpleNamespace(capability=name, state=state) for name, state in states.items()]
    return SimpleNamespace(
        safety=SimpleNamespace(delegation_policy=SimpleNamespace(capability_delegations=entries))
    )


def test_taking_control_shadows_only_what_is_still_handed_over() -> None:
    """A capability the app already commands is not given up in between."""
    service, observatory, _ = _service(MONO_REFRACTOR)
    observatory.get_status.return_value = _policy(MOUNT_CONTROL="AUTHORITATIVE", AUTOGUIDING="AUTHORITATIVE")
    guider = ObservatoryCapability.AUTOFOCUS
    observatory.safety.set_mode.side_effect = [
        SafetyModeResult(rejected={guider: "no focus model"}),
        SafetyModeResult(rejected={guider: "not shadowed"}),
    ]

    outcome = service.enter_controller_mode("why", shadow_first=True)

    shadow, control = observatory.safety.set_mode.call_args_list
    assert shadow.args == ("shadow",)
    assert shadow.kwargs == {"capabilities": ["PLATE_SOLVE_ALIGNMENT", "AUTOFOCUS"], "reason": "why"}
    assert (control.args, control.kwargs) == (("control",), {"reason": "why"})
    assert outcome["rejected"] == {"AUTOFOCUS": "no focus model"}


def test_the_app_allows_commands_over_a_saved_watch_only_choice() -> None:
    """A capability that was allowed already is not reported as off."""
    service, observatory, _ = _service(MONO_REFRACTOR)
    observatory.get_status.return_value = _policy(MOUNT_CONTROL="AUTHORITATIVE", AUTOFOCUS="AUTHORITATIVE")
    observatory.safety.set_mode.side_effect = [
        SafetyModeResult(),
        SafetyModeResult(rejected={ObservatoryCapability.AUTOFOCUS: "allowed already"}),
    ]

    outcome = service.enter_controller_mode("why", shadow_first=True)

    assert outcome["rejected"] == {}
    assert outcome["applied"] == {"AUTOFOCUS": "AUTHORITATIVE"}


def test_allowing_commands_that_cannot_be_saved_is_only_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    """A backend that cannot write the choice still starts."""
    service, observatory, _ = _service(MONO_REFRACTOR)
    observatory.get_status.return_value = _policy()
    observatory.safety.set_mode.side_effect = ConfigurationError("locked")

    service.allow_commands()

    assert "could not be allowed" in caplog.text
