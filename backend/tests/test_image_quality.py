"""Purpose: Test what the Image Quality panel is told of the newest picture."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.services.data import image_quality as module
from backend.services.data.image_quality import camera_noise_percent, image_quality

CAMERA = "ZWO ASI 533MM Pro"


def _frame(path: str, exposure_s: float = 60.0, sky: float | None = 6.0, width: float | None = 2.0) -> Any:
    """Make a measured frame record.

    Returns
    -------
    frame : `SimpleNamespace`
        The parts that are read.
    """
    return SimpleNamespace(
        path=path,
        is_spectral=False,
        capture=SimpleNamespace(
            camera=CAMERA, gain=0, offset=10, binning=1, exposure_s=exposure_s, pixel_scale_arcsec=1.9
        ),
        quality=SimpleNamespace(
            sky_glow=sky, star_width_px=width, saturated_star_fraction=0.02, drift_px=None, verdict=None
        ),
    )


@pytest.fixture(autouse=True)
def profile(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Give the camera a read noise of 3.8 electrons at gain 0.

    Returns
    -------
    how : `dict`
        ``kind`` of the read noise, which a test may change.
    """
    how = {"kind": "measured"}

    def sensor_noise_for(gain: int, offset: int, binning: int, clipped_at_zero: bool) -> Any:
        """Give the entry of gain 0.

        Returns
        -------
        entry : `SimpleNamespace` or `None`
            The read noise.
        """
        if gain != 0:
            return None
        noise = SimpleNamespace(value=3.8, provenance=SimpleNamespace(kind=how["kind"]))
        return SimpleNamespace(read_noise_e=noise)

    def camera(**_values: Any) -> Any:
        """Stand in for the library's camera.

        Returns
        -------
        camera : `SimpleNamespace`
            With its profile.
        """
        return SimpleNamespace(profile=SimpleNamespace(sensor_noise_for=sensor_noise_for))

    monkeypatch.setattr(module.Camera, "model_construct", camera)
    return how


def _library(tmp_path: Path, frames: list[Any]) -> Any:
    """Make a library with one target.

    Returns
    -------
    astrometrics : `SimpleNamespace`
        The frames folder and the target.
    """
    target = SimpleNamespace(frames=frames)
    return SimpleNamespace(
        config=SimpleNamespace(get_frames_path=lambda: str(tmp_path)),
        targets=SimpleNamespace(get=lambda name: target if name == "M 81" else None),
    )


def _light(tmp_path: Path, name: str) -> str:
    """Name a light frame of M 81.

    Returns
    -------
    path : `str`
        The file.
    """
    return str(tmp_path / "lights" / "M 81" / "scope" / name)


@pytest.mark.parametrize(
    ("exposure_s", "percent", "is_off"), [(60.0, 2.0, False), (5.0, 21.7, True), (600.0, 0.2, False)]
)
def test_the_camera_noise_of_an_exposure(exposure_s: float, percent: float, is_off: bool) -> None:
    """The read noise counts for less the longer the picture."""
    noise = camera_noise_percent(_frame("a", exposure_s))

    assert noise == pytest.approx(percent, abs=0.1)
    assert (noise > module.CAMERA_NOISE_OFF_PERCENT) is is_off


def test_no_camera_noise_without_a_measured_read_noise(profile: dict[str, str]) -> None:
    """An assumed number, another setting or no sky gives none."""
    assert camera_noise_percent(_frame("a", sky=None)) is None
    other = _frame("a")
    other.capture.gain = 100
    assert camera_noise_percent(other) is None
    profile["kind"] = "assumed"
    assert camera_noise_percent(_frame("a")) is None


def test_the_values_are_those_of_that_picture(tmp_path: Path) -> None:
    """With the width in arcseconds; the places not filled yet stay empty."""
    path = _light(tmp_path, "b.fits")
    library = _library(tmp_path, [_frame(_light(tmp_path, "a.fits"), width=9.0), _frame(path)])

    quality = image_quality(library, path)

    assert (quality.path, quality.star_width_arcsec, quality.camera_noise_percent) == (path, 3.8, 2.0)
    assert (quality.drift_px, quality.verdict) == (None, None)
    assert (quality.saturated_stars_percent, quality.saturated_stars_is_off) == (2.0, False)
    assert not (quality.star_width_is_off or quality.camera_noise_is_off)


@pytest.mark.parametrize(
    ("parts", "is_light"),
    [
        (("darks", "camera", "600.0", "d.fits"), False),
        (("biases", "b.fits"), False),
        (("test.fits",), False),
        (("lights", "M 81", "scope", "new.fits"), True),
    ],
)
def test_only_a_light_frame_can_be_measured(tmp_path: Path, parts: tuple[str, ...], is_light: bool) -> None:
    """A dark has no stars, so no values will ever come for it."""
    library = _library(tmp_path, [])

    assert image_quality(library, str(tmp_path.joinpath(*parts))).is_measurable is is_light


@pytest.mark.parametrize(
    "parts",
    [("lights", "M 81", "scope", "new.fits"), ("Dark", "d.fits"), ("test.fits",), ("lights", "X", "s", "a")],
)
def test_a_picture_without_a_record_has_no_values(tmp_path: Path, parts: tuple[str, ...]) -> None:
    """The picture before never stands in for it."""
    library = _library(tmp_path, [_frame(_light(tmp_path, "a.fits"))])
    path = str(tmp_path.joinpath(*parts))

    quality = image_quality(library, path)

    assert (quality.path, quality.star_width_arcsec, quality.camera_noise_percent) == (path, None, None)


@pytest.mark.parametrize(("share", "is_off"), [(0.05, False), (0.11, True), (None, False)])
def test_many_saturated_stars_are_off(tmp_path: Path, share: float | None, is_off: bool) -> None:
    """A frame measured before the count was kept has no value."""
    path = _light(tmp_path, "a.fits")
    frame = _frame(path)
    frame.quality.saturated_star_fraction = share

    quality = image_quality(_library(tmp_path, [frame]), path)

    assert quality.saturated_stars_is_off is is_off
    assert quality.saturated_stars_percent == (None if share is None else share * 100)


@pytest.mark.parametrize(
    ("verdict", "off"),
    [("out_of_focus", (True, False)), ("drifting", (False, True)), ("good", (False, False))],
)
def test_the_word_says_which_value_is_off(tmp_path: Path, verdict: str, off: tuple[bool, bool]) -> None:
    """The width for focus, the drift for drifting."""
    path = _light(tmp_path, "a.fits")
    frame = _frame(path)
    frame.quality.verdict, frame.quality.drift_px = verdict, 12.0

    quality = image_quality(_library(tmp_path, [frame]), path)

    assert (quality.verdict, quality.drift_px) == (verdict, 12.0)
    assert (quality.star_width_is_off, quality.drift_is_off) == off


def test_a_picture_of_spectra_is_described_by_its_spectrum(monkeypatch: pytest.MonkeyPatch) -> None:
    """The spectrum's own values are given, and none of the stars'."""
    frame = SimpleNamespace(path="/lights/Navi/a.fits", target_id="Navi", is_spectral=True)
    monkeypatch.setattr(module, "_frame_record", lambda _astrometrics, _path: frame)
    check = SimpleNamespace(brightness_percent=81.26, width_px=4.93, drift_px=0.42)
    astrometrics = SimpleNamespace(
        targets=SimpleNamespace(get=lambda name: name),
        processing=SimpleNamespace(spectroscopy=SimpleNamespace(check_frame=lambda _target, _path: check)),
    )

    quality = image_quality(astrometrics, frame.path)

    assert quality.is_spectral
    assert (quality.spectrum_brightness_percent, quality.spectrum_brightness_is_off) == (81.3, True)
    assert (quality.spectrum_width_px, quality.drift_px) == (4.9, 0.4)
    assert quality.star_width_arcsec is None
