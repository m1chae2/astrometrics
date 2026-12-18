"""Purpose: Tests the catalog data of a star at spectroscopy time (#266).

Description: A star the library knows only by position (``FIELD_J...``) must
be named from the local catalogs before the analysis, so its catalog type is
there for the comparison and the catalog curve. The tests also check that the
catalog curve is always a main-sequence reference, and that Gaia's E(B-V)
gives a dereddened best type and a type shift in the reddening record. They use
a throwaway Skiff file and the bundled reference spectra; no network call is
made.
"""

from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord

import astrometricslib.pipelines.spectroscopy.pipeline as pipeline_module
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningEstimate
from astrometricslib._internal.drivers.local_catalogs import skiff_types
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    skiff_line,
    write_skiff,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_recording import name_position_only_stars_locally
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog import (
    classify_with_gaia_reddening_removed,
    record_gaia_reddening,
)
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import build_reference_spectra
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction import redden_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    _get_blurred_templates,
    classify_spectral_type,
    unclassified_result,
)
from astrometricslib.pipelines.spectroscopy.runner import _star_records_of
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig

_POSITION_ID = "FIELD_J250.0000+36.0000"
_RESOLUTION_ANGSTROM = 25.0


class _StubCatalogAccess:
    """Gives back the saved records it was made with, as `get_by_ids` does."""

    def __init__(self, records: list[StellarObject]) -> None:
        """Keep the records.

        Parameters
        ----------
        records : `list` [`StellarObject`]
            The saved records.
        """
        self._records = records

    def get_by_ids(self, dataset_type: str, ids: list[str]) -> list[StellarObject]:
        """Give the saved records whose id is asked for.

        Parameters
        ----------
        dataset_type : `str`
            The kind of data (ignored).
        ids : `list` [`str`]
            The ids asked for.

        Returns
        -------
        records : `list` [`StellarObject`]
            The matching records.
        """
        return [record for record in self._records if record.id in ids]


def _local_folder(tmp_path: Path) -> str:
    """Write a Skiff file that knows gam Cas (HD 5394) and return its folder.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The test's folder.

    Returns
    -------
    folder : `str`
        The catalogs folder.
    """
    skiff_types._loaded.clear()
    folder = tmp_path / "catalogs"
    write_skiff(
        folder,
        [
            skiff_line(
                "1943MKAtl.C......0M", "gam Cas", "16 40 00.00", "+36 00 00.0", "B0.5IVe", standard="+"
            ),
            skiff_line("1977PW&SO...2...71S", "HD 5394", "16 40 00.00", "+36 00 00.0", "B0.5IVe"),
        ],
    )
    return str(folder)


def _position_only_star() -> StellarObject:
    """Build a saved star that has only a position id and no catalog values.

    Returns
    -------
    star : `StellarObject`
        A ``FIELD_J...`` star at the test spot.
    """
    return StellarObject(id=_POSITION_ID, name=_POSITION_ID, sky=SkyCoord(250.0 * u.deg, 36.0 * u.deg))


def test_a_position_only_star_has_its_catalog_type_before_the_analysis(tmp_path: Path) -> None:
    """The run's star records hold the local catalog type and keep their id."""
    placement = SpectralPlacement(star_id=_POSITION_ID, x=10.0, y=10.0, position_source="placed")
    access = _StubCatalogAccess([_position_only_star()])

    records = _star_records_of(
        [placement],
        None,
        access,
        "job",
        local_catalog_folder=_local_folder(tmp_path),  # type: ignore[arg-type]
    )

    star = records[_POSITION_ID]
    assert star.id == _POSITION_ID
    assert star.catalog is not None
    assert star.catalog.spectral_type == "B0.5IVe"
    assert star.name != _POSITION_ID


def test_keeping_ids_names_the_star_and_leaves_its_id(tmp_path: Path) -> None:
    """With `keep_ids` the star takes the catalog values but not the HD id."""
    kept = _position_only_star()
    renamed = _position_only_star()
    folder = _local_folder(tmp_path)

    assert name_position_only_stars_locally([kept], folder=folder, keep_ids=True) == 1
    assert name_position_only_stars_locally([renamed], folder=folder) == 1

    assert kept.id == _POSITION_ID
    assert renamed.id == "HD 5394"
    assert kept.catalog is not None and renamed.catalog is not None
    assert kept.catalog.spectral_type == renamed.catalog.spectral_type == "B0.5IVe"


def _classified_g8_spectrum() -> tuple[np.ndarray, np.ndarray, dict[str, object]]:
    """Make a G8V-like spectrum and classify it.

    Returns
    -------
    wavelength, flux, classification : `tuple`
        The observed grid, the brightness and the classifier's result.
    """
    wavelength, flux = _get_blurred_templates(_RESOLUTION_ANGSTROM)["G8V"]
    usable = (wavelength >= 4200.0) & (wavelength <= 8000.0)
    wavelength, flux = wavelength[usable], 3.0 * flux[usable]
    return (
        wavelength,
        flux,
        classify_spectral_type(wavelength, flux, resolution_element_angstrom=_RESOLUTION_ANGSTROM),
    )


@pytest.mark.parametrize(
    ("catalog_type", "expected"), [("G8III", "G8V"), ("K3II", "K3V"), ("B0.5IVe", "B0V"), ("A2Ia", "A2V")]
)
def test_the_catalog_curve_never_uses_a_giant_reference(catalog_type: str, expected: str) -> None:
    """The catalog curve is the nearest main-sequence reference."""
    wavelength, flux, classification = _classified_g8_spectrum()

    curves = build_reference_spectra(classification, wavelength, flux, _RESOLUTION_ANGSTROM, catalog_type)

    catalog_curve = next(curve for curve in curves if curve.role == "catalog")
    assert catalog_curve.reference_type == expected
    assert catalog_curve.reference_type.endswith("V")


def test_gaia_reddening_gives_a_hotter_dereddened_best_type_and_a_shift() -> None:
    """Dereddening a reddened B star moves its best type hotter."""
    wavelength, flux = _get_blurred_templates(_RESOLUTION_ANGSTROM)["B3V"]
    usable = (wavelength >= 4200.0) & (wavelength <= 8000.0)
    wavelength = wavelength[usable]
    reddened = redden_spectrum(wavelength, 5.0 * flux[usable], 1.0)
    observed = classify_spectral_type(wavelength, reddened, resolution_element_angstrom=_RESOLUTION_ANGSTROM)
    estimate = ReddeningEstimate(ebv=1.0, source="Gaia DR3 GSP-Phot E(BP-RP) / 1.339", gaia_source_id=7)

    dereddened_type = classify_with_gaia_reddening_removed(
        estimate, observed, wavelength, reddened, _RESOLUTION_ANGSTROM
    )
    observed_type = str(observed["ranked_types"][0]["spectral_type"])
    record = record_gaia_reddening(estimate, "K", observed_type, dereddened_type)

    assert dereddened_type == "B3V"
    assert record is not None
    assert record.observed_best_type == observed_type
    assert record.dereddened_best_type == "B3V"
    assert record.type_shift_steps is not None
    assert record.type_shift_steps < 0.0  # hotter than the observed best type
    assert record.ebv == pytest.approx(1.0)


def test_no_gaia_reddening_or_no_dust_leaves_the_dereddened_fields_empty() -> None:
    """Nothing is dereddened without a positive catalog E(B-V)."""
    wavelength, flux, classification = _classified_g8_spectrum()
    none = classify_with_gaia_reddening_removed(None, classification, wavelength, flux, _RESOLUTION_ANGSTROM)
    no_dust = classify_with_gaia_reddening_removed(
        ReddeningEstimate(ebv=0.0, source="Gaia", gaia_source_id=1),
        classification,
        wavelength,
        flux,
        _RESOLUTION_ANGSTROM,
    )
    no_spectrum = classify_with_gaia_reddening_removed(
        ReddeningEstimate(ebv=0.5, source="Gaia", gaia_source_id=1),
        classification,
        wavelength,
        None,
        _RESOLUTION_ANGSTROM,
    )

    unclassified = classify_with_gaia_reddening_removed(
        ReddeningEstimate(ebv=0.5, source="Gaia", gaia_source_id=1),
        unclassified_result("glowing gas"),
        wavelength,
        flux,
        _RESOLUTION_ANGSTROM,
    )

    assert none == no_dust == no_spectrum == unclassified == ""
    record = record_gaia_reddening(
        ReddeningEstimate(ebv=0.5, source="Gaia", gaia_source_id=1), "G", "G8V", ""
    )
    assert record is not None
    assert record.dereddened_best_type == ""
    assert record.type_shift_steps is None


def test_a_dot_no_catalog_names_gets_the_local_catalog_type_before_the_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A strong unnamed dot has its catalog type when its jobs are made."""
    folder = _local_folder(tmp_path)
    real_lookup = name_position_only_stars_locally
    monkeypatch.setattr(
        pipeline_module,
        "name_position_only_stars_locally",
        lambda stars, **options: real_lookup(stars, folder=folder, **options),
    )
    pipeline = SpectroscopyPipeline(
        config=SpectroscopyConfig(
            camera=CameraConfig(
                name="ZWO ASI 533MM Pro",
                pixel_size_um=3.76,
                sensor_width_px=900,
                sensor_height_px=900,
                sensor_min_wavelength=300.0,
                sensor_max_wavelength=1000.0,
            ),
            grating_distance_mm=16.5,
        ),
        drivers=Drivers(),
    )
    pipeline._star_records = {}
    named = SpectralPlacement(
        star_id="Star_7", x=1.0, y=1.0, position_source="placed", right_ascension=250.0, declination=36.0
    )
    elsewhere = SpectralPlacement(
        star_id="Star_8", x=2.0, y=2.0, position_source="placed", right_ascension=10.0, declination=-20.0
    )

    pipeline._name_unidentified_stars_locally([named, elsewhere])

    record = pipeline._star_records["Star_7"]
    assert record.catalog is not None
    assert record.catalog.spectral_type == "B0.5IVe"
    assert record.sky is None
    assert "Star_8" not in pipeline._star_records
