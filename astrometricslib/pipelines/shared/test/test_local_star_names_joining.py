"""Purpose: Tests for joining the Hipparcos and Bright Star catalogs.

Description: `look_up_local_star` and `local_stars_in_circle` join the IAU,
Hipparcos, Bright Star and Skiff entries of one star by HD number, else by
position after proper motion. The fixture files are a few rows in a temporary
folder in the real layouts; no test touches the network.
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.local_catalogs import (
    bright_star_names,
    hipparcos_stars,
    iau_star_names,
    skiff_types,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_hipparcos_and_bright_star_readers import (
    FAST_STAR_DEC,
    FAST_STAR_PM_DEC_MAS,
    FAST_STAR_RA,
    GAMMA_CAS_HIP_DEC,
    GAMMA_CAS_HIP_RA,
    bright_star_line,
    hipparcos_line,
    write_bright_stars,
    write_hipparcos,
)
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    GAMMA_CAS_DEC_DEG,
    GAMMA_CAS_RA_DEG,
    SKIFF_ROWS,
    write_skiff,
)
from astrometricslib.pipelines.shared.catalog_star_identity import most_familiar_name
from astrometricslib.pipelines.shared.local_star_names import (
    BRIGHT_STAR_SOURCE_NAME,
    HIPPARCOS_SOURCE_NAME,
    local_catalogs_are_present,
    local_stars_in_circle,
    look_up_local_star,
)

MOVED_DEC = FAST_STAR_DEC + 8.75 * FAST_STAR_PM_DEC_MAS / 3.6e6


@pytest.fixture(autouse=True)
def fresh_readers() -> None:
    """Forget every loaded catalog so a test starts from its own files."""
    for module in (skiff_types, iau_star_names, hipparcos_stars, bright_star_names):
        module._loaded.clear()


def _write_gamma_cas(folder: Path) -> None:
    """Write gam Cas into Skiff, Hipparcos and the Bright Star file.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    write_skiff(folder, SKIFF_ROWS[:3])
    write_hipparcos(
        folder,
        [
            hipparcos_line(
                4427,
                GAMMA_CAS_HIP_RA,
                GAMMA_CAS_HIP_DEC,
                25.65,
                -3.82,
                hd="5394",
                bd="+60  143",
                spectral_type="B0IVe",
            )
        ],
    )
    write_bright_stars(folder, [bright_star_line(264, "   Gam Cas", "  5394", "005642.5", "+604300")])


def test_gamma_cas_joins_three_catalogs_by_hd_number(tmp_path: Path) -> None:
    """One answer carries the HIP, HD, BD, Bayer and HR names."""
    _write_gamma_cas(tmp_path)

    answer = look_up_local_star(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 10.0, tmp_path)

    assert answer is not None
    assert answer.hd_id == "HD 5394"
    for name in ("HIP 4427", "HD 5394", "BD+60 143", "* gam Cas", "HR 264"):
        assert name in answer.identifiers
    assert answer.identifiers.count("* gam Cas") == 1
    assert answer.sources == (HIPPARCOS_SOURCE_NAME, BRIGHT_STAR_SOURCE_NAME, "Skiff B/mk")
    assert answer.spectral_type == "B0IV"
    assert answer.magnitude == pytest.approx(2.39)
    assert most_familiar_name(answer.identifiers) == "* gam Cas"
    assert len(local_stars_in_circle(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 0.01, tmp_path)) == 1


def test_bayer_name_comes_from_the_bright_star_catalog(tmp_path: Path) -> None:
    """Hipparcos alone gives HIP and HD; the Bayer name needs the BSC."""
    write_hipparcos(
        tmp_path,
        [hipparcos_line(4427, GAMMA_CAS_HIP_RA, GAMMA_CAS_HIP_DEC, 25.65, -3.82, hd="5394")],
    )
    without_bsc = look_up_local_star(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 10.0, tmp_path)
    write_bright_stars(tmp_path, [bright_star_line(264, "   Gam Cas", "  5394", "005642.5", "+604300")])
    with_bsc = look_up_local_star(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 10.0, tmp_path)

    assert without_bsc is not None and with_bsc is not None
    assert most_familiar_name(without_bsc.identifiers) == "HD 5394"
    assert most_familiar_name(with_bsc.identifiers) == "* gam Cas"
    assert local_catalogs_are_present(tmp_path) is True


def test_a_different_hd_number_keeps_two_stars_apart(tmp_path: Path) -> None:
    """Entries at one place with two HD numbers are two stars."""
    write_hipparcos(tmp_path, [hipparcos_line(1, 150.0, 20.0, 0.0, 0.0, hd="111")])
    write_bright_stars(tmp_path, [bright_star_line(5, "   Gam Leo", "   222", "100000.0", "+200000")])

    answers = local_stars_in_circle(150.0, 20.0, 0.01, tmp_path)

    assert sorted(answer.hd_id for answer in answers) == ["HD 111", "HD 222"]


def test_a_fast_star_joins_by_position_only_after_proper_motion(tmp_path: Path) -> None:
    """Hipparcos is 8.75 arcsec off the BSC place at 1991.25, 0.25 at J2000."""
    write_hipparcos(
        tmp_path,
        [hipparcos_line(99999, FAST_STAR_RA, FAST_STAR_DEC, 0.0, FAST_STAR_PM_DEC_MAS, vmag=" 8.10")],
    )
    # The catalog's J2000 position, rounded to the arcsecond; no HD number.
    write_bright_stars(tmp_path, [bright_star_line(7, "  7    Leo", "      ", "100000.0", "+200009")])

    answers = local_stars_in_circle(FAST_STAR_RA, MOVED_DEC, 0.01, tmp_path)

    assert len(answers) == 1
    assert answers[0].sources == (HIPPARCOS_SOURCE_NAME, BRIGHT_STAR_SOURCE_NAME)
    assert "HIP 99999" in answers[0].identifiers and "* 7 Leo" in answers[0].identifiers
    # Without the move the two entries would lie 8.75 arcsec apart: two stars.
    moved_back = hipparcos_stars.get_hipparcos_catalog(tmp_path).cone(
        FAST_STAR_RA, FAST_STAR_DEC, 1.0, 1991.25
    )
    assert moved_back[0].hip == 99999
    assert look_up_local_star(FAST_STAR_RA, FAST_STAR_DEC, 1.0, tmp_path) is None


def test_missing_new_catalogs_leave_the_skiff_answer_unchanged(tmp_path: Path) -> None:
    """With only Skiff on the disk the answer is Skiff's alone."""
    write_skiff(tmp_path, SKIFF_ROWS[:3])

    answer = look_up_local_star(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 10.0, tmp_path)

    assert answer is not None
    assert answer.sources == ("Skiff B/mk",)
    assert answer.identifiers == ("* gam Cas", "HD 5394")
    assert answer.spectral_type == "B0IV"
