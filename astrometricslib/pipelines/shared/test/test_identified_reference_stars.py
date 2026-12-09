"""Purpose: Unit tests for reference stars built from an identification.

Description: A pipeline names the stars of a stack with the stars its
identification lists. These tests check which identification stars become
reference stars (detected and catalog-only ones with a library id), how a
brightness limit and a kept position act, how a star's id, magnitude and
pixel position are set, and how a star listed twice is removed (by id, by
Gaia number and by position) while two Gaia stars close together stay two.
"""

import pytest

from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.identified_reference_stars import (
    reference_stars_from_identification,
    remove_repeated_stars,
)

_ARCSEC_DEGREES = 1.0 / 3600.0


def _star(
    index: int,
    kind: str = "matched",
    *,
    ra: float = 100.0,
    dec: float = 20.0,
    g_mag: float | None = 10.0,
    gaia: int | None = None,
    library_id: str | None = "",
) -> NamedDetection:
    """Build one identification star.

    Parameters
    ----------
    index : `int`
        Makes the id, the pixel position and, unless given, the Gaia number.
    kind : `str`, optional
        The star's kind.
    ra, dec : `float`, optional
        The sky position in degrees.
    g_mag : `float`, optional
        The Gaia G magnitude.
    gaia : `int`, optional
        The Gaia number. Defaults to `index`.
    library_id : `str`, optional
        The library id. The default gives ``Gaia DR3 <gaia>``; `None`
        gives none.

    Returns
    -------
    star : `NamedDetection`
        The star.
    """
    number = index if gaia is None else gaia
    if library_id == "":
        library_id = f"Gaia DR3 {number}"
    return NamedDetection(
        id=f"{kind}-{index}",
        name=f"Star {index}",
        kind=kind,
        x=10.0 + index,
        y=20.0,
        ra_deg=ra,
        dec_deg=dec,
        g_mag=g_mag,
        gaia_source_id=str(number),
        aliases=["alias"],
        library_id=library_id,
    )


def _identification(stars: list[NamedDetection]) -> StackIdentification:
    """Wrap stars in an identification.

    Returns
    -------
    identification : `StackIdentification`
        The identification.
    """
    return StackIdentification(
        path="stack.fits",
        width=100,
        height=100,
        solution_reused=True,
        stars=stars,
        matched_count=len(stars),
        unmatched_count=0,
        catalog_only_count=0,
        gaia_depth=19.0,
        catalog_only_limit=17.0,
    )


def test_detected_and_catalog_only_stars_with_a_library_id_are_references() -> None:
    """Verify a library id makes a reference, detected or not."""
    stars = [
        _star(1),
        _star(2, "catalog_only", ra=100.1),
        _star(3, "unmatched", library_id=None),
        _star(4, ra=100.2, library_id=None),
    ]

    references = reference_stars_from_identification(_identification(stars))

    assert [star.id for star in references] == ["Gaia DR3 1", "Gaia DR3 2"]


def test_a_reference_star_carries_the_identifications_facts() -> None:
    """Verify the identification's facts are set on the reference star."""
    (reference,) = reference_stars_from_identification(_identification([_star(7, g_mag=8.25)]))

    assert reference.id == "Gaia DR3 7"
    assert reference.name == "Star 7"
    assert reference.aliases == ["alias"]
    assert reference.right_ascension == pytest.approx(100.0)
    assert reference.magnitude == pytest.approx(8.25)
    assert reference.gaia_dr3_source_id == 7
    assert reference.is_catalog_identified
    assert reference.star_data == {"xcentroid": 16.0, "ycentroid": 19.0}


def test_stars_are_listed_brightest_first_and_a_star_with_no_magnitude_last() -> None:
    """Verify the order the placement step reads."""
    stars = [
        _star(1, g_mag=12.0),
        _star(2, ra=100.1, g_mag=None),
        _star(3, ra=100.2, g_mag=5.0),
    ]

    references = reference_stars_from_identification(_identification(stars))

    assert [star.id for star in references] == ["Gaia DR3 3", "Gaia DR3 1", "Gaia DR3 2"]


def test_the_faint_limit_drops_faint_stars_but_not_stars_with_no_magnitude() -> None:
    """Verify the cut keeps stars that Gaia gives no magnitude."""
    stars = [
        _star(1, g_mag=14.0),
        _star(2, ra=100.1, g_mag=15.5),
        _star(3, ra=100.2, g_mag=None),
    ]

    references = reference_stars_from_identification(_identification(stars), faint_limit_g=15.0)

    assert [star.id for star in references] == ["Gaia DR3 1", "Gaia DR3 3"]


def test_the_star_nearest_the_kept_position_stays_below_the_faint_limit() -> None:
    """Verify only the nearest star within the radius is kept past the cut."""
    stars = [
        _star(1, g_mag=18.0, ra=100.0),
        _star(2, g_mag=18.0, ra=100.0 + 5.0 * _ARCSEC_DEGREES),
        _star(3, g_mag=18.0, ra=101.0),
    ]

    references = reference_stars_from_identification(
        _identification(stars), faint_limit_g=15.0, always_keep_near=(100.0, 20.0, 30.0)
    )

    assert [star.id for star in references] == ["Gaia DR3 1"]


def test_no_star_is_kept_past_the_cut_when_none_is_within_the_radius() -> None:
    """Verify a distant star is not mistaken for the target's star."""
    references = reference_stars_from_identification(
        _identification([_star(1, g_mag=18.0, ra=101.0)]),
        faint_limit_g=15.0,
        always_keep_near=(100.0, 20.0, 30.0),
    )

    assert references == []


def test_a_library_id_listed_twice_is_kept_once() -> None:
    """Verify the brighter listing of a repeated library id stays."""
    stars = [_star(1, g_mag=9.0), _star(2, "catalog_only", ra=100.1, g_mag=8.0, gaia=1)]

    references = reference_stars_from_identification(_identification(stars))

    assert [(star.id, star.magnitude) for star in references] == [("Gaia DR3 1", 8.0)]


def _record(star_id: str, ra: float, gaia: int | None = None) -> StellarObject:
    """Build a saved-star record.

    Returns
    -------
    star : `StellarObject`
        The star, at declination 20.
    """
    star = StellarObject(id=star_id, name=star_id, right_ascension=ra, declination=20.0)
    star.gaia_dr3_source_id = gaia
    return star


def test_a_repeat_by_gaia_number_is_removed_wherever_it_lies() -> None:
    """Verify the same Gaia number is one star, wherever it lies."""
    first = _record("Gaia DR3 1", 100.0, 1)
    second = _record("HD 1", 101.0, 1)

    kept, removed = remove_repeated_stars([first, second])

    assert [star.id for star in kept] == ["Gaia DR3 1"]
    assert removed == 1


def test_a_repeat_by_position_is_removed_when_a_star_has_no_gaia_number() -> None:
    """Verify a name-keyed star at a listed star's position is that star."""
    first = _record("Gaia DR3 1", 100.0, 1)
    second = _record("* alf Test", 100.0 + 2.0 * _ARCSEC_DEGREES)

    kept, _removed = remove_repeated_stars([first, second])

    assert [star.id for star in kept] == ["Gaia DR3 1"]


def test_two_gaia_numbers_close_together_are_two_stars() -> None:
    """Verify a close double star keeps both its stars."""
    first = _record("Gaia DR3 1", 100.0, 1)
    second = _record("Gaia DR3 2", 100.0 + 1.0 * _ARCSEC_DEGREES, 2)

    kept, removed = remove_repeated_stars([first, second])

    assert len(kept) == 2
    assert removed == 0


def test_a_star_beyond_the_position_limit_is_a_different_star() -> None:
    """Verify only stars within the same-star distance are repeats."""
    first = _record("Gaia DR3 1", 100.0, 1)
    second = _record("* far", 100.0 + 10.0 * _ARCSEC_DEGREES)

    kept, _removed = remove_repeated_stars([first, second])

    assert len(kept) == 2
