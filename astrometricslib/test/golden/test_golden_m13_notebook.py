"""Purpose: Judge what the M 13 tutorial notebook made with the real Siril.

Description: ``build/linux/run_picture_check.sh`` runs
``documentation/notebooks/astrometrics/user_guide/06_full_run_m13.ipynb`` on
the five luminance and five spectroscopy sample frames, fresh and with no
network, and then runs this file on the library the notebook made. Siril does
the stacking and the plate solving, which the rest of the golden suite cannot
do. These tests do not test Siril: they test that what comes out of the two
programs together is right.

Most checks compare with something known without this software: M 13's
catalog position, the optics, Gaia's stars, the noise law of averaging frames,
the grating equation and catalog spectral types. The last test only notices
that a number moved (``golden_values.json``).

The catalog answers come from stored tables. The variable star index (VSX) is
not among them, so the run goes on as it does when that service is down: the
stars get no VSX type, brightness range or period.

Without the run's environment the whole file is skipped.
"""

import json
import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.stats import SigmaClip, mad_std, sigma_clipped_stats
from astropy.table import Table
from astropy.time import Time
from astropy.wcs.utils import proj_plane_pixel_scales
from photutils.aperture import ApertureStats, CircularAnnulus, CircularAperture, aperture_photometry
from photutils.detection import DAOStarFinder
from photutils.psf import fit_fwhm
from scipy import ndimage
from scipy.stats import theilslopes

from astrometricslib import Astrometrics, FilterType, get_configuration
from astrometricslib._internal.drivers.siril.core.script_run import run_siril_script
from astrometricslib._internal.drivers.siril.preview.starnet import (
    STARLESS_NAME,
    STARS_NAME,
    build_starnet_script,
    collect_starnet_outputs,
)
from astrometricslib.test.golden.conftest import GoldenStore

if not os.environ.get("ASTROMETRICS_PICTURE_RUN"):
    pytest.skip("Run build/linux/run_picture_check.sh, which makes the library.", allow_module_level=True)

pytestmark = pytest.mark.golden

# The optics of the sample frames: an Apertura 75Q (405 mm) and the
# ASI533MM Pro (3.76 um pixels) give this many arcseconds per pixel.
PIXEL_SCALE_ARCSEC = 206.265 * 3.76 / 405.0

# The Star Analyzer 200 has 200 lines per mm, so its line spacing in Angstrom
# is this. The grating sits 16.49 mm before the sensor (the camera's
# calibrated value in the settings template).
GRATING_SPACING_ANGSTROM = 1.0e7 / 200.0
GRATING_DISTANCE_MM = 16.49
PIXEL_SIZE_MM = 3.76e-3

# The camera's measured gain at gain 0, in electrons for each stored count
# (the settings template).
GAIN_E_PER_ADU = 0.783

# Catalog spectral classes, hottest first.
SPECTRAL_CLASSES = "OBAFGKM"

# Log lines that mean the app asked for something the stored answers lack.
MISSING_ANSWER = re.compile(
    r"no stored results|could not be reached|sends nothing off the computer|was not asked"
)

# VSX is not stored, because it states no license. The app must say it could
# not be reached, and go on. No other catalog may be missing anything.
VSX_NOT_ANSWERING = "VSX could not be reached"


def _find_stars(data: np.ndarray, threshold_sigma: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Find the stars of a picture with photutils, brightest first.

    Returns
    -------
    x, y, peak : `numpy.ndarray`
        The pixel positions and the peak height above the sky.
    """
    _, sky, noise = sigma_clipped_stats(data, sigma=3.0)
    table = DAOStarFinder(threshold=threshold_sigma * noise, fwhm=2.5)(data - sky)
    table.sort("flux", reverse=True)
    # photutils 3 renamed the columns.
    suffix = "_centroid" if "x_centroid" in table.colnames else "centroid"
    x_name, y_name = f"x{suffix}", f"y{suffix}"
    return np.array(table[x_name]), np.array(table[y_name]), np.array(table["peak"])


def _align(frame: np.ndarray, stack_x: np.ndarray, stack_y: np.ndarray) -> SimpleNamespace:
    """Turn and shift one frame onto the stack, from the stars alone.

    The stack is turned so that north is up and trimmed, so the frame is
    tried in each quarter turn and the shift most star pairs agree on wins.

    Returns
    -------
    aligned : `types.SimpleNamespace`
        ``data`` (the turned frame) and ``dx``, ``dy``: a star at ``(x, y)``
        on the stack is at ``(x - dx, y - dy)`` in ``data``.
    """
    best = None
    for turns in range(4):
        data = np.rot90(frame, turns)
        x, y, _ = _find_stars(data, 8.0)
        dx = (stack_x[:150][:, None] - x[:150][None, :]).ravel()
        dy = (stack_y[:150][:, None] - y[:150][None, :]).ravel()
        near = (np.abs(dx) < 40) & (np.abs(dy) < 40)
        votes, x_edges, y_edges = np.histogram2d(dx[near], dy[near], bins=40, range=[[-40, 40], [-40, 40]])
        i, j = np.unravel_index(np.argmax(votes), votes.shape)
        match = near & (np.abs(dx - x_edges[i] - 1) < 2) & (np.abs(dy - y_edges[j] - 1) < 2)
        if best is None or match.sum() > best.pairs:
            best = SimpleNamespace(
                data=data,
                dx=float(np.median(dx[match])),
                dy=float(np.median(dy[match])),
                pairs=int(match.sum()),
            )
    assert best.pairs >= 30, "A frame could not be aligned with the stack."
    return best


def _star_flux(data: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Measure each star's counts above its own sky (6 px aperture).

    Returns
    -------
    flux : `numpy.ndarray`
        The sum in the aperture less the clipped mean sky of a ring around it.
    """
    places = list(zip(x, y, strict=True))
    aperture = CircularAperture(places, r=6.0)
    sky = ApertureStats(data, CircularAnnulus(places, 10.0, 15.0), sigma_clip=SigmaClip(3.0)).mean
    return np.asarray(aperture_photometry(data, aperture)["aperture_sum"]) - sky * aperture.area


def _sky_noise(data: np.ndarray) -> float:
    """Measure the pixel noise of the sky away from the cluster.

    Pixels 5 apart are subtracted, which removes the sky's slope and is past
    the reach of the resampling that stacking does. Stars are clipped away.

    Returns
    -------
    noise : `float`
        The median over 500 px tiles outside the central part of the picture.
    """
    size = data.shape[0]
    values = []
    for row in range(0, size - 500, 500):
        for column in range(0, size - 500, 500):
            if np.hypot(row + 250 - size / 2, column + 250 - size / 2) > 0.3 * size:
                tile = data[row : row + 500, column : column + 500]
                values.append(sigma_clipped_stats(tile[:, 5:] - tile[:, :-5], maxiters=10)[2] / np.sqrt(2))
    return float(np.median(values))


@pytest.fixture(scope="module")
def library() -> SimpleNamespace:
    """Open the library the notebook made, through the public API.

    Returns
    -------
    library : `types.SimpleNamespace`
        The app, the target, its two stacks, the stored truth tables and the
        luminance frames aligned with the luminance stack.
    """
    settings = Path(get_configuration().config_file_path).resolve()
    assert settings.parent.name == "notebook_run", f"{settings} is not the notebook run's own library."
    app = Astrometrics()
    target = app.targets.get("M 13")
    luminance = next(stack for stack in target.stacks if stack.filter == FilterType.L)
    spectral = next(stack for stack in target.stacks if stack.filter != FilterType.L)
    # Siril writes 32-bit stacks as counts divided by 65535.
    with fits.open(luminance.stacked_image, memmap=False) as hdul:
        stack = np.array(hdul[0].data, dtype=float) * 65535.0
        observed = Time(hdul[0].header["DATE-OBS"])
    x, y, peak = _find_stars(stack, 30.0)
    size = stack.shape[0]
    # Bright stars for the frame comparisons: not saturated, away from the
    # crowded core and from the edges.
    good = (peak < 0.5 * 65535) & (np.hypot(x - size / 2, y - size / 2) > 300)
    good &= (x > 40) & (x < size - 40) & (y > 40) & (y < size - 40)
    frames = [
        _align(np.array(fits.getdata(frame.path, memmap=False), dtype=float), x, y)
        for frame in sorted(target.frames, key=lambda frame: frame.path)
        if frame.capture.filter == FilterType.L
    ]
    assert len(frames) == 5
    answers = Path(os.environ["ASTROMETRICS_PICTURE_CATALOG_ANSWERS"])
    simbad = Table.read(answers / "simbad.ecsv", format="ascii.ecsv")
    m13 = simbad[np.asarray(simbad["main_id"]).astype(str) == "M  13"][0]
    return SimpleNamespace(
        run_folder=Path(os.environ["ASTROMETRICS_PICTURE_RUN"]),
        app=app,
        target=target,
        luminance=luminance,
        spectral=spectral,
        stack=stack,
        observed=observed,
        stars=(x[good][:200], y[good][:200]),
        unsaturated=(x[good], y[good]),
        frames=frames,
        m13=SkyCoord(m13["ra"], m13["dec"], unit=u.deg),
        gaia=Table.read(answers / "gaia_dr3.ecsv", format="ascii.ecsv"),
    )


@pytest.fixture(scope="module")
def spectra(library: SimpleNamespace) -> list[SimpleNamespace]:
    """Read every star's stored spectrum of the target.

    Returns
    -------
    spectra : `list` [`types.SimpleNamespace`]
        For each, the star and its ``spectrum``.
    """
    found = library.app.stars.query(target=library.target, has_spectra=True, limit=0)
    items = library.app.stars.query(target=library.target, has_spectra=True, limit=found.total)
    stars = [library.app.stars.get(item.id) for item in items]
    return [SimpleNamespace(star=star, spectrum=star.spectrum) for star in stars]


@pytest.fixture(scope="module")
def shared_factor(library: SimpleNamespace) -> SimpleNamespace:
    """Measure how many times a frame's counts each star holds in the stack.

    Returns
    -------
    measured : `types.SimpleNamespace`
        For each unsaturated star outside the core: ``ratio``, its counts in
        the stack over its mean counts in the five frames; ``light``, those
        mean counts; and ``x``, ``y``, its place on the stack.
    """
    x, y = library.unsaturated
    inside = np.ones(len(x), dtype=bool)
    for frame in library.frames:
        height, width = frame.data.shape
        inside &= (x - frame.dx > 20) & (x - frame.dx < width - 20)
        inside &= (y - frame.dy > 20) & (y - frame.dy < height - 20)
    x, y = x[inside], y[inside]
    light = np.mean([_star_flux(f.data, x - f.dx, y - f.dy) for f in library.frames], axis=0)
    return SimpleNamespace(ratio=_star_flux(library.stack, x, y) / light, light=light, x=x, y=y)


def _gaia_positions(gaia: Table, when: Time) -> SkyCoord:
    """Move the Gaia stars from 2016.0 to the date of the frames.

    Returns
    -------
    positions : `astropy.coordinates.SkyCoord`
        One position per row.
    """
    years = (when.jyear - 2016.0) * u.yr
    pm_ra = np.nan_to_num(np.asarray(gaia["pmra"], float)) * u.mas / u.yr
    pm_dec = np.nan_to_num(np.asarray(gaia["pmdec"], float)) * u.mas / u.yr
    dec = np.asarray(gaia["dec"]) * u.deg
    ra = np.asarray(gaia["ra"]) * u.deg + (pm_ra * years / np.cos(dec)).to(u.deg)
    return SkyCoord(ra, dec + (pm_dec * years).to(u.deg))


def test_the_notebook_computed_everything_from_the_stored_answers(library: SimpleNamespace) -> None:
    """Every result must be made in this run, offline, or nothing is proven."""
    notebook = json.loads(
        (library.run_folder / "executed" / "06_full_run_m13.ipynb").read_text(encoding="utf-8")
    )
    outputs = [output for cell in notebook["cells"] for output in cell.get("outputs", [])]
    assert not [output for output in outputs if output["output_type"] == "error"]
    text = "".join("".join(output.get("text", [])) for output in outputs)
    assert "Stacking Luminance frames" in text
    assert "Skipping the stack" not in text and "already up to date" not in text
    started = (library.run_folder / ".picture-check").stat().st_mtime
    assert all(stack.created_at.timestamp() >= started for stack in library.target.stacks)
    missing = [line for line in text.splitlines() if MISSING_ANSWER.search(line)]
    missing = [line for line in missing if VSX_NOT_ANSWERING not in line]
    assert not missing, "The stored catalog answers lack something:\n" + "\n".join(missing[:10])
    assert VSX_NOT_ANSWERING in text


def test_dust_reaches_exactly_the_stars_that_have_a_stored_value(
    library: SimpleNamespace, spectra: list[SimpleNamespace]
) -> None:
    """A star has catalog dust when its stored Gaia row has a value, only."""
    gaia = library.gaia
    valued = np.isfinite(gaia["ebpminrp_gspphot"]) | np.isfinite(gaia["ag_gspphot"])
    stored = dict(zip(gaia["source_id"].tolist(), valued.tolist(), strict=True))
    stars = [s.star for s in spectra if s.star.catalog and s.star.catalog.gaia_source_id]
    with_dust = {star.id for star in stars if star.catalog.reddening_ebv is not None}
    expected = {star.id for star in stars if stored[int(star.catalog.gaia_source_id)]}
    assert with_dust == expected
    # Gaia has dust for about 2 of 3 of these stars, so a table that lost its
    # values cannot pass.
    assert len(with_dust) > len(stars) / 2


def test_the_plate_solution_matches_m13_and_the_optics(library: SimpleNamespace) -> None:
    """The solved sky map must agree with M 13's position and the lens."""
    wcs = library.luminance.wcs
    size = library.stack.shape[0]
    center = wcs.pixel_to_world((size - 1) / 2, (size - 1) / 2)
    # The mount was aimed at M 13 and points within a few arcminutes.
    assert center.separation(library.m13) < 10 * u.arcmin
    # Focal lengths are quoted to about 1 percent.
    scales = proj_plane_pixel_scales(wcs) * 3600.0
    np.testing.assert_allclose(scales, PIXEL_SCALE_ARCSEC, rtol=0.01)
    # With the stars filtered out, the cluster's glow peaks at its center,
    # within its core radius (37 arcseconds for M 13).
    glow = ndimage.gaussian_filter(ndimage.median_filter(library.stack[::2, ::2], 21), 8)
    row, column = np.unravel_index(np.argmax(glow), glow.shape)
    assert wcs.pixel_to_world(2 * column, 2 * row).separation(library.m13) < 37 * u.arcsec


def test_star_positions_agree_with_gaia(library: SimpleNamespace) -> None:
    """A right solution puts stars where Gaia has them, to part of a pixel."""
    detections = library.luminance.detections
    places = library.luminance.wcs.pixel_to_world(
        detections["xcentroid"].value, detections["ycentroid"].value
    )
    _, separation, _ = places.match_to_catalog_sky(_gaia_positions(library.gaia, library.observed))
    matched = separation < 2 * PIXEL_SCALE_ARCSEC * u.arcsec
    assert matched.mean() > 0.9
    # A star's center is found to a tenth of a pixel; a wrong scale, turn or
    # distortion term moves stars by a pixel or more.
    assert np.median(separation[matched].arcsec) < 0.5 * PIXEL_SCALE_ARCSEC


def test_brightness_follows_gaia(library: SimpleNamespace) -> None:
    """Twice the light must measure twice as bright, checked against Gaia G."""
    total = library.app.stars.query(target=library.target, has_photometry=True, limit=0).total
    truth = SkyCoord(library.gaia["ra"], library.gaia["dec"])
    measured, catalog = [], []
    for item in library.app.stars.query(target=library.target, has_photometry=True, limit=total):
        star = library.app.stars.get(item.id)
        curve = star.light_curve
        index, separation, _ = star.sky.match_to_catalog_sky(truth)
        # Unsaturated, outside the crowded core, and surely the same star.
        if np.any(curve["saturated"]) or star.sky.separation(library.m13) < 6 * u.arcmin:
            continue
        if np.ravel(separation)[0] > 1 * u.arcsec:
            continue
        measured.append(np.median(u.Quantity(curve["mag"]).value))
        catalog.append(float(library.gaia["phot_g_mean_mag"][np.ravel(index)[0]]))
    measured, catalog = np.array(measured), np.array(catalog)
    assert len(measured) >= 50
    # A robust slope: one wrong star must not decide it.
    assert abs(theilslopes(measured, catalog)[0] - 1.0) < 0.1
    # The luminance filter and Gaia's G band differ by 0.1 to 0.2 magnitudes
    # over the colors of ordinary stars.
    assert mad_std(measured - catalog) < 0.2


def test_stacking_lowers_the_sky_noise_by_root_five(library: SimpleNamespace) -> None:
    """Averaging 5 frames must cut the noise by about the square root of 5."""
    gain = np.median([_sky_noise(frame.data) for frame in library.frames]) / _sky_noise(library.stack)
    # Throwing out odd pixels and resampling cost or add a few percent. Far
    # less means a frame was lost; far more means the picture was blurred.
    assert 0.85 * np.sqrt(5) < gain < 1.35 * np.sqrt(5), f"noise fell by a factor of {gain:.2f}"


def test_stacking_keeps_stars_as_sharp_as_the_frames(library: SimpleNamespace) -> None:
    """Stars must not be wider in the stack than in its frames."""
    x, y = library.stars[0][:60], library.stars[1][:60]

    def width(data: np.ndarray, dx: float, dy: float) -> float:
        """Fit the width of the same stars in one picture.

        Returns
        -------
        width : `float`
            The median full width at half maximum in pixels.
        """
        sky = sigma_clipped_stats(data, sigma=3.0)[1]
        places = list(zip(x - dx, y - dy, strict=True))
        return float(np.nanmedian(fit_fwhm(data - sky, xypos=places, fit_shape=9)))

    in_frames = float(np.median([width(f.data, f.dx, f.dy) for f in library.frames]))
    # Aligning the frames to 0.2 px (2.355 widens a scatter to a full width)
    # and resampling them (0.1 px) may widen the stars this much.
    limit = np.hypot(in_frames, 2.355 * 0.2) + 0.1
    assert width(library.stack, 0.0, 0.0) < limit


def test_stacking_scales_every_star_alike(library: SimpleNamespace, shared_factor: SimpleNamespace) -> None:
    """Siril may scale a stack, but by one factor for every star.

    Siril's normalization multiplies frames by a scale on purpose, so a star
    need not hold as many counts in the stack as in a frame. One factor must
    fit all stars. The app measures that factor, but stores it only beside the
    expected noise, which needs bias frames the samples lack. So its value is
    not compared here, only pinned below.
    """
    ratio, light = shared_factor.ratio, shared_factor.light
    factor = np.median(ratio)
    # One frame's noise for each star: the photon noise of its light, and the
    # sky noise under the 6 px aperture and the ring its sky is taken from.
    area, ring = np.pi * 6.0**2, np.pi * (15.0**2 - 10.0**2)
    sky = np.median([_sky_noise(frame.data) for frame in library.frames])
    noise = np.sqrt(light / GAIN_E_PER_ADU + area * sky**2 * (1 + area / ring)) / light
    # The stack is the same light as the mean of the five frames, so a star may
    # leave the shared factor by less than that mean's own noise.
    scatter = mad_std((ratio / factor - 1) / (noise / np.sqrt(5)))
    assert scatter < 1, f"the stars scatter {scatter:.2f} times the noise about {factor:.4f}"
    # No trend: each quarter of the stars, ordered by brightness or by place,
    # has the same factor. Throwing out odd pixels and taking the sky of a
    # faint star may move a quarter by a few tenths of a percent.
    middle = library.stack.shape[0] / 2
    orders = {
        "brightness": light,
        "x": shared_factor.x,
        "y": shared_factor.y,
        "distance from the middle": np.hypot(shared_factor.x - middle, shared_factor.y - middle),
    }
    for name, key in orders.items():
        quarters = np.array_split(np.argsort(key), 4)
        shifts = [float(np.median(ratio[quarter]) / factor - 1) for quarter in quarters]
        assert np.max(np.abs(shifts)) < 0.01, f"{name}: {np.round(shifts, 4)}"


def _dip_center(wavelength: np.ndarray, flux: np.ndarray, rest: float) -> float:
    """Find where an absorption line's dip is, from the spectrum itself.

    Returns
    -------
    center : `float`
        The depth-weighted wavelength of the deepest five samples near
        ``rest``, below a straight line through the light on both sides.
    """
    near = np.isfinite(flux) & (np.abs(wavelength - rest) < 150)
    wavelength, flux = wavelength[near], flux[near]
    sides = np.abs(wavelength - rest) > 70
    depth = 1 - flux / np.polyval(np.polyfit(wavelength[sides], flux[sides], 1), wavelength)
    core = np.flatnonzero(np.abs(wavelength - rest) < 60)
    deepest = core[np.argmax(depth[core])]
    around = slice(deepest - 2, deepest + 3)
    weight = np.clip(depth[around], 0, None)
    return float(np.sum(wavelength[around] * weight) / weight.sum())


def test_spectrum_wavelengths_follow_the_grating(
    library: SimpleNamespace, spectra: list[SimpleNamespace]
) -> None:
    """The wavelength scale must be the one the grating's geometry gives."""
    bright = [s.spectrum for s in spectra if (s.spectrum.quality.signal_to_noise or 0) >= 30]
    assert len(bright) >= 5
    offsets = []
    for spectrum in bright:
        wavelength = spectrum.data.spectral_axis.value
        # The grating equation, sin(angle) = wavelength / line spacing, gives
        # this many Angstrom for each pixel of the sensor.
        cosine = np.sqrt(1.0 - (np.median(wavelength) / GRATING_SPACING_ANGSTROM) ** 2)
        expected = GRATING_SPACING_ANGSTROM * PIXEL_SIZE_MM / GRATING_DISTANCE_MM * cosine**3
        assert np.median(np.diff(wavelength)) == pytest.approx(expected, rel=0.01)
        detail = spectrum.extraction.resolution_element_angstrom
        flux = np.ma.array(spectrum.data.flux.value, mask=spectrum.data.mask).filled(np.nan)
        for line in spectrum.features:
            if detail and line["verdict"] == "detected" and "Balmer" in str(line["name"]):
                rest = float(line["rest_wavelength"].to_value(u.AA))
                offsets.append((abs(_dip_center(wavelength, flux, rest) - rest), detail / 2))
    # Hydrogen's lines are at known wavelengths: each dip must sit within
    # half of the finest detail the grating shows.
    assert offsets, "no hydrogen line was found in any bright spectrum"
    assert all(offset < limit for offset, limit in offsets), offsets


def test_spectrum_signal_to_noise_is_believable(spectra: list[SimpleNamespace]) -> None:
    """The stated signal to noise must match the scatter of the spectrum."""
    stated, seen = [], []
    for spectrum in (s.spectrum for s in spectra):
        snr = spectrum.quality.signal_to_noise or 0.0
        if snr < 30:
            continue
        flux = np.ma.array(spectrum.data.flux.value, mask=spectrum.data.mask).compressed()
        flux = flux[np.isfinite(flux)]
        if len(flux) < 100:
            continue
        # DER_SNR (Stoehr et al. 2008): the noise from how much each sample
        # differs from those two steps away. It knows nothing of the app.
        noise = 1.482602 / np.sqrt(6) * np.median(np.abs(2 * flux[2:-2] - flux[:-4] - flux[4:]))
        stated.append(snr)
        seen.append(np.median(flux) / noise)
    assert len(stated) >= 5
    ratios = np.array(stated) / np.array(seen)
    assert np.all((ratios > 1 / 3) & (ratios < 3)), ratios
    assert max(stated) < 1000


def _place_of_type(spectral_type: str, subtype_if_none: int) -> float:
    """Put a spectral type such as "K2" on a number line from O0 to M9.

    Returns
    -------
    place : `float`
        The class's number plus a tenth of the subtype.
    """
    digit = spectral_type[1] if spectral_type[1:2].isdigit() else subtype_if_none
    return SPECTRAL_CLASSES.index(spectral_type[0]) + int(digit) / 10


def test_spectral_types_are_claimed_only_with_support(spectra: list[SimpleNamespace]) -> None:
    """A type needs enough light, and must agree with catalogs often enough."""
    judged, held = 0, 0
    for entry in spectra:
        spectrum = entry.spectrum
        claim = spectrum.classification
        if claim.spectral_type is None:
            continue
        name = entry.star.id
        wavelength = np.ma.array(spectrum.data.spectral_axis.value, mask=spectrum.data.mask).compressed()
        # A signal to noise of 5 is the least at which the shape of the
        # light means anything; 2500 Angstrom covers enough lines.
        assert spectrum.quality.signal_to_noise >= 5, name
        assert np.ptp(wavelength) >= 2500, name
        # Each claim says how sure it is, or says why it cannot.
        assert claim.spectral_type_range is not None, name
        assert claim.class_probability is not None or re.search(r"doubtful|emission", claim.reason), name
        catalog = entry.star.catalog.spectral_type if entry.star.catalog else None
        if catalog and catalog[0] in SPECTRAL_CLASSES:
            low, high = claim.spectral_type_range
            judged += 1
            held += _place_of_type(low, 0) <= _place_of_type(catalog, 5) <= _place_of_type(high, 9)
    # The app says its range holds the true type about 2 times in 3. With
    # about 15 catalog stars, half is 2 standard deviations below that; a
    # random range would hold it about 1 time in 3.
    assert judged >= 8
    assert held >= judged / 2, f"the range held the catalog type for {held} of {judged} stars"


def test_the_preview_keeps_stars_and_sky(library: SimpleNamespace) -> None:
    """The preview picture must exist, with a dark sky and visible stars."""
    stacked = Path(library.luminance.stacked_image)
    assert stacked.with_name(f"{stacked.stem}_preview.jpg").stat().st_size > 100_000
    processed = next(path for path in library.luminance.pictures if path.endswith("_processed.fits"))
    picture = np.array(fits.getdata(processed, memmap=False), dtype=float)
    sky = float(np.median(picture))
    assert 0.02 < sky < 0.5
    x, y = (np.round(value).astype(int) for value in library.stars)
    assert np.percentile(ndimage.maximum_filter(picture, 3)[y, x], 5) > sky + 0.2


def test_siril_runs_star_removal_and_keeps_stars_and_sky(library: SimpleNamespace) -> None:
    """Siril's star removal step must run and hand back both pictures.

    The program Siril starts is our test-only stand-in, not StarNet2, so only
    the hand-over is judged, never the quality of the star removal.
    """
    processed = next(path for path in library.luminance.pictures if path.endswith("_processed.fits"))
    folder = library.run_folder / "star_removal"
    folder.mkdir(exist_ok=True)
    shutil.copy(processed, folder / "picture.fits")
    executable = get_configuration().get_siril_executable()
    assert run_siril_script(str(folder), build_starnet_script("picture.fits"), executable)
    assert collect_starnet_outputs(str(folder))
    before = np.array(fits.getdata(processed, memmap=False), dtype=float)
    starless = np.array(fits.getdata(folder / STARLESS_NAME, memmap=False), dtype=float)
    stars = np.array(fits.getdata(folder / STARS_NAME, memmap=False), dtype=float)
    sky = float(np.median(before))
    x, y = (np.round(value).astype(int) for value in library.stars)
    light = before[y, x] - sky
    assert np.median(starless) == pytest.approx(sky, rel=0.1)
    assert np.median((starless[y, x] - sky) / light) < 0.2
    assert np.median(stars[y, x] / light) > 0.5


def test_the_notebook_numbers_have_not_moved(
    library: SimpleNamespace,
    spectra: list[SimpleNamespace],
    shared_factor: SimpleNamespace,
    golden: GoldenStore,
) -> None:
    """A change that moves a result must say so (a change detector only)."""
    quality = library.luminance.quality
    golden.check(
        "notebook_m13",
        "luminance_stack",
        {
            "nb_matched_star_count": quality.matched_star_count,
            "nb_named_star_count": len(library.luminance.field_stars),
            "nb_position_rms_arcsec": quality.position_rms_arcsec,
            "nb_star_width_px": quality.star_width_px,
            "nb_limiting_magnitude": quality.limiting_magnitude,
            "nb_sky_level_adu": float(np.median(library.stack)),
            "nb_flux_factor": float(np.median(shared_factor.ratio)),
            "nb_light_curve_count": library.app.stars.query(
                target=library.target, has_photometry=True, limit=0
            ).total,
        },
    )
    golden.check(
        "notebook_m13",
        "spectral_stack",
        {
            "nb_spectra_count": len(spectra),
            "nb_typed_spectra_count": sum(
                entry.spectrum.classification.spectral_type is not None for entry in spectra
            ),
        },
    )
