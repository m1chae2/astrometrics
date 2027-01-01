"""Purpose: Turn the light on a sensor into the counts a camera saves.

Description: This is the one place where detector noise is added to the made-up
frames of the gold field, Luminance and spectral alike. The order is that of a
real camera:

1. The caller gives the photo-electrons expected in each pixel, without noise:
   the stars or their spectrum trails after the air and the sensor, spread by
   the point spread function (PSF), plus the glow of the sky.
2. They are multiplied by each pixel's own sensitivity, and the dark current
   of each pixel times the exposure is added. Both are properties of the
   sensor (`SensorMaps`), the same in every frame. A few warm pixels have a
   much larger dark current.
3. The number of electrons in a pixel is drawn from a Poisson distribution.
   This is the shot noise. No Gaussian is added for it.
4. Read noise (Gaussian, mean zero, in electrons) is added.
5. The electrons are divided by the gain (electrons per count), the bias level
   of the offset setting is added, the result is rounded to the camera's real
   steps (14 bits stored in 16, so steps of 4) and clipped.

The gain, read noise, bias level and clip level are read from the measured
values the settings template ships for the ASI533MM Pro, so they are not
written here a second time.
"""

import tomllib
from dataclasses import dataclass

import numpy as np

from astrometricslib.test.synthetic.stellar_models import SETTINGS_TEMPLATE

__all__ = ["CameraModel", "SensorMaps", "read_out", "sensor_maps"]

_CAMERA_SECTION = "Observatory.Camera.ZWO ASI533MM Pro"


@dataclass(frozen=True)
class CameraModel:
    """The numbers of one camera at one setting.

    Attributes
    ----------
    gain_e_per_adu : `float`
        Electrons per stored count.
    read_noise_e : `float`
        Read noise, in electrons (standard deviation).
    bias_adu : `float`
        The level of a frame with no light, in counts.
    clip_adu : `float`
        The largest count a pixel can hold.
    step_adu : `int`
        The camera stores its 14-bit counts in 16 bits, in steps of this size.
    dark_current_e_per_s : `float`
        Electrons per second and pixel with no light, at -10 C. The template
        holds no value; this is an assumed size from the maker's graph, small
        enough to matter in no check.
    flat_field_rms : `float`
        The spread of the pixels' sensitivity around 1. Assumed: no
        measurement is held.
    warm_pixels : `int`
        Pixels with a large dark current. Measured on five M 13 frames of
        30 s at -10 C: 11 lone pixels stood out in all of them.
    warm_rate_adu_s : `tuple` [`float`, `float`]
        The range of a warm pixel's dark current in counts per second, from
        the same frames (500 to 10,000 counts in 30 s).
    """

    gain_e_per_adu: float
    read_noise_e: float
    bias_adu: float
    clip_adu: float
    step_adu: int = 4
    dark_current_e_per_s: float = 0.001
    flat_field_rms: float = 0.005
    warm_pixels: int = 12
    warm_rate_adu_s: tuple[float, float] = (17.0, 330.0)

    @classmethod
    def from_settings_template(cls, gain: int = 0, offset: int = 10) -> CameraModel:
        """Read the measured values of one camera setting.

        Parameters
        ----------
        gain : `int`, optional
            The camera's gain setting.
        offset : `int`, optional
            The camera's offset setting. The default is 10, the lowest offset
            at gain 0 whose noise and bias level were both measured.

        Returns
        -------
        camera : `CameraModel`
            The camera at that setting.
        """
        with SETTINGS_TEMPLATE.open("rb") as handle:
            section = tomllib.load(handle)[_CAMERA_SECTION]

        def entry(table: str) -> dict:
            """Give the row of one table that is for this setting.

            Returns
            -------
            row : `dict`
                The entry.
            """
            return next(
                row
                for row in section[table]
                if row["gain"] == gain and row["offset"] == offset and row["binning"] == "1x1"
            )

        noise = entry("sensor_noise")
        return cls(
            gain_e_per_adu=noise["gain_e_per_adu"]["value"],
            read_noise_e=noise["read_noise_e"]["value"],
            bias_adu=entry("bias_levels")["bias_level_adu"]["value"],
            clip_adu=section["clip_ceiling_adu"]["value"],
        )


@dataclass(frozen=True, eq=False)
class SensorMaps:
    """The properties of each pixel of one sensor.

    Attributes
    ----------
    sensitivity : `numpy.ndarray`
        One factor per pixel, about 1.
    dark_current : `numpy.ndarray`
        Electrons per second with no light.
    """

    sensitivity: np.ndarray
    dark_current: np.ndarray


def sensor_maps(shape: tuple[int, int], camera: CameraModel, seed: int) -> SensorMaps:
    """Give the pixels of one sensor, the same for every frame it takes.

    Parameters
    ----------
    shape : `tuple` [`int`, `int`]
        The sensor's shape ``(ny, nx)``.
    camera : `CameraModel`
        The camera.
    seed : `int`
        Which sensor.

    Returns
    -------
    maps : `SensorMaps`
        Sensitivity and dark current.
    """
    rng = np.random.default_rng(seed)
    sensitivity = 1.0 + camera.flat_field_rms * rng.standard_normal(shape, dtype=np.float32)
    dark = np.full(shape, camera.dark_current_e_per_s, dtype=np.float32)
    low, high = np.log(camera.warm_rate_adu_s)
    rates = np.exp(rng.uniform(low, high, camera.warm_pixels)) * camera.gain_e_per_adu
    dark[rng.integers(0, shape[0], camera.warm_pixels), rng.integers(0, shape[1], camera.warm_pixels)] += (
        rates
    )
    return SensorMaps(sensitivity.astype(np.float32), dark)


def read_out(
    light_electrons: np.ndarray,
    camera: CameraModel,
    rng: np.random.Generator,
    exposure_s: float,
    sensor: SensorMaps | None = None,
    add_noise: bool = True,
    frames: int = 1,
) -> np.ndarray:
    """Turn the expected photo-electrons of one exposure into stored counts.

    Parameters
    ----------
    light_electrons : `numpy.ndarray`
        The photo-electrons expected in each pixel, without noise.
    camera : `CameraModel`
        The camera.
    rng : `numpy.random.Generator`
        The noise of this frame. The Poisson draw comes first and the read
        noise second.
    exposure_s : `float`
        The exposure time, in seconds, for the dark current.
    sensor : `SensorMaps`, optional
        The sensor's pixels. By default every pixel is alike.
    add_noise : `bool`, optional
        `False` gives the frame without shot or read noise: the expected
        counts, rounded to the camera's steps as any frame is.
    frames : `int`, optional
        Above 1, give the mean of this many exposures of the same light in
        one step: the electrons of all of them together are one Poisson draw,
        and their read noise adds in quadrature. It stands in for a stack
        with no alignment or rejection.

    Returns
    -------
    counts : `numpy.ndarray`
        ``uint16`` counts for one exposure. Float counts when `frames` is
        above 1.
    """
    expected = np.asarray(light_electrons, dtype=np.float64)
    dark = camera.dark_current_e_per_s
    if sensor is not None:
        expected = expected * sensor.sensitivity
        dark = sensor.dark_current
    expected = np.clip(expected + dark * exposure_s, 0.0, None)
    if add_noise:
        electrons = rng.poisson(expected * frames).astype(np.float64)
        electrons += rng.normal(0.0, camera.read_noise_e * np.sqrt(frames), size=expected.shape)
    else:
        electrons = expected * frames
    counts = electrons / frames / camera.gain_e_per_adu + camera.bias_adu
    if frames > 1:
        return np.clip(counts, 0, camera.clip_adu)
    counts = np.round(counts / camera.step_adu) * camera.step_adu
    return np.clip(counts, 0, camera.clip_adu).astype(np.uint16)
