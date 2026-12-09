"""Purpose: Unit tests for the stars a spectral frame is registered against.

Description: Registration hands a spectral star the name of whichever reference
star lines up with it by pixel geometry, so the reference stars have to come
from the frame's own part of the sky. These tests check that stars far from the
frame centre are left out of the target's saved stars, that nothing is ruled
out when the frame centre is unknown, and that the reference list is built from
the stack's identification (matched and catalog-only stars, a brightness cut,
the target's own star, the saved stars outside the footprint, and no star
twice, also when the library's name for the target star lies more than the
repeat tolerance from the identification's).
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord
from astropy.wcs import WCS

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess, StarPosition, StarSummary
from astrometricslib.models.stack_identification import NamedDetection, StackIdentification
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.spectroscopy import runner
from astrometricslib.pipelines.spectroscopy.runner import (
    _field_center_for_registration,
    _identification_reference_stars,
    _saved_reference_candidates,
)

FIELD_CENTER = (292.68, 27.96)


def _star(star_id: str, ra: float | None, dec: float | None, targets: list[str]) -> StellarObject:
    """Build a catalog-identified star at a sky position.

    Returns
    -------
    star : `StellarObject`
        The star, tagged with the given target names.
    """
    star = StellarObject(id=star_id, name=star_id)
    star.right_ascension = ra
    star.declination = dec
    star.is_catalog_identified = True
    star.target_ids = targets
    return star


class _Catalog(AbstractCatalogAccess):
    """A stand-in for the database that the candidate search queries.

    Answers the same queries as `CatalogAccess`, from a list of stars, and
    refuses to hand back the whole catalog: the search must ask only for the
    stars it needs.
    """

    def __init__(self, stars: list[StellarObject]) -> None:
        """Keep the stars to hand back."""
        self._stars = stars

    def get(self, dataset_type: str, selector: dict[str, Any]) -> Any:
        """Refuse to return the whole catalog.

        Raises
        ------
        AssertionError
            Always: reading every star is what this search must not do.
        """
        raise AssertionError("the candidate search read the whole catalog")

    def put(self, obj: Any, dataset_type: str, selector: dict[str, Any]) -> None:
        """Do nothing; nothing here is saved."""

    def exists(self, dataset_type: str, selector: dict[str, Any]) -> bool:
        """Report that nothing exists.

        Returns
        -------
        found : `bool`
            Always `False`.
        """
        return False

    def get_local_path(self, dataset_type: str, selector: dict[str, Any]) -> str:
        """Return a placeholder path.

        Returns
        -------
        path : `str`
            An unused placeholder.
        """
        return ""

    def _summary(self, star: StellarObject) -> StarSummary:
        return StarSummary(
            id=star.id,
            name=star.name,
            right_ascension=star.right_ascension,
            declination=star.declination,
            target_ids=list(star.target_ids),
        )

    def list_star_summaries(
        self, target_id: str | None = None, limit: int | None = None
    ) -> list[StarSummary]:
        """List every star, or the stars of one target, in short form.

        Returns
        -------
        summaries : `list` [`StarSummary`]
            One summary per matching star.
        """
        return [self._summary(s) for s in self._stars if not target_id or target_id in s.target_ids]

    def list_stars_in_region(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_range: tuple[float, float] | None = None,
    ) -> list[StarSummary]:
        """List the stars within a circle of sky, by great-circle distance.

        Returns
        -------
        summaries : `list` [`StarSummary`]
            One summary per star with a position inside the circle.
        """
        center = SkyCoord(ra_degrees, dec_degrees, unit="deg")
        return [
            self._summary(s)
            for s in self._stars
            if s.right_ascension is not None
            and s.declination is not None
            and center.separation(SkyCoord(s.right_ascension, s.declination, unit="deg")).deg
            <= radius_degrees
        ]

    def list_position_only_stars(self, target_id: str | None = None) -> list[StarPosition]:
        """Return no position-only stars.

        Returns
        -------
        positions : `list` [`StarPosition`]
            Always empty.
        """
        return []

    def get_by_ids(self, dataset_type: str, ids: list[str]) -> list[StellarObject]:
        """Return the stars with the given ids.

        Returns
        -------
        stars : `list` [`StellarObject`]
            The stars found.
        """
        return [s for s in self._stars if s.id in set(ids)]


def test_own_target_stars_far_from_the_field_are_left_out() -> None:
    """A star an earlier bad run attached to the target is not trusted."""
    near = _star("near", 292.7, 28.0, ["Albireo"])
    far = _star("far", 98.07, 4.57, ["Albireo"])
    other_target = _star("other", 292.6, 27.9, ["Vega"])

    candidates = _saved_reference_candidates(
        SimpleNamespace(id="Albireo"), _Catalog([near, far, other_target]), FIELD_CENTER
    )

    assert [star.id for star in candidates] == ["near"]


def test_a_star_without_a_sky_position_is_left_out_when_the_field_is_known() -> None:
    """A position cannot be checked, so the star cannot be trusted."""
    unplaced = _star("unplaced", None, None, ["Albireo"])

    assert (
        _saved_reference_candidates(SimpleNamespace(id="Albireo"), _Catalog([unplaced]), FIELD_CENTER) == []
    )


def test_nothing_is_ruled_out_when_the_field_is_unknown() -> None:
    """Without a frame centre the target's own stars are all kept."""
    far = _star("far", 98.07, 4.57, ["Albireo"])

    candidates = _saved_reference_candidates(SimpleNamespace(id="Albireo"), _Catalog([far]), None)

    assert [star.id for star in candidates] == ["far"]


def _unflagged_star(star_id: str, ra: float | None, dec: float | None) -> StellarObject:
    """Build a star with a sky position whose identified flag is off.

    Returns
    -------
    star : `StellarObject`
        The star, attached to the Albireo target.
    """
    star = _star(star_id, ra, dec, ["Albireo"])
    star.is_catalog_identified = False
    return star


def test_a_named_star_with_a_position_is_a_reference_even_when_not_flagged() -> None:
    """Regression: `* alf Per` and `* gam Cas` were stored unflagged."""
    named = _unflagged_star("* alf Per", 292.7, 28.0)

    candidates = _saved_reference_candidates(SimpleNamespace(id="Albireo"), _Catalog([named]), FIELD_CENTER)

    assert [star.id for star in candidates] == ["* alf Per"]


def test_unflagged_anonymous_detections_and_unplaced_stars_are_not_references() -> None:
    """Only a real name with a sky position rescues an unflagged star."""
    anonymous = [
        _unflagged_star("Star_3", 292.7, 28.0),
        _unflagged_star("FIELD_J292.7_28.0", 292.7, 28.0),
        _unflagged_star("* bet Cyg", None, None),
    ]

    candidates = _saved_reference_candidates(SimpleNamespace(id="Albireo"), _Catalog(anonymous), None)

    assert candidates == []


def test_a_solved_position_is_preferred_over_the_header(tmp_path: Path) -> None:
    """The hint from a plate-solved stack wins; the header is the fallback."""
    from astropy.io import fits

    stack = tmp_path / "stack.fits"
    header = fits.Header()
    header["RA"] = 10.0
    header["DEC"] = 20.0
    fits.PrimaryHDU(data=[[0.0]], header=header).writeto(stack)

    assert _field_center_for_registration(str(stack), 1.5, 2.5) == (1.5, 2.5)
    assert _field_center_for_registration(str(stack), None, None) == (10.0, 20.0)
    assert _field_center_for_registration(str(tmp_path / "missing.fits"), None, None) is None


class _CountingCatalog(_Catalog):
    """A stand-in that remembers every id whose full record was read."""

    def __init__(self, stars: list[StellarObject]) -> None:
        """Keep the stars and start with no ids read."""
        super().__init__(stars)
        self.read_ids: list[str] = []

    def get_by_ids(self, dataset_type: str, ids: list[str]) -> list[StellarObject]:
        """Note the ids asked for, then return those stars.

        Returns
        -------
        stars : `list` [`StellarObject`]
            The stars found.
        """
        self.read_ids.extend(ids)
        return super().get_by_ids(dataset_type, ids)


def test_position_only_rows_are_never_read_in_full() -> None:
    """A FIELD_J row can never be a reference, so its record is not loaded."""
    named = _star("Gaia DR3 1", 292.7, 28.0, ["Albireo"])
    position_only = StellarObject(id="FIELD_J292.7000+28.0000", name="FIELD_J292.7000+28.0000")
    position_only.right_ascension = 292.7
    position_only.declination = 28.0
    position_only.target_ids = ["Albireo"]

    for field_center in (FIELD_CENTER, None):
        catalog = _CountingCatalog([named, position_only])
        candidates = _saved_reference_candidates(SimpleNamespace(id="Albireo"), catalog, field_center)
        assert [star.id for star in candidates] == ["Gaia DR3 1"]
        assert position_only.id not in catalog.read_ids


def _wcs(center: tuple[float, float], size: int = 1000) -> WCS:
    """Build a sky map of a square stack, 2 arcseconds a pixel, north up.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The map; pixel (size / 2, size / 2) is the center.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = list(center)
    wcs.wcs.crpix = [size / 2.0 + 0.5, size / 2.0 + 0.5]
    wcs.wcs.cdelt = [-2.0 / 3600.0, 2.0 / 3600.0]
    return wcs


def _detection(
    index: int,
    kind: str,
    ra: float,
    dec: float,
    g_mag: float | None,
    library_id: str | None,
    gaia: int | None,
) -> NamedDetection:
    """Build one star of an identification.

    Returns
    -------
    star : `NamedDetection`
        The star, 1-based pixels at the origin.
    """
    return NamedDetection(
        id=f"{kind}-{index}",
        name=library_id or "Unnamed star",
        kind=kind,
        x=100.0 + index,
        y=200.0,
        ra_deg=ra,
        dec_deg=dec,
        g_mag=g_mag,
        gaia_source_id=None if gaia is None else str(gaia),
        library_id=library_id,
    )


def _identification(stars: list[NamedDetection]) -> StackIdentification:
    """Wrap stars in an identification of a 1000 by 1000 stack.

    Returns
    -------
    identification : `StackIdentification`
        The identification.
    """
    return StackIdentification(
        path="stack.fits",
        width=1000,
        height=1000,
        solution_reused=True,
        stars=stars,
        matched_count=sum(1 for star in stars if star.kind == "matched"),
        unmatched_count=0,
        catalog_only_count=sum(1 for star in stars if star.kind == "catalog_only"),
        gaia_depth=19.0,
        catalog_only_limit=17.0,
    )


def _references(
    stars: list[NamedDetection],
    saved: list[StellarObject],
    monkeypatch: pytest.MonkeyPatch,
    target_position: tuple[float, float] | None = None,
) -> list[StellarObject]:
    """Run the reference search on an identification and a list of saved stars.

    Returns
    -------
    references : `list` [`StellarObject`]
        The reference stars.
    """
    monkeypatch.setattr(runner, "read_stack_wcs", lambda _path: _wcs(FIELD_CENTER))
    monkeypatch.setattr(runner, "resolve_target_center_hint", lambda _target: target_position or (None, None))
    target = SimpleNamespace(id="Albireo", ra=None, dec=None)
    return _identification_reference_stars(
        target, _Catalog(saved), _identification(stars), "stack.fits", FIELD_CENTER
    )


def test_the_identifications_matched_and_catalog_only_stars_are_references(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A saturated star is only a catalog-only star, and is listed."""
    stars = [
        _detection(1, "matched", 292.68, 27.96, 9.0, "Gaia DR3 1", 1),
        _detection(2, "catalog_only", 292.69, 27.97, 5.0, "Gaia DR3 2", 2),
        _detection(3, "unmatched", 292.70, 27.98, None, None, None),
    ]

    references = _references(stars, [], monkeypatch)

    assert [star.id for star in references] == ["Gaia DR3 2", "Gaia DR3 1"]
    assert references[0].gaia_dr3_source_id == 2
    assert references[0].is_catalog_identified


def test_a_star_fainter_than_the_cut_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """A star fainter than the cut is not a reference."""
    limit = runner.REFERENCE_FAINT_LIMIT_G.default
    stars = [
        _detection(1, "matched", 292.68, 27.96, limit - 0.1, "Gaia DR3 1", 1),
        _detection(2, "matched", 292.69, 27.97, limit + 0.1, "Gaia DR3 2", 2),
    ]

    assert [star.id for star in _references(stars, [], monkeypatch)] == ["Gaia DR3 1"]


def test_the_targets_own_star_is_kept_below_the_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    """The target's own star is kept however faint it is."""
    faint = runner.REFERENCE_FAINT_LIMIT_G.default + 1.0
    stars = [
        _detection(1, "matched", 292.68, 27.96, faint, "Gaia DR3 1", 1),
        _detection(2, "matched", 292.70, 27.98, faint, "Gaia DR3 2", 2),
    ]

    references = _references(stars, [], monkeypatch, target_position=(292.68, 27.96))

    assert [star.id for star in references] == ["Gaia DR3 1"]


def test_the_saved_target_star_and_the_identifications_are_one_star(monkeypatch: pytest.MonkeyPatch) -> None:
    """A SIMBAD-named target star 5.8 arcseconds off its Gaia entry is one.

    The listed star keeps the Gaia position, magnitude and number and takes
    the saved name, so the spectrum is saved on the record the library holds.
    """
    ra, dec = FIELD_CENTER
    gaia_star = _detection(1, "catalog_only", ra, dec, 2.06, "Gaia DR3 1", 1)
    saved = _star("* gam Cas", ra, dec + 5.8 / 3600.0, ["Albireo"])

    references = _references([gaia_star], [saved], monkeypatch, target_position=(ra, dec))

    assert [star.id for star in references] == ["* gam Cas"]
    assert references[0].name == "* gam Cas"
    assert references[0].gaia_dr3_source_id == 1
    assert references[0].right_ascension == ra
    assert "Gaia DR3 1" in references[0].aliases


def test_a_saved_target_star_with_another_gaia_number_is_not_merged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two stars with different Gaia numbers stay two stars."""
    ra, dec = FIELD_CENTER
    gaia_star = _detection(1, "catalog_only", ra, dec, 2.06, "Gaia DR3 1", 1)
    saved = _star("Gaia DR3 2", ra, dec + 5.8 / 3600.0, ["Albireo"])
    saved.gaia_dr3_source_id = 2

    references = _references([gaia_star], [saved], monkeypatch, target_position=(ra, dec))

    assert sorted(star.id for star in references) == ["Gaia DR3 1", "Gaia DR3 2"]


def test_a_saved_star_outside_the_footprint_is_added(monkeypatch: pytest.MonkeyPatch) -> None:
    """The spectral field may reach beyond the identification's stack."""
    inside = _star("Gaia DR3 5", FIELD_CENTER[0], FIELD_CENTER[1] + 0.01, ["Albireo"])
    outside = _star("Gaia DR3 6", FIELD_CENTER[0], FIELD_CENTER[1] + 0.40, ["Albireo"])
    stars = [_detection(1, "matched", 292.68, 27.96, 9.0, "Gaia DR3 1", 1)]

    references = _references(stars, [inside, outside], monkeypatch)

    assert sorted(star.id for star in references) == ["Gaia DR3 1", "Gaia DR3 6"]


def test_a_saved_star_near_the_footprint_edge_is_added(monkeypatch: pytest.MonkeyPatch) -> None:
    """A star near the stack's edge may be missing from the identification."""
    edge_offset_deg = (500.0 - 5.0) * 2.0 / 3600.0
    edge = _star("Gaia DR3 8", FIELD_CENTER[0], FIELD_CENTER[1] + edge_offset_deg, ["Albireo"])

    references = _references(
        [_detection(1, "matched", 292.68, 27.96, 9.0, "Gaia DR3 1", 1)], [edge], monkeypatch
    )

    assert "Gaia DR3 8" in [star.id for star in references]


def test_the_saved_target_star_is_added_inside_the_footprint(monkeypatch: pytest.MonkeyPatch) -> None:
    """The target's own star may be a saved star only (Gaia lacks it)."""
    target_star = _star("* alf Per", FIELD_CENTER[0], FIELD_CENTER[1], ["Albireo"])
    neighbor = _star("Gaia DR3 9", FIELD_CENTER[0], FIELD_CENTER[1] + 0.02, ["Albireo"])

    references = _references([], [target_star, neighbor], monkeypatch, target_position=FIELD_CENTER)

    assert [star.id for star in references] == ["* alf Per"]


def test_a_saved_star_with_a_spectrum_the_identification_lacks_is_kept_inside_the_footprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A saved spectrum star the identification lacks is kept inside."""
    limit = runner.REFERENCE_FAINT_LIMIT_G.default
    missing = _star("Gaia DR3 20", FIELD_CENTER[0], FIELD_CENTER[1] + 0.02, ["Albireo"])
    no_spectrum = _star("Gaia DR3 21", FIELD_CENTER[0], FIELD_CENTER[1] - 0.02, ["Albireo"])
    cut_but_listed = _star("Gaia DR3 22", FIELD_CENTER[0] + 0.02, FIELD_CENTER[1], ["Albireo"])
    for star in (missing, cut_but_listed):
        star.spectroscopy.wavelengths_angstrom = [5000.0, 5100.0]
    stars = [
        _detection(1, "matched", 292.68, 27.96, 9.0, "Gaia DR3 1", 1),
        _detection(
            2,
            "matched",
            cut_but_listed.right_ascension,
            cut_but_listed.declination,
            limit + 1.0,
            "Gaia DR3 22",
            22,
        ),
    ]

    references = _references(stars, [missing, no_spectrum, cut_but_listed], monkeypatch)

    assert sorted(star.id for star in references) == ["Gaia DR3 1", "Gaia DR3 20"]


def test_a_star_listed_under_two_ids_is_kept_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A saved star with the same Gaia number is the listed star."""
    saved = _star("HD 1", FIELD_CENTER[0], FIELD_CENTER[1] + 0.40, ["Albireo"])
    saved.gaia_dr3_source_id = 1
    stars = [_detection(1, "matched", FIELD_CENTER[0], FIELD_CENTER[1] + 0.40, 9.0, "Gaia DR3 1", 1)]

    references = _references(stars, [saved], monkeypatch)

    assert [star.id for star in references] == ["Gaia DR3 1"]


def test_two_stars_at_one_position_are_kept_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A saved star with no Gaia number at a listed position is that star."""
    saved = _star("* bet Cyg", FIELD_CENTER[0], FIELD_CENTER[1] + 0.40, ["Albireo"])
    stars = [_detection(1, "matched", FIELD_CENTER[0], FIELD_CENTER[1] + 0.40, 3.0, "Gaia DR3 1", 1)]

    references = _references(stars, [saved], monkeypatch)

    assert [star.id for star in references] == ["Gaia DR3 1"]


def test_two_gaia_stars_close_together_are_both_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two Gaia numbers are two stars however close they sit."""
    stars = [
        _detection(1, "matched", FIELD_CENTER[0], FIELD_CENTER[1], 9.0, "Gaia DR3 1", 1),
        _detection(2, "matched", FIELD_CENTER[0], FIELD_CENTER[1] + 1.0 / 3600.0, 9.5, "Gaia DR3 2", 2),
    ]

    assert len(_references(stars, [], monkeypatch)) == 2


def test_a_full_catalog_only_list_that_ends_brighter_than_the_cut_is_reported(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Undetected stars between the list's end and the cut would be missing."""
    monkeypatch.setattr(runner, "CATALOG_ONLY_LIMIT", 2)
    stars = [
        _detection(1, "catalog_only", 292.68, 27.96, 5.0, "Gaia DR3 1", 1),
        _detection(2, "catalog_only", 292.69, 27.97, 6.0, "Gaia DR3 2", 2),
    ]

    with caplog.at_level("WARNING"):
        _references(stars, [], monkeypatch)

    assert "undetected stars between" in caplog.text


def test_the_adapter_refuses_a_stack_with_no_current_identification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The adapter refuses inside, as photometry does, with the same reason."""
    from astrometricslib.foundation.errors import ProcessingError
    from astrometricslib.pipelines.pipeline_base import PipelineRequest
    from astrometricslib.pipelines.shared.target_center_hint import SpectralStackSolution

    solution = SpectralStackSolution(wcs=_wcs(FIELD_CENTER), stack_path="imaging.fits", borrowed=True)
    monkeypatch.setattr(runner, "resolve_spectral_stack_solution", lambda _target, _path: solution)
    monkeypatch.setattr(runner, "read_stack_identification", lambda _path: None)
    request = PipelineRequest(
        target=SimpleNamespace(id="Albireo"),
        catalog_access=None,
        frames=None,
        filter_type=None,
        path="spectral.fits",
        options={},
    )

    with pytest.raises(ProcessingError, match="needs astrometry on the current stack"):
        runner.SpectroscopyPipelineAdapter().process_input(request)


def test_the_adapter_reads_the_identification_of_the_solutions_stack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one stack that gives the solution gives the identification."""
    from astrometricslib.pipelines.pipeline_base import PipelineRequest
    from astrometricslib.pipelines.shared.target_center_hint import SpectralStackSolution

    solution = SpectralStackSolution(wcs=_wcs(FIELD_CENTER), stack_path="imaging.fits", borrowed=True)
    identification = _identification([])
    read_paths: list[str] = []

    def read(path: str) -> StackIdentification:
        """Note the stack read.

        Returns
        -------
        identification : `StackIdentification`
            The identification of the test.
        """
        read_paths.append(path)
        return identification

    monkeypatch.setattr(runner, "resolve_spectral_stack_solution", lambda _target, _path: solution)
    monkeypatch.setattr(runner, "read_stack_identification", read)
    request = PipelineRequest(
        target=SimpleNamespace(id="Albireo"),
        catalog_access=None,
        frames=None,
        filter_type=None,
        path="spectral.fits",
        options={},
    )

    result = runner.SpectroscopyPipelineAdapter().process_input(request)

    assert read_paths == ["imaging.fits"]
    assert result.payload["identification"] is identification
    assert result.payload["solution"] is solution


def test_a_listed_star_takes_the_catalog_facts_of_its_saved_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The saved record's SIMBAD type and color reach the reference star."""
    saved = _star("Gaia DR3 1", FIELD_CENTER[0], FIELD_CENTER[1] + 0.01, ["Albireo"])
    saved.spectral_type = "K0"
    saved.stellar_spectral_type = "K0"
    saved.b_minus_v = 1.2
    other = _star("HD 2", FIELD_CENTER[0], FIELD_CENTER[1] + 0.02, ["Albireo"])
    other.gaia_dr3_source_id = 2
    other.spectral_type = "A1"
    stars = [
        _detection(1, "matched", FIELD_CENTER[0], FIELD_CENTER[1] + 0.01, 9.0, "Gaia DR3 1", 1),
        _detection(2, "matched", FIELD_CENTER[0], FIELD_CENTER[1] + 0.02, 10.0, "Gaia DR3 2", 2),
        _detection(3, "matched", FIELD_CENTER[0], FIELD_CENTER[1] + 0.03, 11.0, "Gaia DR3 3", 3),
    ]

    references = {star.id: star for star in _references(stars, [saved, other], monkeypatch)}

    assert references["Gaia DR3 1"].spectral_type == "K0"
    assert references["Gaia DR3 1"].b_minus_v == pytest.approx(1.2)
    assert references["Gaia DR3 2"].spectral_type == "A1"
    assert references["Gaia DR3 3"].spectral_type == ""
