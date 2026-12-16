"""Purpose: Build throwaway libraries and stars for the star catalog tests.

Description: A star's light curve names frames of the library and its
spectrum names a stack, so a test library needs targets with frames and
stacks first. `make_catalog` builds an empty library on disk and
`save_stars` saves stars built from the new records (their position, catalog
values, light curve and spectra) into it. `catalog_values` builds the
catalog record of a star with the few values the tests care about.
"""

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import astropy.units as u
import numpy as np
from astropy.coordinates import Angle, SkyCoord
from astropy.table import QTable

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.library_tables import StackReference, TargetStore
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.catalog_values import (
    _SIMBAD_EPOCH,
    CatalogValues,
    CatalogVariability,
    _catalog_sky,
)
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import StellarSpectrum
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

FRAMES_PER_TARGET = 40
"""Frames of each seeded target: as many as the longest test light curve has
points."""

SETUP_ID = "setup-1"
"""The equipment setup of the seeded frames and stacks."""

IMAGING_FILTER = "L"
"""The filter of the seeded imaging stack."""

GRATING_FILTER = "Star Analyzer 200"
"""The filter of the seeded spectral stack."""


def frame_paths(target_id: str, count: int) -> list[str]:
    """Give the paths of the first seeded frames of a target.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    count : `int`
        How many frames.

    Returns
    -------
    paths : `list` [`str`]
        The frame paths.
    """
    return [f"/frames/{target_id}/light_{index}.fits" for index in range(count)]


def seed_targets(
    database_path: str, target_ids: Sequence[str], stack_paths: Mapping[str, str] | None = None
) -> None:
    """Save targets with frames, an imaging stack and a spectral stack.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    target_ids : `~collections.abc.Sequence` [`str`]
        The targets to save.
    stack_paths : `~collections.abc.Mapping` [`str`, `str`], optional
        The stacked image file of a stack, by its filter name. A stack not
        named has a made-up path.
    """
    paths = dict(stack_paths or {})
    targets = [
        Target(
            id=target_id,
            common_name=target_id,
            ra="16h 41m 41s",
            dec="+36d 27m 36s",
            major_axis_arcmin=1.0,
            frames=[
                FrameRecord(
                    path=path,
                    exposure_s=60.0,
                    timestamp=1_700_000_000.0 + index,
                    camera="cam",
                    configurationId=SETUP_ID,
                    filter="Luminance",
                )
                for index, path in enumerate(frame_paths(target_id, FRAMES_PER_TARGET))
            ],
            stacks=[
                StackConfigurationResult(
                    configuration_key="cam@405mm",
                    configuration_id=SETUP_ID,
                    camera="cam",
                    filter=filter_name,
                    stacked_image=paths.get(filter_name, f"/s/{filter_name.replace(' ', '_')}.fits"),
                )
                for filter_name in (IMAGING_FILTER, GRATING_FILTER)
            ],
        )
        for target_id in target_ids
    ]
    TargetStore(database_path).save(targets)


def make_catalog(
    tmp_path: Path,
    target_ids: Sequence[str] = ("M 13",),
    stack_paths: Mapping[str, str] | None = None,
) -> StellarCatalog:
    """Build a star catalog over a fresh library that holds some targets.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        A folder for the library.
    target_ids : `~collections.abc.Sequence` [`str`], optional
        The targets the library holds, with frames and stacks.
    stack_paths : `~collections.abc.Mapping` [`str`, `str`], optional
        The stacked image file of each target's stacks, by filter name.

    Returns
    -------
    catalog : `StellarCatalog`
        A catalog whose storage is a real `CatalogAccess`.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    access = CatalogAccess(config=config)
    seed_targets(access._database_path(), target_ids, stack_paths)
    return StellarCatalog(config, access)


def catalog_values(
    ra_deg: float,
    dec_deg: float,
    *,
    magnitude: float | None = None,
    spectral_type: str | None = None,
    object_types: Sequence[str] = ("*",),
    verdict: KnownVariability | None = None,
) -> CatalogValues:
    """Build the catalog values of a star.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The catalog position, in degrees.
    magnitude : `float`, optional
        The catalog (V) magnitude.
    spectral_type : `str`, optional
        The catalog spectral type.
    object_types : `~collections.abc.Sequence` [`str`], optional
        The SIMBAD object types.
    verdict : `KnownVariability`, optional
        What the catalogs say about variability. Left out, no catalog was
        asked.

    Returns
    -------
    values : `CatalogValues`
        The record.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="job-astrometry",
        sky=_catalog_sky(ra_deg, dec_deg, _SIMBAD_EPOCH),
        spectral_type=spectral_type,
        object_types=list(object_types),
        mag=magnitude,
        band=None if magnitude is None else "V",
        variability=None if verdict is None else CatalogVariability(verdict=verdict, catalogs=["SIMBAD"]),
    )


def measured_star(
    make_light_curve: Callable[..., Any],
    star_id: str,
    ra_deg: float,
    dec_deg: float,
    *,
    target_ids: Sequence[str] = ("M 13",),
    name: str | None = None,
    points: int = 1,
    spectra: list[Any] | None = None,
    catalog: CatalogValues | None = None,
) -> StellarObject:
    """Build a star we measured.

    The star has our position, a light curve of ``points`` frames of its
    first target, and what else is given. The library keeps only stars with
    a measurement, so a star with ``points=0`` needs a spectrum.

    Parameters
    ----------
    make_light_curve : `~collections.abc.Callable`
        The conftest fixture that builds a light curve.
    star_id : `str`
        The star's id.
    ra_deg, dec_deg : `float`
        The position we measured, in degrees.
    target_ids : `~collections.abc.Sequence` [`str`], optional
        The star's targets.
    name : `str`, optional
        The star's name; its id when left out.
    points : `int`, optional
        How many frames the light curve has; 0 gives the star none.
    spectra : `list`, optional
        The star's spectra.
    catalog : `CatalogValues`, optional
        What the catalog says.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    fields: dict[str, Any] = {
        "id": star_id,
        "name": name or star_id,
        "target_ids": list(target_ids),
        "sky": SkyCoord(ra_deg * u.deg, dec_deg * u.deg),
        "sky_err": Angle(0.3, u.arcsec),
        "sky_job_id": "job-astrometry",
    }
    if points:
        fields["light_curve"] = make_light_curve(
            frame_paths(target_ids[0], points),
            target_id=target_ids[0],
            configuration_id=SETUP_ID,
            filter_name=IMAGING_FILTER,
        )
    if spectra is not None:
        fields["spectra"] = spectra
    if catalog is not None:
        fields["catalog"] = catalog
    return StellarObject(**fields)


def save_stars(catalog: StellarCatalog, stars: Sequence[StellarObject]) -> None:
    """Save stars into the library the catalog reads.

    Parameters
    ----------
    catalog : `StellarCatalog`
        The catalog.
    stars : `~collections.abc.Sequence` [`StellarObject`]
        The stars.
    """
    catalog._catalog_access.put(list(stars), "stellar_catalog", {})


def with_classification_rms(spectrum: StellarSpectrum, rms: float) -> StellarSpectrum:
    """Give a spectrum the RMS of its spectral type match.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The spectrum.
    rms : `float`
        The classification RMS (lower is a better match).

    Returns
    -------
    spectrum : `StellarSpectrum`
        A copy with ``quality.classification_rms`` set.
    """
    entry = QualityEntry(value=rms, status=MeasurementStatus.MEASURED, reason="", job_id="job-1")
    quality = spectrum.quality.model_copy(update={"classification_rms": entry})
    return spectrum.model_copy(update={"quality": quality})


def write_detections(
    catalog: StellarCatalog,
    target_id: str,
    filter_name: str,
    centers: Mapping[str, tuple[float, float]],
    radius_px: float | None = None,
) -> None:
    """Write the stars the star finder found on one imaging stack.

    The stars must be saved first.

    Parameters
    ----------
    catalog : `StellarCatalog`
        The catalog.
    target_id : `str`
        The target.
    filter_name : `str`
        The filter of the stack.
    centers : `~collections.abc.Mapping` [`str`, `tuple` [`float`, `float`]]
        The pixel center (column, row, counted from 0) of each star, by id.
    radius_px : `float`, optional
        The radius of the circle drawn around each star.
    """
    ids = list(centers)
    columns: dict[str, Any] = {
        "star_id": ids,
        "xcentroid": np.array([centers[star_id][0] for star_id in ids]) * u.pix,
        "ycentroid": np.array([centers[star_id][1] for star_id in ids]) * u.pix,
        "flux": np.full(len(ids), 900.0) * u.adu,
        "fwhm": np.full(len(ids), 3.0) * u.pix,
    }
    if radius_px is not None:
        columns["radius_px"] = np.full(len(ids), radius_px) * u.pix
    stack = StackReference(target_id, "cam@405mm", filter_name)
    catalog._catalog_access._stars().write_stack_detections(stack, QTable(columns))
