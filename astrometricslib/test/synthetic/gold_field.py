"""Purpose: Draw the gold field: made-up frames of M 39 with a known truth.

Description: The stars have the real positions and Gaia G magnitudes of the
field of the open cluster M 39, so a plate solve is a fair test. Everything
else about their light is made up and written down in
``gold_field_truth.ecsv``: each star's temperature, continuum, hydrogen lines
and, for one star, how its brightness changes. This file turns that table into
Luminance frames and frames through a Star Analyzer 200, with the geometry of
the real setup (ASI533MM Pro behind a 405 mm telescope).

The same arguments and seed always give the same frames. No frame is stored in
the repository; tests draw them when they run. Every header carries
``SYNTHETC = T`` and no frame names an observing site. The frames carry the
flaws a calibration removes (dark current with warm pixels, pixel
sensitivity, vignetting, dust shadows, the bias level), and
`write_calibration_frames` draws the matching bias, dark and flat frames.

Simplifications against a real night: no second order of the grating, round
Gaussian stars, a sky of one level, and no clouds beyond a haze of 2 percent.

The light along a spectrum trail. A star sends out energy per wavelength,
F_lambda, and a camera counts photons per pixel. The photo-electrons in the
pixel at distance x along the trail are::

    n(x) = A t  F_lambda(l) T_air(l) G(l) Q(l)  (l / h c)  (dl / dx)

with l = l(x) the wavelength there, A the aperture's area, t the exposure,
T_air the air, G the grating and optics, Q the sensor's quantum efficiency,
l / (h c) the photons per unit of energy and dl / dx the angstroms one pixel
covers. The stored pass-through R was measured as counts / Q / F_lambda, so
it already holds G, l / (h c), dl / dx and the steady part of the air::

    n(x) = N  F_lambda T_bands Q R (1 + e) / sum(F_lambda T_bands Q R (1 + e))

where N is the star's whole first-order light, taken from its magnitude,
T_bands the air's dark bands and e(l) the deliberate departure from the
stored curve (`response_departure`). Without e the pipeline would divide by
exactly the curve that was multiplied in, and the shape of the recovered
continuum would test only the arithmetic.
"""

import warnings
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.time import Time
from astropy.utils import iers
from astropy.wcs import WCS
from erfa import ErfaWarning
from scipy.ndimage import gaussian_filter1d

from astrometricslib.test.synthetic._pixel_math import FWHM_TO_SIGMA
from astrometricslib.test.synthetic.detector import CameraModel, read_out, sensor_maps
from astrometricslib.test.synthetic.point_stars import add_pixel_star
from astrometricslib.test.synthetic.sky_map import tan_sky_map
from astrometricslib.test.synthetic.spectral_frame import (
    add_dispersed_trail,
    grating_offset_px,
    grating_wavelength_a,
)
from astrometricslib.test.synthetic.stellar_models import (
    BALMER_LINES_A,
    StellarLine,
    instrument_throughput,
    stellar_flux,
    telluric_transmission,
)

__all__ = [
    "CAMERA_BLUR_SIGMA_A",
    "FRAME_KINDS",
    "GOLD",
    "LINE_COLUMNS",
    "LUMINANCE_FRAMES",
    "SPECTRAL_FRAMES",
    "TRUTH_FILE",
    "GoldSetup",
    "blur_like_camera",
    "expected_electrons",
    "frame_airmass",
    "frame_header",
    "frame_time",
    "frame_wcs",
    "gold_numbers",
    "input_spectrum",
    "optics_throughput",
    "read_gold_truth",
    "refraction_at",
    "response_departure",
    "star_lines",
    "star_positions",
    "variable_delta_mag",
    "write_calibration_frames",
    "write_gold_field",
]

TRUTH_FILE = Path(__file__).with_name("gold_field_truth.ecsv")
# Frames of each kind. 24 Luminance frames cover 2.4 periods of the variable
# star and pass the 20 frames the photometry needs to measure its own
# twinkling term. A shorter run (the simulated evening) passes 8 and 8.
LUMINANCE_FRAMES = 24
SPECTRAL_FRAMES = 8
FRAME_KINDS = ("Luminance", "Spectroscopy")
# The column names of each line's equivalent width and intrinsic width.
LINE_COLUMNS = {
    "H-alpha": ("halpha_ew", "halpha_hwhm"),
    "H-beta": ("hbeta_ew", "hbeta_hwhm"),
    "H-gamma": ("hgamma_ew", "hgamma_hwhm"),
}


@dataclass(frozen=True)
class GoldSetup:
    """The made-up telescope, sky and night of the gold field.

    Attributes
    ----------
    shape : `tuple` [`int`, `int`]
        The sensor, ``(rows, columns)``.
    center_ra_deg, center_dec_deg : `float`
        The sky position of the middle of the frames.
    rotation_deg : `float`
        How far the camera is turned from north up.
    trail_angle_deg : `float`
        The tilt of the spectrum trails from the columns, as measured on the
        real frames.
    pixel_um, focal_length_mm, aperture_mm : `float`
        The optics.
    luminance_exposure_s, spectral_exposure_s : `float`
        Short enough that the brightest truth star stays below saturation.
    zero_point_mag : `float`
        The Gaia G magnitude of a star that gives 1 count per second in a
        Luminance frame, measured on the real M 13 stack. The made-up stars
        have no color term: their Luminance brightness is their G magnitude.
    luminance_sky_adu_s, spectral_sky_adu_s : `float`
        The sky's glow in counts per second and pixel, from the M 13 frames.
    zero_order_share, first_order_share : `float`
        The light in a star's undispersed image and in its spectrum, as parts
        of its Luminance light, measured on the M 13 frames.
    star_fwhm_px : `float`
        The width of a star image.
    trail_cross_fwhm_px, trail_along_fwhm_px : `float`
        The width of a spectrum trail across, and the blur along it (about
        46 A). Both measured on real frames of this setup: along it, from
        emission-line stars, whose H-alpha is seen 47 to 56 A wide, less
        about 12 A of their own width.
    airmass : `float`
        The airmass of every frame, the one the throughput was measured at.
    transparency_rms : `float`
        How much thin haze changes all stars together between frames.
    seeing_rms : `float`
        How much the star width changes between frames, as a fraction.
    site_latitude_deg, site_longitude_deg, site_elevation_m : `float`
        A made-up observatory in the open Atlantic Ocean, at a latitude where
        the field's highest point lies along the spectrum trails, so that the
        air's bending of the colors shows as much as it can. No frame header
        names it; a run that wants the air's correction puts it in its
        settings.
    pressure_hpa, temperature_c, humidity_pct : `float`
        The air at that site.
    refraction : `bool`
        Whether the air bends each color of a spectrum by its own amount.
    spectral_start, luminance_start : `str`
        When the first frame of each kind is taken, UTC. The spectral frames
        stand at airmass 1.15, the airmass of the stored pass-through.
    dither_px : `float`
        The largest random shift of a frame.
    drift_px : `tuple` [`float`, `float`]
        The steady shift from one frame to the next, ``(x, y)``.
    cosmic_rays : `int`
        Cosmic ray hits in each frame.
    scintillation : `bool`
        Whether each star twinkles, by Young's formula times 1.5.
    calibration_flaws : `bool`
        Whether the light passes the optics' flaws that a flat frame removes:
        vignetting and dust shadows.
    vignetting_at_corner : `float`
        The share of light the optics lose in a corner of the sensor; none in
        the middle, growing with the square of the distance.
    dust_shadows : `tuple` [`tuple` [`float`, `float`, `float`, `float`], ...]
        Each shadow as ``(column, row, radius, depth)``. The first lies on the
        emission star's spectrum near H-beta, so that a flat that is not
        applied would show as a false broad dip.
    response_departure : `float`
        How much of the deliberate departure from the stored pass-through is
        put in: 1 for the whole of it, 0 to draw with the very curve the
        pipeline divides by.
    """

    shape: tuple[int, int] = (3008, 3008)
    center_ra_deg: float = 323.0
    center_dec_deg: float = 48.4
    rotation_deg: float = 4.0
    trail_angle_deg: float = 2.3
    pixel_um: float = 3.76
    focal_length_mm: float = 405.0
    aperture_mm: float = 75.0
    luminance_exposure_s: float = 1.0
    spectral_exposure_s: float = 8.0
    zero_point_mag: float = 19.88
    luminance_sky_adu_s: float = 10.7
    spectral_sky_adu_s: float = 8.8
    zero_order_share: float = 0.18
    first_order_share: float = 0.67
    star_fwhm_px: float = 2.2
    trail_cross_fwhm_px: float = 3.7
    trail_along_fwhm_px: float = 4.1
    airmass: float = 1.15
    site_latitude_deg: float = 20.0
    site_longitude_deg: float = -30.0
    site_elevation_m: float = 0.0
    pressure_hpa: float = 1013.25
    temperature_c: float = 10.0
    humidity_pct: float = 50.0
    refraction: bool = True
    spectral_start: str = "2026-09-13T00:30:00"
    luminance_start: str = "2026-09-13T00:45:00"
    transparency_rms: float = 0.02
    seeing_rms: float = 0.04
    dither_px: float = 8.0
    drift_px: tuple[float, float] = (0.25, -0.15)
    cosmic_rays: int = 20
    scintillation: bool = True
    response_departure: float = 1.0
    calibration_flaws: bool = True
    vignetting_at_corner: float = 0.2
    dust_shadows: tuple[tuple[float, float, float, float], ...] = (
        (2012.0, 1910.0, 45.0, 0.15),
        (700.0, 2400.0, 60.0, 0.10),
        (2500.0, 500.0, 35.0, 0.12),
    )

    @property
    def pixel_scale_deg(self) -> float:
        """The size of a pixel on the sky, in degrees."""
        return float(np.degrees(self.pixel_um * 1e-3 / self.focal_length_mm))

    @property
    def dispersion_a_per_px(self) -> float:
        """Angstroms per pixel near the middle of the spectrum."""
        offset = grating_offset_px(5500.0, grating_distance_mm=16.49, pixel_um=self.pixel_um)
        return float(grating_wavelength_a(offset + 0.5) - grating_wavelength_a(offset - 0.5))


GOLD = GoldSetup()
# The camera's blur of a spectrum, in angstroms: the blur along the trail and
# the pixel's own width.
CAMERA_BLUR_SIGMA_A = float(
    np.hypot(GOLD.trail_along_fwhm_px * FWHM_TO_SIGMA, np.sqrt(1 / 12)) * GOLD.dispersion_a_per_px
)
# A sidereal day, after which the stars stand where they stood.
_SIDEREAL_DAY_S = 86164.09
# The air's dimming in the Luminance band, in magnitudes per airmass.
_EXTINCTION_MAG_PER_AIRMASS = 0.15
_CADENCE_S = {"Luminance": 180.0, "Spectroscopy": 60.0}
# The frame of each kind that a satellite crosses.
_STREAK_FRAME = {"Luminance": 3, "Spectroscopy": 5}
# Which sensor: its pixel sensitivity and warm pixels stay the same whatever
# the seed of a night's noise.
SENSOR_SEED = 90
# Young's formula is too low: measured twinkling is on average 1.5 times what
# it gives (Osborn, Fohring, Dhillon and Wilson 2015, MNRAS 452, 1707).
YOUNG_SHORTFALL_FACTOR = 1.5
# Samples along a spectrum trail, in pixels, and the wavelengths it spans.
_TRAIL_STEP_PX = 0.2
_TRAIL_SPAN_A = (3700.0, 10000.0)


def read_gold_truth(path: str | Path = TRUTH_FILE) -> Table:
    """Read the truth table.

    Parameters
    ----------
    path : `str` or `pathlib.Path`, optional
        The table.

    Returns
    -------
    truth : `astropy.table.Table`
        One row per star.
    """
    return Table.read(path, format="ascii.ecsv")


def star_lines(row: object) -> tuple[StellarLine, ...]:
    """Give the hydrogen lines of one star of the truth table.

    Parameters
    ----------
    row : `astropy.table.Row`
        The star.

    Returns
    -------
    lines : `tuple` [`StellarLine`]
        The lines with a width other than zero.
    """
    return tuple(
        StellarLine(BALMER_LINES_A[name], float(row[width]), float(row[sigma]))
        for name, (width, sigma) in LINE_COLUMNS.items()
        if float(row[width])
    )


@lru_cache(maxsize=4096)
def _spectrum_of(
    temperature_k: float, continuum: str, lines: tuple[StellarLine, ...], start_a: float, stop_a: float
) -> tuple[np.ndarray, np.ndarray]:
    """Give a star's spectrum on a 2 A grid, kept for reuse.

    Returns
    -------
    wavelength_a, flux : `numpy.ndarray`
        The grid and the spectrum.
    """
    wavelength = np.arange(start_a, stop_a + 1.0, 2.0)
    flux = stellar_flux(wavelength, temperature_k, lines, hydrogen_atmosphere=continuum == "atmosphere")
    return wavelength, flux


def input_spectrum(row: object, wavelength_a: np.ndarray) -> np.ndarray:
    """Give the light one star sends out, as put into the frames.

    Parameters
    ----------
    row : `astropy.table.Row`
        The star.
    wavelength_a : `numpy.ndarray`
        Wavelengths in air, in angstroms, from 3700 to 10000.

    Returns
    -------
    flux : `numpy.ndarray`
        The relative flux per wavelength, 1 near 5500 A on the continuum,
        before the air's dark bands, the instrument and the camera's blur.
    """
    grid, flux = _spectrum_of(
        float(row["temperature_k"]), str(row["continuum"]), star_lines(row), *_TRAIL_SPAN_A
    )
    return np.interp(wavelength_a, grid, flux)


def blur_like_camera(wavelength_a: np.ndarray, flux: np.ndarray) -> np.ndarray:
    """Blur a spectrum on an evenly spaced grid as the camera does.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Evenly spaced wavelengths, in angstroms.
    flux : `numpy.ndarray`
        The flux there.

    Returns
    -------
    blurred : `numpy.ndarray`
        The flux after a Gaussian blur of `CAMERA_BLUR_SIGMA_A`.
    """
    step = float(wavelength_a[1] - wavelength_a[0])
    return gaussian_filter1d(flux, CAMERA_BLUR_SIGMA_A / step, mode="nearest")


def response_departure(wavelength_a: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """Give how the made-up instrument differs from the stored curve.

    A real night's instrument is never exactly the one that was measured. The
    departure is smooth: a tilt of 3 percent either way about 6000 A and a
    wave of 2 percent with a period of 2400 A, about the size of the ripple
    left in real spectra of this setup.

    Parameters
    ----------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    strength : `float`, optional
        1 for the whole departure, 0 for none.

    Returns
    -------
    factor : `numpy.ndarray`
        The factor on the light, about 1.
    """
    wavelength = np.clip(np.asarray(wavelength_a, dtype=float), 4200.0, 8000.0)
    tilt = 0.03 * (wavelength - 6000.0) / 2000.0
    wave = 0.02 * np.cos(2.0 * np.pi * (wavelength - 4200.0) / 2400.0)
    return 1.0 + strength * (tilt + wave)


def frame_time(kind: str, index: int, night: int = 0, setup: GoldSetup = GOLD) -> Time:
    """Give when one frame started.

    Parameters
    ----------
    kind : `str`
        ``"Luminance"`` or ``"Spectroscopy"``.
    index : `int`
        The frame's number, from 0.
    night : `int`, optional
        How many sidereal days after the first: each seed is another night,
        with the stars at the same height.
    setup : `GoldSetup`, optional
        The night.

    Returns
    -------
    time : `astropy.time.Time`
        The start, UTC.
    """
    first = setup.spectral_start if kind == "Spectroscopy" else setup.luminance_start
    seconds = index * _CADENCE_S[kind] + night * _SIDEREAL_DAY_S
    return Time(first, scale="utc") + seconds * u.s


def variable_delta_mag(row: object, time: Time) -> float:
    """Give how much fainter a star is at a time than its table magnitude.

    Parameters
    ----------
    row : `astropy.table.Row`
        The star.
    time : `astropy.time.Time`
        When.

    Returns
    -------
    delta_mag : `float`
        A sine of the row's semi-amplitude and period, zero for a constant
        star. Positive means fainter. Its phase is given at the first
        Luminance frame.
    """
    amplitude = float(row["semi_amplitude"])
    if not amplitude:
        return 0.0
    elapsed_s = (time - frame_time("Luminance", 0)).to_value(u.s)
    angle = 2.0 * np.pi * elapsed_s / float(row["period"]) + np.radians(float(row["phase"]))
    return float(amplitude * np.sin(angle))


def _site_frame(time: Time, setup: GoldSetup, wavelength_a: np.ndarray | None = None) -> AltAz:
    """Give the horizon frame of the made-up site, with or without air.

    Returns
    -------
    frame : `astropy.coordinates.AltAz`
        With air when wavelengths are given.
    """
    location = EarthLocation.from_geodetic(
        setup.site_longitude_deg * u.deg, setup.site_latitude_deg * u.deg, setup.site_elevation_m * u.m
    )
    if wavelength_a is None:
        return AltAz(obstime=time, location=location)
    return AltAz(
        obstime=time,
        location=location,
        pressure=setup.pressure_hpa * u.hPa,
        temperature=setup.temperature_c * u.deg_C,
        relative_humidity=setup.humidity_pct / 100.0,
        obswl=wavelength_a * u.AA,
    )


@lru_cache(maxsize=512)
def frame_airmass(kind: str, index: int, night: int = 0, setup: GoldSetup = GOLD) -> float:
    """Give the airmass of the middle of the field at the middle of a frame.

    Parameters
    ----------
    kind : `str`
        ``"Luminance"`` or ``"Spectroscopy"``.
    index : `int`
        The frame's number.
    night : `int`, optional
        The night.
    setup : `GoldSetup`, optional
        The site.

    Returns
    -------
    airmass : `float`
        One over the sine of the height above the horizon.
    """
    exposure = setup.spectral_exposure_s if kind == "Spectroscopy" else setup.luminance_exposure_s
    time = frame_time(kind, index, night, setup) + exposure / 2 * u.s
    center = SkyCoord(setup.center_ra_deg * u.deg, setup.center_dec_deg * u.deg)
    with iers.conf.set_temp("auto_download", False), iers.conf.set_temp("auto_max_age", None):
        height = center.transform_to(_site_frame(time, setup)).alt
    return float(1.0 / np.sin(height.to_value(u.rad)))


def refraction_at(wcs: WCS, time: Time, setup: GoldSetup = GOLD) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Give how the air bends the colors of the middle of a frame.

    Astropy's refraction (ERFA) for each wavelength, and the direction on the
    image toward the point overhead, in which the air lifts the light.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The frame's sky map.
    time : `astropy.time.Time`
        The middle of the exposure.
    setup : `GoldSetup`, optional
        The site and its air.

    Returns
    -------
    wavelength_a : `numpy.ndarray`
        Wavelengths, in angstroms.
    lift_arcsec : `numpy.ndarray`
        How far the air lifts light of each wavelength, in arcseconds.
    pixels_per_arcsec : `numpy.ndarray`
        ``(x, y)`` on the image of one arcsecond toward the point overhead.
    """
    wavelength = np.arange(_TRAIL_SPAN_A[0], _TRAIL_SPAN_A[1] + 1.0, 100.0)
    center = SkyCoord(setup.center_ra_deg * u.deg, setup.center_dec_deg * u.deg)
    with iers.conf.set_temp("auto_download", False), iers.conf.set_temp("auto_max_age", None):
        horizon = _site_frame(time, setup)
        true = center.transform_to(horizon)
        lifted = center.transform_to(_site_frame(time, setup, wavelength))
        above = SkyCoord(alt=true.alt + 0.05 * u.deg, az=true.az, frame=horizon).transform_to("icrs")
    lift = (lifted.alt - true.alt).to_value(u.arcsec)
    toward = center.directional_offset_by(center.position_angle(above), 60.0 * u.arcsec)
    start = np.array(wcs.world_to_pixel(center), dtype=float)
    step = (np.array(wcs.world_to_pixel(toward), dtype=float) - start) / 60.0
    return wavelength, np.asarray(lift), step


def _frame_rng(seed: int, kind: str, index: int) -> np.random.Generator:
    """Give the random numbers of one frame's sky: pointing and weather.

    Returns
    -------
    rng : `numpy.random.Generator`
        The frame's generator.
    """
    return np.random.default_rng([seed, FRAME_KINDS.index(kind), index])


def frame_wcs(kind: str, index: int, seed: int = 0, setup: GoldSetup = GOLD) -> WCS:
    """Give the true sky map of one frame, with its dither and drift.

    Parameters
    ----------
    kind : `str`
        ``"Luminance"`` or ``"Spectroscopy"``.
    index : `int`
        The frame's number.
    seed : `int`, optional
        The seed of the whole field.
    setup : `GoldSetup`, optional
        The telescope.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The frame's TAN sky map. Array row 0 is at the top of a picture, so
        north up and east left is a positive determinant.
    """
    rng = _frame_rng(seed, kind, index)
    shift = rng.uniform(-setup.dither_px, setup.dither_px, size=2) + index * np.array(setup.drift_px)
    angle = np.radians(setup.rotation_deg + rng.normal(0.0, 0.02))
    matrix = setup.pixel_scale_deg * np.array([
        [-np.cos(angle), np.sin(angle)],
        [-np.sin(angle), -np.cos(angle)],
    ])
    rows, columns = setup.shape
    reference = ((columns + 1) / 2 + shift[0], (rows + 1) / 2 + shift[1])
    return tan_sky_map(setup.center_ra_deg, setup.center_dec_deg, reference, cd=matrix)


def star_positions(truth: Table, wcs: WCS, time: Time) -> tuple[np.ndarray, np.ndarray]:
    """Give where each star of the table lands in a frame.

    Parameters
    ----------
    truth : `astropy.table.Table`
        The stars, with Gaia positions of the year 2016 and proper motions.
    wcs : `astropy.wcs.WCS`
        The frame's sky map.
    time : `astropy.time.Time`
        The date of the frame, for the proper motion.

    Returns
    -------
    x, y : `numpy.ndarray`
        Columns and rows, the first pixel's center at 0.
    """
    catalog = SkyCoord(
        ra=np.asarray(truth["ra"]) * u.deg,
        dec=np.asarray(truth["dec"]) * u.deg,
        pm_ra_cosdec=np.asarray(truth["pmra"]) * u.mas / u.yr,
        pm_dec=np.asarray(truth["pmdec"]) * u.mas / u.yr,
        obstime=Time(2016.0, format="jyear"),
    )
    with warnings.catch_warnings():
        # With no distance Astropy assumes a far star, which these are.
        warnings.simplefilter("ignore", ErfaWarning)
        moved = catalog.apply_space_motion(new_obstime=time)
    return wcs.world_to_pixel(moved)


@lru_cache(maxsize=4096)
def _trail_shape(
    temperature_k: float, continuum: str, lines: tuple[StellarLine, ...], departure: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Give how a star's spectrum is shared out along its trail.

    Returns
    -------
    offsets_px : `numpy.ndarray`
        Sample distances from the zero order.
    share : `numpy.ndarray`
        The part of the spectrum's light in each sample; they add to 1.
    wavelength_a : `numpy.ndarray`
        The wavelength of each sample.
    """
    start, stop = (grating_offset_px(edge) for edge in _TRAIL_SPAN_A)
    offsets = np.arange(start, stop, _TRAIL_STEP_PX)
    wavelength = grating_wavelength_a(offsets)
    grid, flux = _spectrum_of(temperature_k, continuum, lines, *_TRAIL_SPAN_A)
    light = (
        np.interp(wavelength, grid, flux)
        * telluric_transmission(wavelength)
        * instrument_throughput(wavelength)
        * response_departure(wavelength, departure)
    )
    return offsets, light / light.sum(), wavelength


def _star_electrons(magnitude: float, exposure_s: float, camera: CameraModel, setup: GoldSetup) -> float:
    """Give the photo-electrons of a star in a Luminance exposure.

    Returns
    -------
    electrons : `float`
        Photo-electrons in the exposure.
    """
    counts_per_s = 10.0 ** (0.4 * (setup.zero_point_mag - magnitude))
    return float(counts_per_s * exposure_s * camera.gain_e_per_adu)


def _scintillation_rms(exposure_s: float, setup: GoldSetup) -> float:
    """Give the twinkling of a star as a fraction of its light, at sea level.

    Young's formula (Young 1967), with the airmass power of 1.75 of Dravins et
    al. 1998, times `YOUNG_SHORTFALL_FACTOR`.

    Returns
    -------
    fraction : `float`
        The standard deviation over the mean.
    """
    young = (
        0.09 * (setup.aperture_mm / 10.0) ** (-2.0 / 3.0) * setup.airmass**1.75 / np.sqrt(2.0 * exposure_s)
    )
    return float(YOUNG_SHORTFALL_FACTOR * young)


def _draw_blemishes(light: np.ndarray, kind: str, index: int, seed: int, setup: GoldSetup) -> None:
    """Add cosmic ray hits and one satellite, in electrons."""
    rows, columns = setup.shape
    hits = np.random.default_rng([seed, 91, FRAME_KINDS.index(kind), index])
    for _ in range(setup.cosmic_rays):
        row, column = hits.integers(2, rows - 6), hits.integers(2, columns - 6)
        length = hits.integers(1, 5)
        slope = hits.integers(-1, 2)
        for step in range(length):
            light[row + step, column + slope * step] += hits.uniform(1000, 20000)
    if index == _STREAK_FRAME[kind]:
        along = np.arange(0, columns, 0.5)
        across = 0.28 * along + 620.0
        for shift in (0, 1):
            streak_rows = (across + shift).astype(int)
            inside = streak_rows < rows
            light[streak_rows[inside], along.astype(int)[inside]] += 2500.0


@lru_cache(maxsize=4)
def optics_throughput(setup: GoldSetup = GOLD) -> np.ndarray:
    """Give the share of light the optics pass to each pixel.

    Vignetting, and the soft round shadows of dust near the sensor. A flat
    frame records it, and dividing by the flat removes it.

    Parameters
    ----------
    setup : `GoldSetup`, optional
        The telescope.

    Returns
    -------
    throughput : `numpy.ndarray`
        One factor per pixel, at most 1, dtype float32.
    """
    rows, columns = setup.shape
    y, x = np.ogrid[0:rows, 0:columns]
    middle = ((columns - 1) / 2.0, (rows - 1) / 2.0)
    corner = middle[0] ** 2 + middle[1] ** 2
    passed = 1.0 - setup.vignetting_at_corner * ((x - middle[0]) ** 2 + (y - middle[1]) ** 2) / corner
    for column, row, radius, depth in setup.dust_shadows:
        distance = np.sqrt((x - column) ** 2 + (y - row) ** 2)
        # A disk with a soft edge, a few pixels wide.
        passed = passed * (1.0 - depth * 0.5 * (1.0 - np.tanh((distance - radius) / 6.0)))
    return passed.astype(np.float32)


def expected_electrons(
    truth: Table,
    kind: str,
    index: int,
    seed: int = 0,
    setup: GoldSetup = GOLD,
    camera: CameraModel | None = None,
    blemishes: bool = True,
    noise_seed: int | None = None,
) -> np.ndarray:
    """Draw the photo-electrons one frame expects, without shot or read noise.

    The stars' light already includes this frame's haze, twinkling, star
    width, dither and, for the variable star, its brightness at that time.

    Parameters
    ----------
    truth : `astropy.table.Table`
        The stars.
    kind : `str`
        ``"Luminance"`` or ``"Spectroscopy"``.
    index : `int`
        The frame's number.
    seed : `int`, optional
        The seed of the whole field.
    setup : `GoldSetup`, optional
        The telescope and sky.
    camera : `CameraModel`, optional
        The camera. By default the shipped ASI533MM Pro values.
    blemishes : `bool`, optional
        Whether cosmic rays and the satellite are drawn.
    noise_seed : `int`, optional
        Another draw of the stars' twinkling for the same field.

    Returns
    -------
    electrons : `numpy.ndarray`
        Expected electrons per pixel.
    """
    camera = camera or CameraModel.from_settings_template()
    spectral = kind == "Spectroscopy"
    exposure = setup.spectral_exposure_s if spectral else setup.luminance_exposure_s
    sky_rate = setup.spectral_sky_adu_s if spectral else setup.luminance_sky_adu_s
    light = np.full(setup.shape, sky_rate * exposure * camera.gain_e_per_adu)

    rng = np.random.default_rng([seed, 1, FRAME_KINDS.index(kind), index])
    haze = 1.0 + rng.normal(0.0, setup.transparency_rms)
    seeing = 1.0 + rng.normal(0.0, setup.seeing_rms)
    twinkle_rms = _scintillation_rms(exposure, setup) if setup.scintillation else 0.0
    if noise_seed is not None:
        rng = np.random.default_rng([noise_seed, 2, FRAME_KINDS.index(kind), index])
    twinkle = 1.0 + twinkle_rms * rng.standard_normal(len(truth))

    time = frame_time(kind, index, seed, setup)
    wcs = frame_wcs(kind, index, seed, setup)
    x, y = star_positions(truth, wcs, time)
    air = None
    if spectral and setup.refraction:
        air = refraction_at(wcs, time + exposure / 2 * u.s, setup)
    elif not spectral:
        airmass = frame_airmass(kind, index, seed, setup)
        haze *= 10.0 ** (-0.4 * _EXTINCTION_MAG_PER_AIRMASS * (airmass - setup.airmass))
    rows, columns = setup.shape
    # A star above the frame can still put its spectrum into it.
    reach = 900.0 if spectral else 30.0
    near = (x > -30) & (x < columns + 80) & (y > -reach) & (y < rows + 30)
    star_sigma = setup.star_fwhm_px * seeing * FWHM_TO_SIGMA
    for number in np.flatnonzero(near):
        row = truth[number]
        brightness = twinkle[number] * haze * 10.0 ** (-0.4 * variable_delta_mag(row, time))
        total = _star_electrons(float(row["g_mag"]), exposure, camera, setup) * brightness
        if not spectral:
            add_pixel_star(light, x[number], y[number], total, star_sigma)
            continue
        add_pixel_star(light, x[number], y[number], total * setup.zero_order_share, star_sigma)
        offsets, share, wavelength = _trail_shape(
            float(row["temperature_k"]), str(row["continuum"]), star_lines(row), setup.response_departure
        )
        # The trail is a little wider away from the focus color.
        widening = 1.0 + 0.04 * ((wavelength - 5500.0) / 1500.0) ** 2
        along, across = 0.0, 0.0
        if air is not None:
            grid, lift, step = air
            # The star's undispersed image sits where the air puts the mix of
            # all its light; each color of the trail moves relative to that.
            effective = float(np.sum(share * wavelength))
            moved = np.interp(wavelength, grid, lift) - np.interp(effective, grid, lift)
            tilt = np.radians(setup.trail_angle_deg)
            along = moved * float(step @ (-np.sin(tilt), np.cos(tilt)))
            across = moved * float(step @ (np.cos(tilt), np.sin(tilt)))
        add_dispersed_trail(
            light,
            (x[number], y[number]),
            offsets,
            total * setup.first_order_share * share,
            setup.trail_angle_deg,
            setup.trail_cross_fwhm_px * seeing * FWHM_TO_SIGMA * widening,
            setup.trail_along_fwhm_px * seeing * FWHM_TO_SIGMA,
            along,
            across,
        )
    if setup.calibration_flaws:
        light *= optics_throughput(setup)
    if blemishes:
        _draw_blemishes(light, kind, index, seed, setup)
    return light


def frame_header(kind: str, index: int, seed: int = 0, setup: GoldSetup = GOLD) -> fits.Header:
    """Give the header a real frame of this setup carries, marked as made up.

    Returns
    -------
    header : `astropy.io.fits.Header`
        The frame's header.
    """
    time = frame_time(kind, index, seed, setup)
    exposure = setup.spectral_exposure_s if kind == "Spectroscopy" else setup.luminance_exposure_s
    rows, columns = setup.shape
    ra, dec = frame_wcs(kind, index, seed, setup).all_pix2world((columns - 1) / 2, (rows - 1) / 2, 0)
    center = SkyCoord(float(ra) * u.deg, float(dec) * u.deg)
    header = fits.Header()
    cards = (
        ("ROWORDER", "TOP-DOWN", "Row Order"),
        ("INSTRUME", "ZWO CCD ASI533MM Pro", "Camera Name"),
        ("EXPTIME", exposure, "Total Exposure Time (s)"),
        ("CCD-TEMP", -10.0, "CCD Temperature (Celsius)"),
        ("PIXSIZE1", setup.pixel_um, "Pixel Size 1 (microns)"),
        ("PIXSIZE2", setup.pixel_um, "Pixel Size 2 (microns)"),
        ("XBINNING", 1, "Binning factor in width"),
        ("YBINNING", 1, "Binning factor in height"),
        ("XPIXSZ", setup.pixel_um, "X binned pixel size in microns"),
        ("YPIXSZ", setup.pixel_um, "Y binned pixel size in microns"),
        ("FRAME", "Light", "Frame Type"),
        ("IMAGETYP", "Light Frame", "Frame Type"),
        ("FILTER", kind, "Filter"),
        ("FOCALLEN", setup.focal_length_mm, "Focal Length (mm)"),
        ("APTDIA", setup.aperture_mm, "Telescope diameter (mm)"),
        ("SCALE", setup.pixel_scale_deg * 3600.0, "arcsecs per pixel"),
        ("AIRMASS", round(frame_airmass(kind, index, seed, setup), 4), "Airmass"),
        ("OBJCTRA", center.ra.to_string(unit=u.hourangle, sep=" ", precision=2, pad=True), "RA in Hours"),
        (
            "OBJCTDEC",
            center.dec.to_string(unit=u.deg, sep=" ", precision=2, pad=True),
            "DEC in Degrees",
        ),
        ("RA", float(ra), "Object J2000 RA in Degrees"),
        ("DEC", float(dec), "Object J2000 DEC in Degrees"),
        ("PIERSIDE", "WEST", "West, looking East"),
        ("EQUINOX", 2000, "Equinox"),
        ("DATE-OBS", time.isot, "UTC start date of observation"),
        ("MJD-OBS", float(time.mjd), "MJD of observation"),
        ("OBJECT", "M 39", "Object"),
        ("TELESCOP", "High Point Scientific Apertura 75Q 405@F\\5.4", "Telescope"),
        ("GAIN", 0.0, "Gain"),
        ("OFFSET", 10.0, "Offset"),
        ("SYNTHETC", True, "Made-up test data, not a real sky"),
        ("SYNTHSD", seed, "Seed of the made-up noise"),
    )
    for card in cards:
        header.append(card)
    return header


def write_calibration_frames(
    folder: str | Path,
    bias_frames: int = 10,
    dark_frames: int = 10,
    flat_frames: int = 10,
    setup: GoldSetup = GOLD,
    seed: int = 0,
    add_noise: bool = True,
) -> dict[str, list[Path]]:
    """Write the bias, dark and flat frames of the gold field's camera.

    The same sensor and detector chain as the lights. Darks have each light
    exposure, so they hold the dark current and warm pixels of the lights. A
    flat is an evenly lit sensor, through each filter, so it holds the pixel
    sensitivity and the optics' vignetting and dust.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`
        Where to write them. It is created.
    bias_frames, dark_frames, flat_frames : `int`, optional
        How many of each: darks for each exposure, flats for each filter.
    setup : `GoldSetup`, optional
        The telescope.
    seed : `int`, optional
        The seed of their noise.
    add_noise : `bool`, optional
        Whether shot and read noise are drawn.

    Returns
    -------
    paths : `dict` [`str`, `list` [`pathlib.Path`]]
        The files under ``"Bias"``, ``"Dark"`` and ``"Flat"``.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    camera = CameraModel.from_settings_template()
    sensor = sensor_maps(setup.shape, camera, SENSOR_SEED)
    nothing = np.zeros(setup.shape)
    # A flat lamp that brings the middle to about 25,000 counts.
    lamp = 25000.0 * camera.gain_e_per_adu * optics_throughput(setup)
    sets = [("Bias", "Bias Frame", "", 0.000032, nothing, bias_frames)]
    for exposure in (setup.luminance_exposure_s, setup.spectral_exposure_s):
        sets.append(("Dark", "Dark Frame", "", exposure, nothing, dark_frames))
    for kind in FRAME_KINDS:
        sets.append(("Flat", "Flat Field", kind, 1.5, lamp, flat_frames))
    paths: dict[str, list[Path]] = {"Bias": [], "Dark": [], "Flat": []}
    for number, (frame, image_type, kind, exposure, light, count) in enumerate(sets):
        for index in range(count):
            noise = np.random.default_rng([seed, 8, number, index])
            data = read_out(light, camera, noise, exposure, sensor, add_noise)
            header = frame_header(kind or "Luminance", index, seed, setup)
            header["FRAME"] = frame
            header["IMAGETYP"] = image_type
            header["EXPTIME"] = exposure
            header["DATE-OBS"] = (frame_time("Spectroscopy", index, seed) + 1 * u.h + number * u.min).isot
            for keyword in ("OBJECT", "OBJCTRA", "OBJCTDEC", "RA", "DEC", "AIRMASS", "PIERSIDE", "MJD-OBS"):
                del header[keyword]
            if not kind:
                del header["FILTER"]
            path = folder / f"{frame}_{kind or 'none'}_{exposure:g}s_{index + 1:03d}.fits"
            fits.PrimaryHDU(data, header).writeto(path, overwrite=True)
            paths[frame].append(path)
    return paths


def write_gold_field(
    folder: str | Path,
    seed: int = 0,
    luminance_frames: int = LUMINANCE_FRAMES,
    spectral_frames: int = SPECTRAL_FRAMES,
    truth: Table | None = None,
    setup: GoldSetup = GOLD,
    add_noise: bool = True,
    noise_seed: int | None = None,
) -> dict[str, list[Path]]:
    """Write the gold field's frames as FITS files.

    Parameters
    ----------
    folder : `str` or `pathlib.Path`
        Where to write them. It is created.
    seed : `int`, optional
        The seed of the noise, dither, weather and blemishes.
    luminance_frames : `int`, optional
        Frames without the grating (see `LUMINANCE_FRAMES`). Three minutes
        apart, 24 of them cover 2.4 periods of the variable star.
    spectral_frames : `int`, optional
        Frames through the grating.
    truth : `astropy.table.Table`, optional
        The stars. By default the shipped truth table.
    setup : `GoldSetup`, optional
        The telescope and sky.
    add_noise : `bool`, optional
        Whether shot and read noise are drawn.
    noise_seed : `int`, optional
        Draw the same field again with other noise: photon noise, read noise
        and twinkling. The dithers, the air and the blemishes stay those of
        `seed`. The frames get dates that many sidereal days later, so that a
        library takes them as new ones.

    Returns
    -------
    paths : `dict` [`str`, `list` [`pathlib.Path`]]
        The files of each kind, in the order taken.
    """
    truth = read_gold_truth() if truth is None else truth
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    camera = CameraModel.from_settings_template()
    sensor = sensor_maps(setup.shape, camera, SENSOR_SEED)
    paths: dict[str, list[Path]] = {}
    for kind, count in zip(FRAME_KINDS, (luminance_frames, spectral_frames), strict=True):
        exposure = setup.spectral_exposure_s if kind == "Spectroscopy" else setup.luminance_exposure_s
        paths[kind] = []
        for index in range(count):
            light = expected_electrons(truth, kind, index, seed, setup, camera, noise_seed=noise_seed)
            draw = seed if noise_seed is None else noise_seed
            noise = np.random.default_rng([draw, 7, FRAME_KINDS.index(kind), index])
            header = frame_header(kind, index, seed, setup)
            if noise_seed is not None:
                later = Time(header["DATE-OBS"], scale="utc") + noise_seed * _SIDEREAL_DAY_S * u.s
                header["DATE-OBS"], header["MJD-OBS"], header["SYNTHSD"] = later.isot, later.mjd, noise_seed
            data = read_out(light, camera, noise, exposure, sensor, add_noise)
            path = folder / f"M_39_Light_{kind}_{draw:02d}_{index + 1:03d}.fits"
            fits.PrimaryHDU(data, header).writeto(path, overwrite=True)
            paths[kind].append(path)
    return paths


def gold_numbers(setup: GoldSetup = GOLD) -> Table:
    """List every number the frames are made with, and where it comes from.

    Parameters
    ----------
    setup : `GoldSetup`, optional
        The telescope and sky.

    Returns
    -------
    numbers : `astropy.table.Table`
        Columns ``quantity``, ``value``, ``unit``, ``kind`` and ``source``.
        The kind is ``measured`` (on the real equipment), ``datasheet`` (the
        maker's), ``published`` (literature) or ``assumed``.
    """
    camera = CameraModel.from_settings_template()
    m13 = "measured here on the M 13 sample frames"
    held = "the settings template the app ships"
    rows = [
        ("Gain", camera.gain_e_per_adu, "e-/ADU", "measured", held + ", gain 0, offset 10"),
        ("Read noise", camera.read_noise_e, "e-", "measured", held + ", gain 0, offset 10"),
        ("Bias level", camera.bias_adu, "ADU", "measured", held + ", gain 0, offset 10"),
        ("Clip level", camera.clip_adu, "ADU", "measured", held),
        ("Quantum efficiency curve", float("nan"), "", "datasheet", "ZWO, read from " + held),
        ("Pass-through of grating, optics and air", float("nan"), "", "measured", "Vega, stored by the app"),
        ("Grating distance", 16.49, "mm", "measured", held),
        ("Trail angle", setup.trail_angle_deg, "deg", "measured", m13),
        ("Star width (FWHM)", setup.star_fwhm_px, "px", "measured", m13),
        ("Trail width across (FWHM)", setup.trail_cross_fwhm_px, "px", "measured", m13),
        (
            "Blur along the trail (FWHM)",
            setup.trail_along_fwhm_px,
            "px",
            "measured",
            "46 A with the pixel's own width: real H-alpha emission lines, 47 to 56 A, less their own",
        ),
        ("Zero point (G of 1 ADU/s)", setup.zero_point_mag, "mag", "measured", m13 + " and Gaia"),
        ("Sky, Luminance", setup.luminance_sky_adu_s, "ADU/s/px", "measured", m13),
        ("Sky, through the grating", setup.spectral_sky_adu_s, "ADU/s/px", "measured", m13),
        ("Zero order share of the light", setup.zero_order_share, "", "measured", m13),
        ("First order share of the light", setup.first_order_share, "", "measured", m13),
        ("A star line equivalent width", 14.5, "A", "measured", "fit to real A star spectra of this setup"),
        ("A star temperature", 8913.0, "K", "published", "Pickles 1998"),
        ("Balmer lines", float("nan"), "A", "published", "Pickles 1998, the spectrum of each star's type"),
        (
            "Half width of the bright H-alpha line",
            2.5,
            "A",
            "measured",
            "so that it is seen 49 A wide, as four real emission stars are (47 to 56 A)",
        ),
        (
            "Twinkling, one Luminance frame",
            _scintillation_rms(setup.luminance_exposure_s, setup),
            "",
            "published",
            "Young 1967, Dravins et al. 1998, times 1.5 (Osborn et al. 2015), sea level",
        ),
        ("Air's dark bands", float("nan"), "A", "assumed", "approximate widths for one airmass"),
        ("Electron pressure of the model atmosphere", 20.0, "Pa", "assumed", "an illustrative value"),
        ("Flat field spread", camera.flat_field_rms, "", "assumed", "no measurement held"),
        (
            "Dark current at -10 C",
            camera.dark_current_e_per_s,
            "e-/s/px",
            "assumed",
            "size from the maker's graph",
        ),
        ("Haze change between frames", setup.transparency_rms, "", "assumed", "a good night"),
        ("Seeing change between frames", setup.seeing_rms, "", "assumed", "a good night"),
        ("Largest dither", setup.dither_px, "px", "assumed", "a usual dither"),
        ("Warm pixels on the sensor", float(camera.warm_pixels), "", "measured", m13),
        ("Warm pixel dark current, largest", camera.warm_rate_adu_s[1], "ADU/s", "measured", m13),
        ("Cosmic rays per frame", float(setup.cosmic_rays), "", "assumed", "to be rejected by the stack"),
        (
            "Vignetting at a corner",
            setup.vignetting_at_corner * setup.calibration_flaws,
            "",
            "assumed",
            "a usual refractor",
        ),
        (
            "Dust shadows, deepest",
            max(shadow[3] for shadow in setup.dust_shadows) * setup.calibration_flaws,
            "",
            "assumed",
            "made up on purpose",
        ),
        ("Instrument departure, tilt", 0.03 * setup.response_departure, "", "assumed", "made up on purpose"),
        ("Instrument departure, wave", 0.02 * setup.response_departure, "", "assumed", "made up on purpose"),
        ("Airmass of the spectral frames", setup.airmass, "", "assumed", "that of the stored pass-through"),
        ("Site latitude, made up", setup.site_latitude_deg, "deg", "assumed", "open Atlantic Ocean"),
        ("Site longitude, made up", setup.site_longitude_deg, "deg", "assumed", "open Atlantic Ocean"),
        ("Air pressure", setup.pressure_hpa, "hPa", "assumed", "sea level"),
        ("Air temperature", setup.temperature_c, "C", "assumed", "a mild night"),
        ("Air humidity", setup.humidity_pct, "%", "assumed", "a mild night"),
    ]
    return Table(rows=rows, names=("quantity", "value", "unit", "kind", "source"))
