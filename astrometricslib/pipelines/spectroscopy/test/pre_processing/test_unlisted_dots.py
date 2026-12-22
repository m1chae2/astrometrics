"""Purpose: Tests for the dots of stars a run did not place.

Description: A star missing from the library can put its dot on another
star's trail, where it looks like an emission line (Gaia DR3
427363333447612544 on BD+60 114). These tests check that such a dot is listed
from the Gaia tiles and blanked, and that a real emission line is never
blanked, with or without a faint star on it or beside it.
"""

from types import SimpleNamespace

import numpy as np
import pytest
from astropy.table import Table
from astropy.wcs import WCS

from astrometricslib.pipelines.spectroscopy.pre_processing import unlisted_dots
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction import (
    StarTrace,
    zero_order_flux,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.other_dot_samples import (
    find_samples_under_other_dots,
)

_LIMIT = 0.05
_TRAIL_ROW = 60.0
_OWN_LIGHT = 1000.0
_LINE = 100
_ALONG = (1.0, 0.0)


def _gaussian(position: np.ndarray, center: float, sigma: float) -> np.ndarray:
    """Give a Gaussian of total 1 on whole pixels.

    Returns
    -------
    profile : `numpy.ndarray`
        The share of the light at each position.
    """
    return np.exp(-0.5 * ((position - center) / sigma) ** 2) / (sigma * np.sqrt(2 * np.pi))


def _trail(
    line_light: float = 0.0, dot: tuple[float, float, float] | None = None
) -> tuple[StarTrace, np.ndarray]:
    """Build a horizontal trail with an emission line and another star's dot.

    Parameters
    ----------
    line_light : `float`
        The light of the emission line at column `_LINE`.
    dot : `tuple`, optional
        The ``(x, y, flux)`` of the dot really on the picture.

    Returns
    -------
    trace, image : `tuple`
        The reading, one sample a column, and the noisy picture.
    """
    rows, columns = np.arange(121, dtype=float), np.arange(200, dtype=float)
    light = _OWN_LIGHT + line_light * _gaussian(columns, _LINE, 1.5)
    image = np.outer(_gaussian(rows, _TRAIL_ROW, 1.2), light)
    if dot is not None:
        image += dot[2] * np.outer(_gaussian(rows, dot[1], 1.3), _gaussian(columns, dot[0], 1.3))
    image += np.random.default_rng(1).normal(0.0, 3.0, image.shape)
    box = slice(int(_TRAIL_ROW) - 3, int(_TRAIL_ROW) + 4)
    trace = StarTrace(
        x_px=columns,
        y_px=np.full(columns.size, _TRAIL_ROW),
        distance_px=columns,
        box_flux=image[box].sum(axis=0),
        box_half_width_px=np.full(columns.size, 3.0),
        zero_order_x_px=-300.0,
        zero_order_y_px=_TRAIL_ROW,
    )
    return trace, image


@pytest.mark.parametrize("map_error_px", [-1.0, 0.0, 1.0])
def test_an_unlisted_dot_on_the_box_is_blanked(map_error_px: float) -> None:
    """The dot is blanked whole, also when the map is a pixel off."""
    flux = 5.0 * _OWN_LIGHT
    trace, image = _trail(dot=(_LINE, _TRAIL_ROW, flux))
    found = find_samples_under_other_dots(
        trace, _ALONG, [], _LIMIT, image, [(_LINE + map_error_px, _TRAIL_ROW, flux)]
    )
    assert found.is_bad[_LINE - 3 : _LINE + 4].all()
    assert found.is_bad.sum() <= 14
    assert len(found.dots) == 1


@pytest.mark.parametrize("line_light", [3.0, 10.0, 50.0])
@pytest.mark.parametrize("offset_px", [0.0, 2.0, 8.0])
def test_a_real_emission_line_is_kept_under_a_faint_star(line_light: float, offset_px: float) -> None:
    """A line the star's light cannot explain is the trail's own."""
    faint = (_LINE + offset_px, _TRAIL_ROW, 0.9 * _OWN_LIGHT)
    trace, image = _trail(line_light * _OWN_LIGHT, dot=faint)
    found = find_samples_under_other_dots(trace, _ALONG, [], _LIMIT, image, [faint])
    assert not found.is_bad[_LINE - 2 : _LINE + 3].any()


@pytest.mark.parametrize(("light_over_noise", "is_blanked"), [(3.0, False), (4.5, False), (6.0, True)])
@pytest.mark.parametrize("shared", [(), (0.6, 0.2)])
def test_a_dot_lost_in_the_noise_blanks_nothing(
    light_over_noise: float, is_blanked: bool, shared: tuple[float, ...]
) -> None:
    """Only a dot that stands out from its samples' noise costs samples."""
    flux = 2.0 * _OWN_LIGHT
    dot = (_LINE, _TRAIL_ROW, flux)
    trace, _ = _trail(dot=dot)
    # The dot covers 7 samples. Noise that neighbors share adds up to more.
    pairs = 7.0 + 2.0 * sum(share * (7 - apart) for apart, share in enumerate(shared, 1))
    errors = np.full(trace.x_px.size, flux / (light_over_noise * np.sqrt(pairs)))
    found = find_samples_under_other_dots(trace, _ALONG, [], _LIMIT, None, [dot], errors, shared)
    assert found.is_bad.any() == is_blanked


def test_a_star_beside_the_box_blanks_nothing() -> None:
    """A dot that only reaches a sky strip is left to the clipped sky level."""
    beside = (_LINE, _TRAIL_ROW + 14.0, 2.0 * _OWN_LIGHT)
    trace, image = _trail(dot=beside)
    found = find_samples_under_other_dots(trace, _ALONG, [], _LIMIT, image, [beside])
    assert not found.is_bad.any()
    assert not found.dots
    assert not found.dots_below_limit


def _sky_map() -> WCS:
    """Build a sky map of 2 arcseconds a pixel.

    Returns
    -------
    sky_map : `astropy.wcs.WCS`
        The map, centered on the middle of the test picture.
    """
    sky_map = WCS(naxis=2)
    sky_map.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    sky_map.wcs.crval = [12.0, 60.0]
    sky_map.wcs.crpix = [200.0, 200.0]
    sky_map.wcs.cdelt = [-2.0 / 3600.0, 2.0 / 3600.0]
    return sky_map


def test_only_gaia_stars_become_dots_and_their_light_comes_from_the_magnitude(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bright spot with no star there, such as a line, is never listed."""
    placed = [(50.0 + 30.0 * index, 50.0) for index in range(8)]
    missing, bright_spot = (200.0, 300.0), (120.0, 300.0)
    rows, columns = np.indices((400, 400))
    image = np.zeros((400, 400))
    for (x, y), light in [*((spot, 1000.0) for spot in placed), (missing, 9000.0), (bright_spot, 9000.0)]:
        image += light * np.exp(-0.5 * ((columns - x) ** 2 + (rows - y) ** 2) / 1.3**2)
    sky_map = _sky_map()
    ra, dec = sky_map.all_pix2world(*np.transpose([*placed, missing]), 0)
    table = Table({"ra": ra, "dec": dec, "phot_g_mean_mag": [10.0] * 8 + [12.5]})
    field = SimpleNamespace(table=table, missing_tiles=[], tiles=[1])
    monkeypatch.setattr(unlisted_dots, "load_field_gaia_stars", lambda *_: field)

    dots = unlisted_dots.find_unlisted_dots(image, sky_map, placed)

    assert len(dots) == 1
    assert dots[0][:2] == pytest.approx(missing, abs=0.01)
    # 2.5 magnitudes fainter than the placed stars is a tenth of their light.
    assert dots[0][2] == pytest.approx(0.1 * zero_order_flux(image, 50.0, 50.0), rel=0.01)


def test_without_a_sky_map_or_gaia_stars_nothing_is_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run goes on with the placed dots alone."""
    image = np.zeros((400, 400))
    assert unlisted_dots.find_unlisted_dots(image, None, [(50.0, 50.0)]) == []
    empty = SimpleNamespace(table=None, missing_tiles=[1], tiles=[1])
    monkeypatch.setattr(unlisted_dots, "load_field_gaia_stars", lambda *_: empty)
    assert unlisted_dots.find_unlisted_dots(image, _sky_map(), [(50.0, 50.0)]) == []
