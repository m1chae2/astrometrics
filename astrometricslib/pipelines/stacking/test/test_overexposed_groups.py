"""Purpose: Check that an overexposed group does not spoil the stack.

Description: A bright star's spectrum is often shot at several exposure
lengths, because the long ones clip it. These tests make raw frames of one
star and its spectrum at two lengths, with known light, and give the stack
runner one prepared stack for each length. The stack of the long group is
scaled, as Siril does, and holds a few pixels brighter than its ceiling,
as the 3 s group of Vega did. The combined picture must show the known light
all along the spectrum. The last test checks what counts as overexposed.
"""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import FrameCapture, FrameRecord
from astrometricslib.pipelines.spectroscopy import frame_check
from astrometricslib.pipelines.stacking import stack_runner
from astrometricslib.pipelines.stacking.post_processing import exposure_group_report
from astrometricslib.pipelines.stacking.processing.exposure_groups import ExposureGroup
from astrometricslib.test.synthetic.spectral_frame import make_spectral_frame

CAMERA = "ZWO ASI533MM Pro"
CEILING_ADU = 65532.0
SHAPE = (880, 200)
SHORT_S, LONG_S = 0.5, 5.0
SKY_ADU = 150.0
VEGA_SCALE = 0.916
"""What the stacker multiplied the 3 s group of Vega by."""


@pytest.fixture(autouse=True)
def camera_in_use(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make the test camera the one in use, and forget the frames read before.

    Yields
    ------
    None
        Control, while the test runs.
    """
    monkeypatch.setattr(AppConfiguration, "get_primary_camera_name", lambda self: CAMERA)
    frame_check._read.cache_clear()
    yield
    frame_check._read.cache_clear()


def light_per_second() -> np.ndarray:
    """Draw a star and the streak below it, as the light of one second.

    Returns
    -------
    light : `numpy.ndarray`
        ADU per second, without sky. The streak peaks near 30,000, so it is
        whole at 0.5 s and clipped at 5 s.
    """
    drawn = make_spectral_frame(
        zero_order_xy=(100.0, 100.0),
        trail_length_px=750,
        trace_sigma_px=2.5,
        continuum_adu=2.0e5,
        lines=(),
        zero_order_flux_adu=2.0e6,
        sky_adu=0.0,
        shape=(SHAPE[1], SHAPE[0]),
        add_noise=False,
    ).image.T.copy()
    # A real streak starts some way below its star, and fades toward the red.
    drawn[112:425, :] = 0.0
    drawn[425:, :] *= np.linspace(1.0, 0.03, SHAPE[0] - 425)[:, np.newaxis]
    return drawn


def write_group(
    folder: Path,
    light: np.ndarray,
    exposure_s: float,
    count: int,
    sky_adu: float = SKY_ADU,
    unsteadiness: float = 0.0,
) -> ExposureGroup:
    """Write the raw frames of one exposure length.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where the files go.
    light : `numpy.ndarray`
        The known light of one second.
    exposure_s : `float`
        The exposure length.
    count : `int`
        How many frames.
    sky_adu : `float`, optional
        The level below the light. At 0 the camera cuts half the noise off.
    unsteadiness : `float`, optional
        How much brighter and dimmer than usual every other frame is.

    Returns
    -------
    group : `ExposureGroup`
        The frames, clipped at the camera's ceiling.
    """
    frames = []
    for index in range(count):
        noise = np.random.default_rng(index).normal(0.0, 5.0, SHAPE)
        path = folder / f"{exposure_s:g}s_{index}.fits"
        steadiness = 1.0 + unsteadiness * (-1) ** index
        pixels = np.clip(light * exposure_s * steadiness + sky_adu + noise, 0.0, CEILING_ADU)
        fits.PrimaryHDU(pixels.astype(np.float32)).writeto(path)
        capture = FrameCapture(
            started_at=1.7e9 + index, filter="Star Analyzer 200", camera=CAMERA, exposure_s=exposure_s, gain=0
        )
        frames.append(FrameRecord(path=str(path), capture=capture))
    return ExposureGroup(exposure_s, frames, gain=0.0)


def stack_two_groups(
    folder: Path, light: np.ndarray, long_scale: float = VEGA_SCALE, **frames: float
) -> tuple[np.ndarray, dict[str, Any]]:
    """Combine a short group and an overexposed long one.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where the files go.
    light : `numpy.ndarray`
        The known light of one second.
    long_scale : `float`, optional
        What the stacker multiplied the long group by.
    **frames
        Passed on to `write_group`.

    Returns
    -------
    result : `tuple`
        The combined picture and the run's diagnostics.
    """
    groups = [write_group(folder, light, exposure_s, 8, **frames) for exposure_s in (SHORT_S, LONG_S)]
    paths = {}
    for group, scale in zip(groups, (1.0, long_scale), strict=True):
        frames = [fits.getdata(frame.path, memmap=False) for frame in group.frames]
        stack = np.mean(frames, axis=0) * scale / 65535.0
        if group.exposure_s == LONG_S:
            stack[5, 20:47] = long_scale + 0.05
        # A stack holds nothing above full scale.
        stack = np.minimum(stack, 1.0)
        paths[group.exposure_s] = str(folder / f"stack_{group.exposure_s:g}.fits")
        fits.PrimaryHDU(stack.astype(np.float32)).writeto(paths[group.exposure_s])

    def stack_one_batch(_engine: object, frames: list[Any], *_args: object, **_options: object) -> Any:
        """Give the prepared stack of the frames' exposure length.

        Returns
        -------
        result : `tuple`
            The stack's path and what the engine reported.
        """
        return paths[frames[0].capture.exposure_s], {"images_stacked": len(frames)}

    def leave_in_place(results: list[Any], *_args: object) -> Any:
        """Stand in for the alignment: the pictures already fit.

        Returns
        -------
        result : `tuple`
            The pictures, their covered masks and no alignment records.
        """
        images = [result.image for result in results]
        return images, [np.ones(SHAPE, dtype=bool) for _ in images], [None] * len(images)

    engine = SimpleNamespace(read_stack_artifacts=lambda path: {})
    with (
        patch.object(stack_runner, "_stack_one_batch", stack_one_batch),
        patch.object(stack_runner, "_line_up_groups", leave_in_place),
    ):
        path, diagnostics = stack_runner._stack_exposure_groups(
            engine, groups, "Synthetic", "combined.fits", None, True
        )
    assert path is not None
    return fits.getdata(path, memmap=False), diagnostics


@pytest.mark.parametrize("long_scale", [0.6, VEGA_SCALE, 1.0, 1.3, 1.74])
def test_no_clipped_light_reaches_the_combined_stack(tmp_path: Path, long_scale: float) -> None:
    """The picture is the known light times one number along the spectrum.

    This holds whether the stacker scaled the clipped group down or up.
    """
    light = light_per_second()
    combined, diagnostics = stack_two_groups(tmp_path, light, long_scale)

    assert [entry["left_out_reason"] for entry in diagnostics["exposure_group_summaries"]] == [None, None]
    spectrum = light[440:840, 90:111]
    picture = combined[440:840, 90:111] - np.median(combined)
    whole = (spectrum > 2000) & (spectrum < 8000)
    scale = np.median(picture[whole] / spectrum[whole])
    clipped = spectrum * LONG_S + SKY_ADU > CEILING_ADU
    assert clipped.any()
    assert (picture[clipped] / spectrum[clipped] / scale) == pytest.approx(1.0, abs=0.05)


def test_pixels_that_only_some_frames_clip_are_not_used(tmp_path: Path) -> None:
    """In unsteady air, their average reads too low below the ceiling."""
    light = light_per_second()
    combined, _ = stack_two_groups(tmp_path, light, unsteadiness=0.3)

    spectrum = light[440:840, 90:111]
    picture = combined[440:840, 90:111] - np.median(combined)
    faint = (spectrum > 2000) & (spectrum < 5000)
    nearly_clipped = (spectrum * LONG_S > 0.77 * CEILING_ADU) & (spectrum * LONG_S < 0.95 * CEILING_ADU)
    assert nearly_clipped.any()
    scale = np.median(picture[faint] / spectrum[faint])
    assert np.median(picture[nearly_clipped] / spectrum[nearly_clipped]) / scale == pytest.approx(
        1.0, abs=0.02
    )


def test_a_clipped_dot_beside_a_whole_spectrum_is_not_overexposed(tmp_path: Path) -> None:
    """The spectrum decides, not the star's own dot.

    A spectrum that is clipped nearly everywhere is not found at all.
    """
    light = light_per_second()
    for exposure_s, shares in ((SHORT_S, [0.0]), (LONG_S, [1.0, None])):
        frames = write_group(tmp_path, light, exposure_s, 3).frames
        assert exposure_group_report.measure_group_saturation(frames)[0].saturated
        assert exposure_group_report.clipped_spectrum_share(frames) in shares
