"""Purpose: Check what is read from one new picture of a spectrum.

Description: `check_spectral_frame` gives the brightness of the brightest
star's spectrum (in percent of the camera's limit), its width across (in
pixels) and how far the star has moved since the first frame of the session.
These tests write small FITS frames with one star and its spectrum, made with
known values: a zero order, a streak below it where the camera's settings put
it, and a flat sky with noise. Each test checks one rule: the values match
the ones the frame was made with, the frame's own camera decides the
settings, a long pause or another capture setting starts a new session, the
drift counts from the first frame that shows the star, a star near the edge
is still found, a dot that cannot be the star gives no values, a file is read
again only when it changes, and the caller's drivers are used.
"""

import math
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.testing import astrometrics_with_drivers
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import NotFoundError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectral_frame_check import SpectralFrameCheck
from astrometricslib.models.target import FrameCapture, FrameRecord, Target
from astrometricslib.pipelines.spectroscopy import frame_check
from astrometricslib.pipelines.spectroscopy.frame_check import check_spectral_frame
from astrometricslib.pipelines.stacking.live_check import DRIFT_GAP_SECONDS
from astrometricslib.test.synthetic.spectral_frame import SATURATION_ADU, make_spectral_frame

CAMERA = "ZWO ASI533MM Pro"
"""A camera whose shipped settings put the streak below the zero order."""

CLIP_CEILING_ADU = 65532.0
"""The highest value this camera stores, from its shipped settings."""

SHAPE = (880, 200)
"""Rows and columns: tall enough for the whole streak, and no larger."""

STAR = (100.0, 100.0)
"""The zero order's ``(x, y)``, clear of the edge the star finder skips."""

SKY_ADU = 150.0
NOISE_ADU = 5.0
NIGHT_START_UNIX = 1_700_000_000.0


@pytest.fixture(autouse=True)
def camera_in_use(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make the test camera the one in use, and forget the frames read before.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Puts the camera in place for one test.

    Yields
    ------
    None
        Control, while the test runs.
    """
    monkeypatch.setattr(AppConfiguration, "get_primary_camera_name", lambda self: CAMERA)
    frame_check._read.cache_clear()
    yield
    frame_check._read.cache_clear()


def _write_frame(
    path: Path,
    star: tuple[float, float] = STAR,
    *,
    continuum_adu: float = 1.0e5,
    sigma_px: float = 2.5,
    angle_deg: float = 0.0,
) -> str:
    """Write a spectral frame with one star and its streak.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write it.
    star : `tuple` [`float`, `float`], optional
        The zero order's ``(x, y)``.
    continuum_adu : `float`, optional
        The light of the streak in one row, in ADU.
    sigma_px : `float`, optional
        The streak's width across, as a standard deviation in pixels.
    angle_deg : `float`, optional
        The streak's tilt from straight down.

    Returns
    -------
    path : `str`
        The file written.
    """
    x, y = star
    rows, columns = SHAPE
    # The generator draws a streak to the right. It is drawn with x and y
    # swapped and then turned, so that the streak runs down.
    drawn = make_spectral_frame(
        zero_order_xy=(y, x),
        angle_deg=angle_deg,
        trail_length_px=750,
        trace_sigma_px=sigma_px,
        continuum_adu=continuum_adu,
        lines=(),
        zero_order_flux_adu=2.0e6,
        sky_adu=0.0,
        shape=(columns, rows),
        add_noise=False,
    ).image.T.copy()
    # A real streak starts some way below its star (334 pixels on this
    # camera); the generator starts it at the star.
    drawn[max(int(y) + 12, 0) : max(int(y) + 325, 0), :] = 0.0
    noise = np.random.default_rng(1).normal(0.0, NOISE_ADU, SHAPE)
    pixels = np.clip(drawn + SKY_ADU + noise, 0.0, SATURATION_ADU)
    fits.PrimaryHDU(pixels.astype(np.float32)).writeto(path, overwrite=True)
    return str(path)


def _write_empty_sky(path: Path, noise_adu: float = NOISE_ADU) -> str:
    """Write a frame of sky with no star, as under cloud.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write it.
    noise_adu : `float`, optional
        The scatter of the sky. With none the frame is flat, which is quick to
        search.

    Returns
    -------
    path : `str`
        The file written.
    """
    sky = SKY_ADU + np.random.default_rng(2).normal(0.0, noise_adu, SHAPE)
    fits.PrimaryHDU(sky.astype(np.float32)).writeto(path)
    return str(path)


@pytest.fixture
def frames_read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the file of each frame that is read from the disk.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Puts the recording in place for one test.

    Returns
    -------
    paths : `list` [`str`]
        One entry for each reading, in order.
    """
    paths: list[str] = []
    real_image = frame_check.AstrometricsImage

    def recorded_image(path: str) -> Any:
        """Record one reading, then open the file as usual.

        Returns
        -------
        image : `AstrometricsImage`
            The image.
        """
        paths.append(path)
        return real_image(path)

    monkeypatch.setattr(frame_check, "AstrometricsImage", recorded_image)
    return paths


def _record(path: str, seconds: float = 0.0, **capture: Any) -> FrameRecord:
    """Make the record of a frame.

    Parameters
    ----------
    path : `str`
        The frame's file.
    seconds : `float`, optional
        When it was taken, in seconds after the night's first frame.
    **capture
        Capture settings that differ from the usual ones.

    Returns
    -------
    frame : `FrameRecord`
        The record.
    """
    settings = {"filter": "Star Analyzer 200", "camera": CAMERA, "exposure_s": 30.0, "gain": 0, **capture}
    return FrameRecord(path=path, capture=FrameCapture(started_at=NIGHT_START_UNIX + seconds, **settings))


def _target(*frames: FrameRecord) -> Target:
    """Make a target that holds the given frames.

    Parameters
    ----------
    *frames : `FrameRecord`
        The frames.

    Returns
    -------
    target : `Target`
        The target.
    """
    return Target(id="Vega", frames=list(frames))


def _expected_brightness_percent(continuum_adu: float, sigma_px: float) -> float:
    """Work out the brightness of a streak as it was made.

    Parameters
    ----------
    continuum_adu : `float`
        The light of the streak in one row.
    sigma_px : `float`
        The streak's width across, as a standard deviation.

    Returns
    -------
    percent : `float`
        The middle pixel of the streak, sky included, in percent of the
        camera's limit.
    """
    middle_pixel_fraction = math.erf(0.5 / (math.sqrt(2.0) * sigma_px))
    return 100.0 * (SKY_ADU + continuum_adu * middle_pixel_fraction) / CLIP_CEILING_ADU


def _expected_width_px(sigma_px: float) -> float:
    """Work out the full width at half maximum of a streak as it was made.

    Parameters
    ----------
    sigma_px : `float`
        The streak's width across, as a standard deviation.

    Returns
    -------
    width : `float`
        The width in pixels, with the blur of the pixels themselves (a
        variance of one twelfth of a pixel).
    """
    return 2.355 * math.sqrt(sigma_px**2 + 1.0 / 12.0)


@pytest.mark.parametrize(
    ("continuum_adu", "sigma_px"), [(1.0e5, 2.5), (4.0e4, 2.5), (1.0e5, 2.0), (1.0e5, 3.5)]
)
def test_a_frame_gives_the_brightness_and_width_it_was_made_with(
    tmp_path: Path, continuum_adu: float, sigma_px: float
) -> None:
    """Verify the values of a first frame, with the star's dot not counted."""
    path = _write_frame(tmp_path / "first.fits", continuum_adu=continuum_adu, sigma_px=sigma_px)
    # The dot is over twice as bright as the streak, so counting it would show.
    dot_percent = 100.0 * fits.getdata(path, memmap=False).max() / CLIP_CEILING_ADU
    assert dot_percent > 2.0 * _expected_brightness_percent(continuum_adu, sigma_px)

    check = check_spectral_frame(_target(_record(path)), path)

    assert check.brightness_percent == pytest.approx(
        _expected_brightness_percent(continuum_adu, sigma_px), rel=0.01
    )
    assert check.width_px == pytest.approx(_expected_width_px(sigma_px), abs=0.15)
    assert check.drift_px == pytest.approx(0.0)


@pytest.mark.parametrize("angle_deg", [3.0, -3.0])
def test_a_tilted_spectrum_is_followed(tmp_path: Path, angle_deg: float) -> None:
    """Verify that the tilt is measured before the streak is read.

    At 3 degrees the streak starts 17 pixels to the side of a straight line
    down from the star, which is outside the reading box.
    """
    path = _write_frame(tmp_path / "tilted.fits", angle_deg=angle_deg)

    check = check_spectral_frame(_target(_record(path)), path)

    assert check.brightness_percent == pytest.approx(_expected_brightness_percent(1.0e5, 2.5), rel=0.01)
    assert check.width_px == pytest.approx(_expected_width_px(2.5), abs=0.15)


@pytest.mark.parametrize("camera_of_the_default", [None, "Nikon D5300", "ZWO ASI120MC-S"])
def test_the_frames_own_camera_decides_the_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, camera_of_the_default: str | None
) -> None:
    """Verify that the default configuration's camera is not used."""
    monkeypatch.setattr(AppConfiguration, "get_primary_camera_name", lambda self: camera_of_the_default)
    path = _write_frame(tmp_path / "first.fits")

    check = check_spectral_frame(_target(_record(path)), path)

    assert check.brightness_percent == pytest.approx(_expected_brightness_percent(1.0e5, 2.5), rel=0.01)
    assert check.width_px == pytest.approx(_expected_width_px(2.5), abs=0.15)


def test_the_kept_answer_belongs_to_the_camera(tmp_path: Path, frames_read: list[str]) -> None:
    """Verify that a frame read for one camera is read again for another."""
    path = _write_frame(tmp_path / "frame.fits")

    for_this_camera = check_spectral_frame(_target(_record(path)), path)
    # This camera has no grating, so no spectrum can be where one must be.
    for_another = check_spectral_frame(_target(_record(path, camera="ZWO ASI120MC-S")), path)

    assert for_this_camera.brightness_percent is not None
    assert for_another == SpectralFrameCheck()
    assert len(frames_read) == 2


def test_a_missing_file_of_a_frame_raises_not_found(tmp_path: Path) -> None:
    """Verify the library's error, directly and through the public call."""
    path = str(tmp_path / "gone.fits")
    target = _target(_record(path))

    with pytest.raises(NotFoundError):
        check_spectral_frame(target, path)
    with pytest.raises(NotFoundError):
        astrometrics_with_drivers().processing.spectroscopy.check_frame(target, path)


@pytest.mark.parametrize("edge_star", [(STAR[0], 40.0), (STAR[0], 5.0), (40.0, STAR[1])])
def test_a_star_near_the_edge_is_still_found(tmp_path: Path, edge_star: tuple[float, float]) -> None:
    """Verify the drift and brightness of a star the finder would skip."""
    first = _write_frame(tmp_path / "first.fits")
    second = _write_frame(tmp_path / "second.fits", edge_star)

    check = check_spectral_frame(_target(_record(first), _record(second, 60.0)), second)

    moved = math.dist(STAR, edge_star)
    assert check.drift_px == pytest.approx(moved, abs=0.5)
    assert check.brightness_percent == pytest.approx(_expected_brightness_percent(1.0e5, 2.5), rel=0.01)


@pytest.mark.parametrize(
    "star",
    [(STAR[0], -40.0), (STAR[0], 840.0)],
    ids=["star above the frame", "spectrum below the frame"],
)
def test_a_star_that_cannot_be_read_gives_no_values_and_no_drift(
    tmp_path: Path, star: tuple[float, float]
) -> None:
    """Verify that no other dot is reported in the star's place."""
    first = _write_frame(tmp_path / "first.fits")
    second = _write_frame(tmp_path / "second.fits", star)

    check = check_spectral_frame(_target(_record(first), _record(second, 60.0)), second)

    assert check == SpectralFrameCheck()


def test_a_spectrum_that_runs_off_the_frame_gives_no_brightness(tmp_path: Path) -> None:
    """Verify that a cut spectrum's brightness is left out, not its drift."""
    first = _write_frame(tmp_path / "first.fits")
    # The spectrum now ends below the frame's last row.
    second = _write_frame(tmp_path / "second.fits", (STAR[0], 200.0))

    check = check_spectral_frame(_target(_record(first), _record(second, 60.0)), second)

    assert check.brightness_percent is None
    assert check.width_px == pytest.approx(_expected_width_px(2.5), abs=0.15)
    assert check.drift_px == pytest.approx(100.0, abs=0.5)


def test_a_bright_knot_on_a_streak_is_not_taken_for_the_star(tmp_path: Path) -> None:
    """Verify that a dot with a brighter streak running through it is refused.

    This is a point on the streak of a star above the frame. It has some light
    where its own spectrum would be (a bright star's second order), so only
    the streak beside it shows that it is no star.
    """
    path = _write_frame(tmp_path / "knot.fits", (STAR[0], 300.0), continuum_adu=5.0e3)
    streak = make_spectral_frame(
        zero_order_xy=(-130.0, STAR[0]),
        angle_deg=0.0,
        trail_length_px=750,
        continuum_adu=1.0e5,
        lines=(),
        zero_order_flux_adu=0.0,
        sky_adu=0.0,
        shape=(SHAPE[1], SHAPE[0]),
        add_noise=False,
    ).image.T
    pixels = fits.getdata(path, memmap=False) + streak
    fits.PrimaryHDU(pixels.astype(np.float32)).writeto(path, overwrite=True)

    assert check_spectral_frame(_target(_record(path)), path) == SpectralFrameCheck()


def test_a_second_frame_gives_how_far_the_star_moved(tmp_path: Path) -> None:
    """Verify the drift from the session's first frame."""
    first = _write_frame(tmp_path / "first.fits")
    second = _write_frame(tmp_path / "second.fits", (STAR[0] + 6.0, STAR[1] + 8.0))
    target = _target(_record(first), _record(second, 60.0))

    assert check_spectral_frame(target, first).drift_px == pytest.approx(0.0)
    assert check_spectral_frame(target, second).drift_px == pytest.approx(10.0, abs=0.2)


def test_frames_close_together_stay_one_session(tmp_path: Path) -> None:
    """Verify that the drift counts from the first frame of a long session.

    Each frame follows the one before by exactly the longest gap allowed, so
    the whole run is twice that gap and is still one session.
    """
    gap = resolve(DRIFT_GAP_SECONDS).value
    paths = [
        _write_frame(tmp_path / f"{index}.fits", (STAR[0] + 3.0 * index, STAR[1] + 4.0 * index))
        for index in range(3)
    ]
    target = _target(*(_record(path, index * gap) for index, path in enumerate(paths)))

    assert check_spectral_frame(target, paths[2]).drift_px == pytest.approx(10.0, abs=0.2)


def test_a_long_pause_starts_a_new_session(tmp_path: Path) -> None:
    """Verify that the drift starts again after a pause."""
    gap = resolve(DRIFT_GAP_SECONDS).value
    before = _write_frame(tmp_path / "before.fits")
    after = _write_frame(tmp_path / "after.fits", (STAR[0] + 20.0, STAR[1]))
    later = _write_frame(tmp_path / "later.fits", (STAR[0] + 20.0, STAR[1] + 5.0))
    target = _target(_record(before), _record(after, gap + 1.0), _record(later, gap + 61.0))

    assert check_spectral_frame(target, after).drift_px == pytest.approx(0.0)
    assert check_spectral_frame(target, later).drift_px == pytest.approx(5.0, abs=0.2)


@pytest.mark.parametrize("other_setting", [{"exposure_s": 60.0}, {"gain": 100}])
def test_another_capture_setting_has_its_own_session(tmp_path: Path, other_setting: dict[str, float]) -> None:
    """Verify that drift is only counted between frames taken the same way."""
    first = _write_frame(tmp_path / "first.fits")
    other = _write_frame(tmp_path / "other.fits", (STAR[0] + 20.0, STAR[1]))
    third = _write_frame(tmp_path / "third.fits", (STAR[0], STAR[1] + 5.0))
    target = _target(_record(first), _record(other, 60.0, **other_setting), _record(third, 120.0))

    assert check_spectral_frame(target, other).drift_px == pytest.approx(0.0)
    assert check_spectral_frame(target, third).drift_px == pytest.approx(5.0, abs=0.2)


def test_the_drift_counts_from_the_first_frame_that_shows_the_star(tmp_path: Path) -> None:
    """Verify that clouded and missing frames at the start are passed over."""
    cloud = _write_empty_sky(tmp_path / "cloud.fits")
    second = _write_frame(tmp_path / "second.fits")
    third = _write_frame(tmp_path / "third.fits", (STAR[0] + 6.0, STAR[1] + 8.0))
    target = _target(
        _record(str(tmp_path / "gone.fits")),
        _record(cloud, 60.0),
        _record(second, 120.0),
        _record(third, 180.0),
    )

    assert check_spectral_frame(target, second).drift_px == pytest.approx(0.0)
    assert check_spectral_frame(target, third).drift_px == pytest.approx(10.0, abs=0.2)


def test_only_a_few_frames_are_read_to_find_the_first_star(tmp_path: Path, frames_read: list[str]) -> None:
    """Verify that a long clouded start does not read the whole night."""
    clouded = [_write_empty_sky(tmp_path / f"cloud{index}.fits", noise_adu=0.0) for index in range(8)]
    clear = _write_frame(tmp_path / "clear.fits")
    target = _target(*(_record(path, 60.0 * index) for index, path in enumerate([*clouded, clear])))

    check = check_spectral_frame(target, clear)

    assert check.drift_px is None
    assert check.brightness_percent is not None
    # The frame itself, and the session's first five.
    assert frames_read == [clear, *clouded[:5]]


def test_a_frame_that_is_not_spectral_gives_no_values(tmp_path: Path) -> None:
    """Verify that a picture taken without the grating is not read."""
    path = _write_frame(tmp_path / "direct.fits")

    check = check_spectral_frame(_target(_record(path, filter="Luminance")), path)

    assert check == SpectralFrameCheck()


def test_a_path_the_target_does_not_have_gives_no_values(tmp_path: Path) -> None:
    """Verify that only the target's own frames are read."""
    own = _write_frame(tmp_path / "own.fits")
    other = _write_frame(tmp_path / "other.fits")

    assert check_spectral_frame(_target(_record(own)), other) == SpectralFrameCheck()


def test_a_frame_with_no_star_gives_no_values(tmp_path: Path) -> None:
    """Verify that a picture of empty sky, as under cloud, gives nothing."""
    path = _write_empty_sky(tmp_path / "sky.fits")

    assert check_spectral_frame(_target(_record(path)), path) == SpectralFrameCheck()


def test_a_file_is_read_again_only_when_it_changes(tmp_path: Path, frames_read: list[str]) -> None:
    """Verify that a new file at the same path is not answered from memory."""
    path = _write_frame(tmp_path / "frame.fits", continuum_adu=1.0e5)
    target = _target(_record(path))

    before = check_spectral_frame(target, path)
    assert check_spectral_frame(target, path) == before
    assert len(frames_read) == 1

    changed_ns = os.stat(path).st_mtime_ns + 1_000_000_000
    _write_frame(tmp_path / "frame.fits", continuum_adu=4.0e4)
    os.utime(path, ns=(changed_ns, changed_ns))
    after = check_spectral_frame(target, path)

    assert len(frames_read) == 2
    assert after.brightness_percent == pytest.approx(_expected_brightness_percent(4.0e4, 2.5), rel=0.01)


def test_the_callers_drivers_are_passed_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that each frame is read with the drivers the caller chose."""
    used: list[Drivers] = []

    class _RecordingPipeline(frame_check.SpectroscopyPipeline):
        """The real pipeline, with the drivers it was given recorded."""

        def __init__(self, *arguments: Any, **keywords: Any) -> None:
            """Record the drivers, then build the real pipeline."""
            used.append(keywords["drivers"])
            super().__init__(*arguments, **keywords)

    monkeypatch.setattr(frame_check, "SpectroscopyPipeline", _RecordingPipeline)
    first = _write_frame(tmp_path / "first.fits")
    second = _write_frame(tmp_path / "second.fits")
    target = _target(_record(first), _record(second, 60.0))
    reddening = object()
    drivers = Drivers(reddening=reddening)

    check_spectral_frame(target, second, drivers)

    # One reading for the frame, one for the session's first frame.
    assert used == [drivers, drivers]

    used.clear()
    frame_check._read.cache_clear()
    library = astrometrics_with_drivers(reddening_driver=reddening)
    check = library.processing.spectroscopy.check_frame(target, second)

    assert [chosen.reddening for chosen in used] == [reddening, reddening]
    assert check.brightness_percent is not None
