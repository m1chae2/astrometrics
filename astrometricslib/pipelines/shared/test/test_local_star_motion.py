"""Purpose: Tests for placing local catalog stars where a picture shows them.

Description: A star with a proper motion is not where its J2000 catalog entry
says on the night of a picture. `look_up_local_star` and
`local_stars_in_circle` take the date (`epoch`) and move each star with the
motion that Hipparcos or the Bright Star Catalogue gives. The fixture files
hold one fast star in the real layouts; no test touches the network.
"""

from pathlib import Path

import pytest
from astropy import units as u
from astropy.time import Time

from astrometricslib import StellarObject
from astrometricslib._internal.drivers.local_catalogs import (
    bright_star_names,
    hipparcos_stars,
    iau_star_names,
    skiff_types,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_hipparcos_and_bright_star_readers import (
    hipparcos_line,
    write_hipparcos,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    skiff_line,
    write_skiff,
)
from astrometricslib.pipelines.shared import optional_catalogs
from astrometricslib.pipelines.shared.local_star_names import (
    HIPPARCOS_SOURCE_NAME,
    SKIFF_SOURCE_NAME,
    apply_local_answer,
    epoch_of,
    local_stars_in_circle,
    look_up_local_star,
)

# The star moves 2 arcseconds north a year. Its J2000 place is the Skiff one;
# Hipparcos lists it where it was in 1991.25.
RA_DEG, J2000_DEC_DEG = 150.0, 20.0
PM_DEC_MAS = 2000.0
DEC_1991_DEG = J2000_DEC_DEG - 8.75 * PM_DEC_MAS / 3.6e6
# 26 years on: 52 arcseconds north of the J2000 place.
EPOCH = 2026.0
DEC_2026_DEG = J2000_DEC_DEG + 26.0 * PM_DEC_MAS / 3.6e6


@pytest.fixture(autouse=True)
def fresh_readers() -> None:
    """Forget every loaded catalog so a test starts from its own files."""
    optional_catalogs.forget_failed_catalogs()
    for module in (skiff_types, iau_star_names, hipparcos_stars, bright_star_names):
        module._loaded.clear()


@pytest.fixture
def catalogs(tmp_path: Path) -> Path:
    """Write the fast star into Hipparcos and Skiff.

    Returns
    -------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    write_hipparcos(
        tmp_path,
        [hipparcos_line(12345, RA_DEG, DEC_1991_DEG, 0.0, PM_DEC_MAS, vmag=" 0.80", hd="1234")],
    )
    write_skiff(
        tmp_path,
        [skiff_line("1943MKAtl.C......0M", "HD 1234", "10 00 00.00", "+20 00 00.0", "A7V")],
    )
    return tmp_path


def test_a_dated_search_finds_the_star_where_it_has_moved_to(catalogs: Path) -> None:
    """Without the date the star is 52 arcseconds from where the picture is."""
    assert look_up_local_star(RA_DEG, DEC_2026_DEG, 10.0, catalogs) is None

    answer = look_up_local_star(RA_DEG, DEC_2026_DEG, 10.0, catalogs, EPOCH)

    assert answer is not None
    assert answer.hd_id == "HD 1234"
    assert answer.separation_arcsec < 0.2
    assert (answer.ra_deg, answer.dec_deg) == pytest.approx((RA_DEG, DEC_2026_DEG), abs=1e-4)
    # The catalog's own place stays in the answer for the star's record.
    assert answer.j2000_dec_deg == pytest.approx(J2000_DEC_DEG, abs=1e-4)


def test_the_entry_with_no_motion_moves_with_the_star(catalogs: Path) -> None:
    """The Skiff type comes with it, though Skiff lists the J2000 place."""
    [answer] = local_stars_in_circle(RA_DEG, DEC_2026_DEG, 5.0 / 3600.0, catalogs, EPOCH)

    assert set(answer.sources) == {HIPPARCOS_SOURCE_NAME, SKIFF_SOURCE_NAME}
    assert answer.spectral_type == "A7V"


def test_a_star_that_has_left_the_circle_is_not_listed(catalogs: Path) -> None:
    """At its J2000 place there is nothing on the night of the picture."""
    assert len(local_stars_in_circle(RA_DEG, J2000_DEC_DEG, 5.0 / 3600.0, catalogs)) == 1
    assert local_stars_in_circle(RA_DEG, J2000_DEC_DEG, 5.0 / 3600.0, catalogs, EPOCH) == []


def test_the_stars_record_keeps_the_j2000_catalog_place(catalogs: Path) -> None:
    """The record's catalog position is the catalog's, not the picture's."""
    answer = look_up_local_star(RA_DEG, DEC_2026_DEG, 10.0, catalogs, EPOCH)
    assert answer is not None
    star = StellarObject(id="FIELD_J1", name="FIELD_J1")

    apply_local_answer(star, answer)

    assert star.id == "HD 1234"
    assert star.catalog is not None
    assert star.catalog.sky.dec.to_value(u.deg) == pytest.approx(J2000_DEC_DEG, abs=1e-4)


def test_the_epoch_of_a_picture_is_its_julian_year() -> None:
    """No date gives no epoch, which keeps the J2000 places."""
    assert epoch_of(None) is None
    assert epoch_of(Time("2000-01-01T12:00:00", scale="utc")) == pytest.approx(2000.0, abs=1e-3)
