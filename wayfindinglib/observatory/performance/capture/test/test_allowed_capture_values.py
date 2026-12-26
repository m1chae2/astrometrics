"""Purpose: Unit tests for `allowed_capture_values`.

Description: Verifies that a camera with a measured profile refuses an
unmeasured gain setting, offset or binning and says which ones were
measured; that a camera with no measured setting accepts and marks the
request; and how filters are checked (refused when the equipment lists
them, noted when only library frames show them).
"""

from types import SimpleNamespace

import pytest

from astrometricslib import CaptureSetting, FilterType
from wayfindinglib.observatory.performance.capture.allowed_capture_values import (
    NOT_MEASURED_NOTE,
    allowed_capture_values,
    usable_offset,
)
from wayfindinglib.test.camera_profile_support import NO_CAMERAS


def _profile(*settings: tuple[str, str, str], generic: bool = False) -> SimpleNamespace:
    """Build a stand-in camera profile.

    Parameters
    ----------
    *settings : `tuple` [`str`, `str`, `str`]
        Gain setting, offset and binning text of each measured entry.
    generic : `bool`, optional
        Whether the profile is the generic fallback.

    Returns
    -------
    profile : `SimpleNamespace`
        An object with the three attributes the module reads.
    """
    return SimpleNamespace(
        camera_name="Test Cam",
        is_generic_fallback=generic,
        sensor_noise=[
            SimpleNamespace(gain=gain, offset=offset, binning=binning) for gain, offset, binning in settings
        ],
    )


def test_a_measured_setting_is_accepted_and_text_becomes_numbers() -> None:
    """A profile's text settings are read as whole numbers and matched."""
    allowed = allowed_capture_values(_profile(("100", "10", "1x1"), ("200", "10", "2x2")))
    assert allowed.settings_measured
    assert allowed.check(100, 10, 1).accepted
    assert allowed.check(200, None, 2).setting_measured is True


@pytest.mark.parametrize(
    ("measured", "offset", "expected"),
    [
        ([("0", "10", "1x1")], 0, 10),
        ([("0", "10", "1x1")], 10, 10),
        ([("0", "0", "1x1"), ("0", "10", "1x1")], 0, 0),
        ([("100", "10", "1x1")], 0, 0),
        ([], 0, 0),
    ],
)
def test_new_frames_use_an_offset_the_camera_may_use(
    measured: list[tuple[str, str, str]], offset: int, expected: int
) -> None:
    """An offset no longer in use is replaced at the same gain only."""
    setting = CaptureSetting(camera="Test Cam", gain=0, offset=offset, binning=1)
    assert usable_offset(allowed_capture_values(_profile(*measured)), setting) == expected


def test_an_unmeasured_setting_is_refused_with_the_measured_list() -> None:
    """An unmeasured combination is refused; the reason lists measured ones."""
    allowed = allowed_capture_values(_profile(("100", "10", "1x1")))
    verdict = allowed.check(gain=300, offset=10, binning=1)
    assert not verdict.accepted
    assert verdict.setting_measured is False
    assert "gain setting 100, offset 10, binning 1" in verdict.reasons[0]


def test_an_unprofiled_camera_accepts_and_marks_the_request() -> None:
    """The generic profile and an empty profile never reject a setting."""
    for profile in (_profile(generic=True), _profile(("100", "10", "1x1"), generic=True), _profile()):
        verdict = allowed_capture_values(profile).check(gain=999, offset=5, binning=3)
        assert verdict.accepted
        assert verdict.setting_measured is False
        assert NOT_MEASURED_NOTE in verdict.notes


def test_a_request_naming_no_setting_has_nothing_to_compare() -> None:
    """With no setting named, setting_measured stays None."""
    verdict = allowed_capture_values(_profile(("100", "10", "1x1"))).check()
    assert verdict.accepted
    assert verdict.setting_measured is None


def test_equipment_filters_refuse_but_library_filters_only_note() -> None:
    """Equipment filters refuse an unlisted filter; library filters note it."""
    equipment = allowed_capture_values(_profile(), ["Ha", "L"])
    assert equipment.filter_source == "equipment"
    assert equipment.check(filter_name=FilterType.Ha).accepted
    assert equipment.check(filter_name=FilterType.LUMINANCE).accepted
    assert not equipment.check(filter_name=FilterType.OIII).accepted
    library = allowed_capture_values(_profile(), [], ["Ha"])
    assert library.filter_source == "library"
    verdict = library.check(filter_name=FilterType.OIII)
    assert verdict.accepted
    assert verdict.notes
    assert library.check(filter_name=FilterType.NONE).notes == []


def test_unknown_filters_are_accepted_with_a_note() -> None:
    """With no filter list the filter is not checked, and it says so."""
    verdict = allowed_capture_values(_profile()).check(filter_name=FilterType.Ha)
    assert verdict.accepted
    assert any("not checked" in note for note in verdict.notes)


def _library() -> SimpleNamespace:
    """Build a library stand-in that holds no camera profiles.

    Returns
    -------
    library : `types.SimpleNamespace`
        An object whose camera-profile call refuses, as a configuration with
        no profiles does, so names are compared as written.
    """
    return SimpleNamespace(config=NO_CAMERAS)


def test_camera_names_match_through_every_spelling() -> None:
    """Case, spaces and punctuation are ignored; other cameras do not match."""
    from wayfindinglib.observatory.performance.capture.allowed_capture_values import camera_names_match

    assert camera_names_match(_library(), "ASI533MM Pro", "asi533mm-pro")
    assert not camera_names_match(_library(), "ASI533MM Pro", "Nikon D5100")


def test_the_filters_for_a_camera_come_from_that_cameras_library_settings() -> None:
    """Only settings of the named camera give filters."""
    from astrometricslib import CaptureSetting
    from wayfindinglib.observatory.performance.capture.allowed_capture_values import (
        allowed_capture_values_for_camera,
    )

    settings = [
        CaptureSetting(camera="Cam A", filter_name="L"),
        CaptureSetting(camera="cam-a", filter_name="Ha"),
        CaptureSetting(camera="Other", filter_name="OIII"),
    ]

    allowed = allowed_capture_values_for_camera(_library(), "Cam A", settings)

    assert allowed.filters == ["Ha", "L"]
    assert allowed.filter_source == "library"
