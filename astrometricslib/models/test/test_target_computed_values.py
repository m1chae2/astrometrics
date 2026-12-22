"""Purpose: Test the values that `FrameRecord` and `Target` work out.

Description: Callers read `FrameRecord.is_spectral` and `Target.exposure_s` so
that they need not work them out. They are not stored, so they must follow the
record. A target's position is always plain ICRS, the form the library stores.
"""

from pathlib import Path

import pytest
from astropy import units as u
from astropy.coordinates import Angle, SkyCoord

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.target import FrameCapture, FrameRecord, Stack, Target
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral


@pytest.mark.parametrize("filter_type", list(FilterType))
def test_is_spectral_agrees_with_the_helper_for_every_filter(filter_type: FilterType) -> None:
    """The property gives the helper's answer for every filter."""
    frame = FrameRecord(path="/frames/lights/M13/Scope/Cam/a.fits", capture=FrameCapture(filter=filter_type))
    assert frame.is_spectral == frame_is_spectral(frame)
    assert frame.is_spectral is (filter_type == FilterType.SPEC)


def test_the_category_follows_the_simbad_type_and_the_id() -> None:
    """A SIMBAD code gives its category; a planet's id gives solar_system."""
    assert Target(id="NGC_7331", catalog={"object_type": "G"})._category == "galaxy"
    assert Target(id="M_13", catalog={"object_type": "GlC"})._category == "cluster"
    assert Target(id="Jupiter")._category == "solar_system"
    assert Target(id="Mystery")._category is None
    assert Target(id="Mystery", catalog={"major_axis": Angle(3, "arcmin")})._category is None


def test_a_position_is_kept_as_plain_icrs() -> None:
    """A position in another frame is turned; its extra parts are left out."""
    place = SkyCoord("16h 41m 41.2s", "+36d 27m 37s")
    target = Target(id="M13", sky=place.galactic)
    assert target.sky.frame.name == "icrs"
    assert target.sky.separation(place).arcsec < 1e-6
    moving = SkyCoord(ra=1 * u.deg, dec=2 * u.deg, pm_ra_cosdec=5 * u.mas / u.yr, pm_dec=5 * u.mas / u.yr)
    target.sky = moving
    assert not target.sky.data.differentials
    assert Target(id="Unsolved").sky is None


def test_the_exposure_is_the_total_of_the_frames() -> None:
    """The total follows the frame list; nothing has to recalculate it."""
    target = Target(id="M13", frames=[FrameRecord(path="a", capture=FrameCapture(exposure_s=30.0))])
    target.frames.append(FrameRecord(path="b", capture=FrameCapture(exposure_s=12.5)))
    assert target.exposure_s == pytest.approx(42.5)
    assert target.model_dump(by_alias=True)["exposureS"] == pytest.approx(42.5)
    assert Target(id="Empty").exposure_s == 0


def test_stack_pictures_list_the_existing_fits_pictures_processed_first(tmp_path: Path) -> None:
    """Only the files on disk are listed: processed first, then color."""
    stack = tmp_path / "M13_L.fits"
    result = Stack(configuration_id="Cam@300mm", stacked_image=str(stack))
    assert result.pictures == []
    color = tmp_path / "M13_L_color_preview.fits"
    color.write_bytes(b"x")
    assert result.pictures == [str(color)]
    processed = tmp_path / "M13_L_processed.fits"
    processed.write_bytes(b"x")
    assert result.pictures == [str(processed), str(color)]
    assert Stack(configuration_id="none").pictures == []


def test_a_target_survives_a_dump_and_a_read() -> None:
    """A target read from its own JSON is equal to the first one."""
    target = Target(
        id="M57",
        name="Ring Nebula",
        sky=SkyCoord(283.396, 33.029, unit="deg"),
        catalog={"object_type": "PN", "major_axis": Angle(1.153, "arcmin")},
        frames=[FrameRecord(path="/frames/lights/M57/S/C/a.fits")],
    )
    text = target.model_dump_json(by_alias=True)
    assert Target.model_validate_json(text) == target
    assert "isSpectral" not in text


def test_the_internal_frame_name_follows_the_target_and_the_lights_path() -> None:
    """The method takes a path or a frame."""
    path = "/data/lights/M13/Scope/Cam/frame_001.fits"
    target = Target(id="M13")
    assert target._frame_subject_id(path) == "M13/Scope/Cam/frame_001.fits"
    assert target._frame_subject_id(FrameRecord(path=path)) == target._frame_subject_id(path)


def test_a_record_in_the_new_form_keeps_its_stacks_and_filters() -> None:
    """A record that already has `stacks` loads them unchanged."""
    target = Target.model_validate({
        "id": "M 13",
        "stacks": [{"configurationId": "A@2mm", "filter": "Star Analyzer 200"}],
    })

    assert [(stack.target_id, stack.configuration_id, stack.filter) for stack in target.stacks] == [
        ("M 13", "A@2mm", "Star Analyzer 200")
    ]
