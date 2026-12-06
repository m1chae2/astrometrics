"""Unit tests for VariabilityAnalyzer.process()'s id_prefix parameter.

Session-scoped photometry runs one independent process() call per
observing session (pixel-position re-centroiding against a single
reference frame only holds within one session's consistent framing).
Since Star_N ids are otherwise only unique within a single process()
call, each session's call must be able to give its stars a distinct,
deterministic id prefix so they don't collide when recorded together.
"""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.modeling.models import Gaussian2D

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import wcs_from_solved_header
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.test.synthetic import drifted_frame_solves


def _write_single_star_fits(path) -> None:  # ruff: ignore[missing-type-function-argument]
    """Write a synthetic light frame FITS file with one Gaussian source."""
    rng = np.random.default_rng(0)
    data = rng.normal(100.0, 5.0, (64, 64)).astype(np.float32)
    yy, xx = np.mgrid[0:64, 0:64]
    data += Gaussian2D(5000.0, 32.0, 32.0, 2.0, 2.0)(xx, yy)
    header = fits.Header()
    header["DATE-OBS"] = "2026-01-01T00:00:00"
    fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(path, overwrite=True)


def _solves(path: Path) -> dict:
    """Give the one frame its plate solution.

    Parameters
    ----------
    path : `pathlib.Path`
        The frame, 64 by 64 pixels.

    Returns
    -------
    solves : `dict`
        The frame's solved header, keyed by its path as text.
    """
    return drifted_frame_solves([str(path)], (64, 64))


def _seed_at(path: Path, star_id: str, name: str, x: float, y: float) -> StellarObject:
    """Make a seed star that sits at a pixel of the frame.

    Parameters
    ----------
    path : `pathlib.Path`
        The frame, which `_solves` gives its sky map.
    star_id, name : `str`
        The star's id and name.
    x, y : `float`
        The pixel (0-based) the star is at in the frame.

    Returns
    -------
    star : `StellarObject`
        A star with the sky position of that pixel and no pixel position.
    """
    wcs = wcs_from_solved_header(_solves(path)[str(path)].header)
    right_ascension, declination = wcs.all_pix2world(x, y, 0)
    star = StellarObject(id=star_id, name=name)
    star.right_ascension = float(right_ascension)
    star.declination = float(declination)
    return star


def test_process_uses_plain_star_ids_by_default(tmp_path: Path) -> None:
    """Verify process() ids default to plain Star_N without a prefix."""
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path))

    assert analyzer.stellar_objects
    assert analyzer.stellar_objects[0].id == "Star_1"


def test_process_prefixes_star_ids_when_given(tmp_path: Path) -> None:
    """Verify process() prefixes ids with id_prefix when given."""
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), id_prefix="sess:")

    assert analyzer.stellar_objects
    assert analyzer.stellar_objects[0].id == "sess:Star_1"


def test_process_seeded_stars_keep_their_real_identity(tmp_path: Path) -> None:
    """Verify seed_stars are tracked with their own id/name.

    A seed star is placed from its sky position through the frame's own sky
    map, never from a pixel position, so it carries only its sky position.
    """
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    seed_star = _seed_at(path, "* alf Lyr", "Vega", 32.0, 32.0)
    seed_star.spectral_type = "A0Va"
    expected_ra = seed_star.right_ascension

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), id_prefix="sess:", seed_stars=[seed_star])

    assert len(analyzer.stellar_objects) == 1
    tracked = analyzer.stellar_objects[0]
    # id_prefix is ignored for seeded stars -- they already have a real id
    assert tracked.id == "* alf Lyr"
    assert tracked.name == "Vega"
    assert tracked.right_ascension == pytest.approx(expected_ra)
    assert tracked.spectral_type == "A0Va"
    # Flux was actually measured at the seeded position, not left unset
    assert tracked.flux > 0
    assert tracked.photometry is not None
    assert tracked.photometry.fluxes == [tracked.flux]
    # The pixel the star was measured at follows from its sky position.
    assert tracked.star_data["xcentroid"] == pytest.approx(32.0, abs=0.05)
    assert tracked.star_data["ycentroid"] == pytest.approx(32.0, abs=0.05)


def test_process_seeded_stars_skip_entries_missing_a_sky_position(tmp_path: Path) -> None:
    """A seed star with no usable sky position is silently skipped."""
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    good_star = _seed_at(path, "* alf Lyr", "Vega", 32.0, 32.0)
    positionless_star = StellarObject(id="Unmatched", name="Unmatched")
    positionless_star.star_data = {"xcentroid": 32.0, "ycentroid": 32.0}

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), seed_stars=[good_star, positionless_star])

    assert len(analyzer.stellar_objects) == 1
    assert analyzer.stellar_objects[0].id == "* alf Lyr"


def test_process_excludes_seed_stars_with_no_signal_on_the_reference_frame(tmp_path: Path) -> None:
    """A seed star with no detectable flux on the reference frame is dropped.

    Tracking a star with no signal is a waste of memory and CPU. This
    verifies that such stars are ignored during photometry.
    """
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    on_the_real_star = _seed_at(path, "* alf Lyr", "Vega", 32.0, 32.0)
    # Far from the one real source this frame contains -- blank sky, so
    # net_flux (background-subtracted) has no real signal to clamp to 0.
    on_blank_sky = _seed_at(path, "Nothing_Here", "Nothing_Here", 20.0, 44.0)

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), seed_stars=[on_the_real_star, on_blank_sky])

    assert len(analyzer.stellar_objects) == 1
    assert analyzer.stellar_objects[0].id == "* alf Lyr"


def test_process_keeps_a_seed_star_with_only_marginal_signal(tmp_path: Path) -> None:
    """Verify the exclusion is a strict >0 gate, not a brightness floor.

    A faint but genuinely positive net flux must still be tracked --
    the filter targets stars with nothing to measure, not a magnitude
    cut.
    """
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    # A few pixels off the Gaussian's peak, still inside its wings.
    faint_but_real = _seed_at(path, "Faint_Star", "Faint_Star", 36.0, 32.0)

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), seed_stars=[faint_but_real])

    assert len(analyzer.stellar_objects) == 1
    assert analyzer.stellar_objects[0].flux > 0
