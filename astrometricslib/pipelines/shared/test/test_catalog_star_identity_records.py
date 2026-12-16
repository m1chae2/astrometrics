"""Purpose: Test how duplicate catalog rows of one star merge.

Description: Two saved rows of one star (for example under an HD name and a
Gaia name) are folded into one. These tests check that the light curves join
without a frame twice, that every stack's spectrum is kept, that aliases move
into the catalog values, and that a row with a missing part is gap-filled.
Synthetic stars only.
"""

from collections.abc import Callable
from typing import Any

import pytest

from astrometricslib.pipelines.shared.catalog_star_identity import (
    aliases_of,
    merge_cluster,
    merge_duplicate_into_survivor,
    merge_light_curves,
)

_PATHS = [f"/frames/M 27/light_{index}.fits" for index in range(5)]


def test_light_curves_join_without_a_frame_twice(make_light_curve: Callable[..., Any]) -> None:
    """A shared frame keeps the first curve's row; rows are in time order."""
    first = make_light_curve(_PATHS[:3], base_flux=100.0)
    second = make_light_curve(_PATHS[2:5], base_flux=900.0, first_jd=2460000.5 + 0.02)
    merged = merge_light_curves(first, second)
    assert list(merged["frame_path"]) == _PATHS[:5]
    assert merged["flux"][2].value == pytest.approx(102.0)
    assert merged["flux"][4].value == pytest.approx(902.0)
    assert list(merged.time.jd) == sorted(merged.time.jd)
    assert merged.meta["time_site"] == "test site"


def test_a_light_curve_with_no_rows_is_left_out(make_light_curve: Callable[..., Any]) -> None:
    """None and an empty table give the other curve back."""
    curve = make_light_curve(_PATHS[:2])
    assert merge_light_curves(curve, None) is curve
    assert merge_light_curves(None, curve) is curve
    assert merge_light_curves(None, None) is None
    assert merge_light_curves(curve, curve[:0]) is curve
    assert merge_light_curves(curve, curve) is curve


def test_a_cluster_keeps_every_stack_and_every_frame(
    make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """The survivor gets the other row's frames, spectra and aliases."""
    survivor = make_star("Gaia DR3 1", with_catalog=True, frame_paths=_PATHS[:2], spectra=[make_spectrum()])
    other = make_star(
        "HD 1",
        with_catalog=True,
        frame_paths=_PATHS[1:4],
        spectra=[make_spectrum(filter_name="Star Analyzer 100")],
    )
    other.catalog = other.catalog.model_copy(update={"aliases": ["* bet Cyg"]})

    result = merge_cluster({"Gaia DR3 1": survivor, "HD 1": other}, "Gaia DR3 1")

    merged, removed = result
    assert removed == ["HD 1"]
    assert list(merged.light_curve["frame_path"]) == _PATHS[:4]
    assert {spectrum.filter for spectrum in merged.spectra} == {"Star Analyzer 200", "Star Analyzer 100"}
    assert "* bet Cyg" in [merged.name, *aliases_of(merged)]


def test_a_cluster_keeps_the_longer_spectrum_of_one_stack(
    make_star: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> None:
    """Of two spectra of one stack the longer wins; the survivor wins a tie."""
    short = make_spectrum(spectral_type="K0")
    longer = make_spectrum(spectral_type="G2")
    longer.data = longer.data[:40]
    merged, _ = merge_cluster(
        {"A": make_star("A", spectra=[longer]), "B": make_star("B", spectra=[short])}, "B"
    )
    assert merged.spectra[0].classification.spectral_type == "K0"
    merged, _ = merge_cluster(
        {"A": make_star("A", spectra=[short]), "B": make_star("B", spectra=[longer])}, "B"
    )
    assert merged.spectra[0].classification.spectral_type == "K0"
    merged, _ = merge_cluster(
        {"A": make_star("A", spectra=[short]), "B": make_star("B", spectra=[longer])}, "A"
    )
    assert len(merged.spectra[0].data.flux) == 50


def test_a_gap_is_filled_from_the_duplicate_and_a_value_is_not_overwritten(
    make_star: Callable[..., Any],
) -> None:
    """The survivor keeps what it has and takes what it lacks."""
    survivor = make_star("S", ra_deg=10.0)
    duplicate = make_star("D", ra_deg=20.0, with_catalog=True)
    merge_duplicate_into_survivor(survivor, duplicate)
    assert survivor.sky.ra.deg == pytest.approx(10.0)
    assert survivor.catalog is not None
    assert aliases_of(survivor) == ["D", "D alias"]


def test_two_rows_of_one_catalog_are_left_apart(make_star: Callable[..., Any]) -> None:
    """Two Gaia ids are two stars, however close."""
    result = merge_cluster(
        {"Gaia DR3 1": make_star("Gaia DR3 1"), "Gaia DR3 2": make_star("Gaia DR3 2")}, "Gaia DR3 1"
    )
    assert isinstance(result, str)
