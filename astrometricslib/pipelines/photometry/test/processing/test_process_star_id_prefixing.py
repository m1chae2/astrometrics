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
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.modeling.models import Gaussian2D

from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import wcs_from_solved_header
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import SeedStars
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.test.synthetic import drifted_frame_solves


def _write_single_star_fits(path: Path) -> None:
    """Write a synthetic light frame FITS file with one Gaussian source.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write the file.
    """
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


def _seed_stars(path: Path, *entries: tuple[str, str, float | None, float | None, str | None]) -> SeedStars:
    """Make the seed stars that sit at pixels of the frame.

    Parameters
    ----------
    path : `pathlib.Path`
        The frame, which `_solves` gives its sky map.
    *entries : `tuple`
        For each star ``(id, name, x, y, spectral_type)``: its id, its name,
        the pixel (0-based) it is at in the frame (`None` for a star with no
        sky position), and its catalog spectral type (`None` for no catalog
        values).

    Returns
    -------
    seeds : `SeedStars`
        The stars, with the sky position of each pixel and the catalog values
        that carry the spectral type.
    """
    wcs = wcs_from_solved_header(_solves(path)[str(path)].header)
    positions = [
        (np.nan, np.nan)
        if x is None or y is None
        else tuple(float(value) for value in wcs.all_pix2world(x, y, 0))
        for _, _, x, y, _ in entries
    ]
    count = len(entries)
    return SeedStars(
        ids=[entry[0] for entry in entries],
        names=[entry[1] for entry in entries],
        aliases=[[] for _ in entries],
        ra_deg=np.array([position[0] for position in positions]),
        dec_deg=np.array([position[1] for position in positions]),
        catalog_mag=np.full(count, np.nan),
        catalog_band=[None] * count,
        b_minus_v=np.full(count, np.nan),
        ambiguous=np.zeros(count, dtype=bool),
        listed_variable=np.zeros(count, dtype=bool),
        catalog=[
            None
            if entry[4] is None
            else CatalogValues(
                source="SIMBAD",
                job_id="",
                sky=SkyCoord(ra=position[0], dec=position[1], unit="deg"),
                spectral_type=entry[4],
            )
            for entry, position in zip(entries, positions, strict=True)
        ],
    )


def test_process_uses_plain_star_ids_by_default(tmp_path: Path) -> None:
    """Verify process() ids default to plain Star_N without a prefix."""
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path))

    assert analyzer.states
    assert analyzer.states[0].star_id == "Star_1"


def test_process_prefixes_star_ids_when_given(tmp_path: Path) -> None:
    """Verify process() prefixes ids with id_prefix when given."""
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), id_prefix="sess:")

    assert analyzer.states
    assert analyzer.states[0].star_id == "sess:Star_1"


def test_process_seeded_stars_keep_their_real_identity(tmp_path: Path) -> None:
    """Verify seed_stars are tracked with their own id/name.

    A seed star is placed from its sky position through the frame's own sky
    map, never from a pixel position, so it carries only its sky position.
    """
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    seeds = _seed_stars(path, ("* alf Lyr", "Vega", 32.0, 32.0, "A0Va"))
    expected_ra = float(seeds.ra_deg[0])

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), id_prefix="sess:", seed_stars=seeds)

    assert len(analyzer.states) == 1
    tracked = analyzer.states[0]
    # id_prefix is ignored for seeded stars -- they already have a real id
    assert tracked.star_id == "* alf Lyr"
    assert tracked.name == "Vega"
    assert tracked.ra_deg == pytest.approx(expected_ra)
    assert tracked.catalog is seeds.catalog[0]
    assert tracked.catalog.spectral_type == "A0Va"
    # Flux was actually measured at the seeded position, not left unset
    assert tracked.reference_flux > 0
    assert tracked.curve.flux.tolist() == [tracked.reference_flux]
    # The pixel the star was measured at follows from its sky position.
    assert tracked.x_px == pytest.approx(32.0, abs=0.05)
    assert tracked.y_px == pytest.approx(32.0, abs=0.05)


def test_process_seeded_stars_skip_entries_missing_a_sky_position(tmp_path: Path) -> None:
    """A seed star with no usable sky position is silently skipped."""
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    seeds = _seed_stars(
        path, ("* alf Lyr", "Vega", 32.0, 32.0, None), ("Unmatched", "Unmatched", None, None, None)
    )

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), seed_stars=seeds)

    assert len(analyzer.states) == 1
    assert analyzer.states[0].star_id == "* alf Lyr"


def test_process_excludes_seed_stars_with_no_signal_on_the_reference_frame(tmp_path: Path) -> None:
    """A seed star with no detectable flux on the reference frame is dropped.

    Tracking a star with no signal is a waste of memory and CPU. This
    verifies that such stars are ignored during photometry.
    """
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    # The second star is far from the one real source this frame contains --
    # blank sky, so net_flux (background-subtracted) has no real signal to
    # clamp to 0.
    seeds = _seed_stars(
        path,
        ("* alf Lyr", "Vega", 32.0, 32.0, None),
        ("Nothing_Here", "Nothing_Here", 20.0, 44.0, None),
    )

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), seed_stars=seeds)

    assert len(analyzer.states) == 1
    assert analyzer.states[0].star_id == "* alf Lyr"


def test_process_keeps_a_seed_star_with_only_marginal_signal(tmp_path: Path) -> None:
    """Verify the exclusion is a strict >0 gate, not a brightness floor.

    A faint but genuinely positive net flux must still be tracked --
    the filter targets stars with nothing to measure, not a magnitude
    cut.
    """
    path = tmp_path / "frame.fits"
    _write_single_star_fits(path)

    # A few pixels off the Gaussian's peak, still inside its wings.
    faint_but_real = _seed_stars(path, ("Faint_Star", "Faint_Star", 36.0, 32.0, None))

    analyzer = VariabilityAnalyzer()
    analyzer.process([str(path)], _solves(path), seed_stars=faint_but_real)

    assert len(analyzer.states) == 1
    assert analyzer.states[0].reference_flux > 0
