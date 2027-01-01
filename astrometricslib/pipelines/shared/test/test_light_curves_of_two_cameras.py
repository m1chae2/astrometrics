"""Tests that a photometry run replaces only what it measured.

Purpose: one star can be measured with two cameras. Saving a run of one camera
must keep the other camera's points, variability records and sessions. The
tests save stars the way the photometry runner does, on a throwaway catalog
(never the real one).
"""

from datetime import UTC, datetime
from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time
from astropy.timeseries import TimeSeries

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    frame_path,
    seed_measurement_targets,
)
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import StorageError
from astrometricslib.models.light_curve import (
    PhotometrySummary,
    SessionPhotometry,
    Variability,
    build_light_curve,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.photometry.metrics import PHOTOMETRY_CHECKS, PHOTOMETRY_NOTICE_LOGGED_WARNINGS
from astrometricslib.pipelines.shared.catalog_star_identity import merge_duplicate_into_survivor
from astrometricslib.pipelines.shared.quality.notices import notice_measurement
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    PipelineRunContext,
    record_run_measurements,
)
from astrometricslib.pipelines.shared.star_recording import (
    clear_stale_light_curves,
    merge_photometry_stellar_object,
    record_pipeline_stars,
)

_CAMERAS = {
    "A": ("first@400mm", "L", "night-a", range(0, 3), 100.0),
    "B": ("second@200mm", "G", "night-b", range(10, 14), 500.0),
}
"""Each camera's setup, filter, night, frames and first flux."""


@pytest.fixture
def catalog(tmp_path: Path) -> CatalogAccess:
    """Give each test an empty catalog with the frames of one target.

    Returns
    -------
    catalog : `CatalogAccess`
        The catalog.
    """
    library = tmp_path / "library"
    (library / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library)}})
    seed_measurement_targets(str(library / "astrometrics.db"), ["M 13"])
    return CatalogAccess(config)


def _curve(camera: str, job_id: str) -> TimeSeries:
    """Build the points one camera's run measures.

    Returns
    -------
    curve : `astropy.timeseries.TimeSeries`
        The points, on that camera's frames.
    """
    setup, filter_name, night, frames, flux = _CAMERAS[camera]
    count = len(frames)
    columns = {
        "exposure_s": [60.0] * count,
        "nonlinear": [False] * count,
        "frame_path": [frame_path("M 13", index) for index in frames],
        "target_id": ["M 13"] * count,
        "session_id": [night] * count,
        "configuration_id": [setup] * count,
        "filter": [filter_name] * count,
        "channel": [""] * count,
        "job_id": [job_id] * count,
    }
    meta = {"time_basis": "BJD_TDB", "time_site": "test"}
    return build_light_curve(
        Time(2460000.5 + np.array(frames, dtype=float), format="jd", scale="tdb"),
        meta,
        columns,
        flux=flux + np.arange(count, dtype=float),
        flux_err=np.full(count, 3.0),
        normalized_flux=np.ones(count),
        normalized_flux_err=np.full(count, 0.003),
        detrended_flux=np.ones(count),
        detrended_flux_err=np.full(count, 0.003),
        airmass=np.full(count, 1.2),
        saturated=np.zeros(count, dtype=bool),
    )


def _run(
    catalog: CatalogAccess,
    camera: str,
    star_ids: list[str],
    job_id: str,
    *,
    with_variability: bool = True,
    with_curve: bool = False,
) -> None:
    """Save one photometry run of a camera that measured some stars.

    Parameters
    ----------
    catalog : `CatalogAccess`
        The catalog.
    camera : `str`
        ``"A"`` or ``"B"``.
    star_ids : `list` [`str`]
        The stars the run measured.
    job_id : `str`
        The run's job.
    with_variability : `bool`, optional
        Whether the stars carry a variability record.
    with_curve : `bool`, optional
        Whether the stars carry their points into the save. The runner writes
        them after it.
    """
    setup, filter_name, night, frames, flux = _CAMERAS[camera]
    stars = [
        StellarObject(
            id=star_id,
            name=star_id,
            sky=SkyCoord(250.0 * u.deg, (30.0 + int(star_id[-1])) * u.deg),
            target_ids=["M 13"],
            photometry=PhotometrySummary(
                sessions=[SessionPhotometry(session_id=night)], mean_flux=flux * u.adu / u.s, job_id=job_id
            ),
            variability=[Variability(configuration_id=setup, filter=filter_name, point_count=len(frames))]
            if with_variability
            else [],
            light_curve=_curve(camera, job_id) if with_curve else None,
        )
        for star_id in star_ids
    ]
    saved, _ = record_pipeline_stars(
        stars,
        catalog_access=catalog,
        target_id="M 13",
        merge_function=merge_photometry_stellar_object,
        already_dropped=True,
    )
    for star in saved:
        catalog.write_light_curve_rows(star.id, _curve(camera, job_id))
    clear_stale_light_curves(
        catalog, "M 13", {star.id for star in saved}, [frame_path("M 13", index) for index in frames]
    )


def _saved(catalog: CatalogAccess) -> dict[str, dict]:
    """Read what each saved star holds.

    Returns
    -------
    stars : `dict` [`str`, `dict`]
        By star id: the fluxes, and the setups, sessions and mean flux of its
        records.
    """
    return {
        star.id: {
            "flux": sorted(float(value) for value in star.light_curve["flux"].value),
            "setups": sorted(record.configuration_id for record in star.variability),
            "sessions": sorted(entry.session_id for entry in star.photometry.sessions),
            "mean_flux": float(star.photometry.mean_flux.value),
        }
        for star in catalog.get("stellar_catalog", {})
    }


_FLUX_A = [100.0, 101.0, 102.0]
_FLUX_B = [500.0, 501.0, 502.0, 503.0]


def test_two_cameras_one_after_the_other_keep_both(catalog: CatalogAccess) -> None:
    """A run of the second camera keeps the first camera's points."""
    _run(catalog, "A", ["Star 1"], "job-a")
    _run(catalog, "B", ["Star 1"], "job-b")

    assert _saved(catalog)["Star 1"] == {
        "flux": _FLUX_A + _FLUX_B,
        "setups": ["first@400mm", "second@200mm"],
        "sessions": ["night-a", "night-b"],
        "mean_flux": 500.0,
    }


def test_a_rerun_replaces_only_its_own_camera(catalog: CatalogAccess) -> None:
    """Running the first camera again leaves the second camera's points."""
    _run(catalog, "A", ["Star 1"], "job-a")
    _run(catalog, "B", ["Star 1"], "job-b")
    _run(catalog, "A", ["Star 1"], "job-a2")

    assert _saved(catalog)["Star 1"] == {
        "flux": _FLUX_A + _FLUX_B,
        "setups": ["first@400mm", "second@200mm"],
        "sessions": ["night-a", "night-b"],
        "mean_flux": 100.0,
    }
    assert catalog.count_light_curve_stars("M 13", "job-b") == 1
    assert catalog.count_light_curve_stars("M 13", "job-a") == 0
    assert catalog.count_light_curve_stars("M 13", "job-a2") == 1


def test_a_star_only_the_other_camera_saw_survives(catalog: CatalogAccess) -> None:
    """A run that never saw a star leaves it as it was."""
    _run(catalog, "B", ["Star 2"], "job-b")
    before = _saved(catalog)["Star 2"]
    _run(catalog, "A", ["Star 1"], "job-a")

    assert _saved(catalog)["Star 2"] == before


def test_a_star_that_falls_below_the_floor_loses_only_those_points(catalog: CatalogAccess) -> None:
    """A rerun that drops a star removes that camera's points and records."""
    _run(catalog, "A", ["Star 1", "Star 2"], "job-a")
    _run(catalog, "B", ["Star 2"], "job-b")
    _run(catalog, "A", ["Star 1"], "job-a2")

    saved = _saved(catalog)
    assert saved["Star 2"]["flux"] == _FLUX_B
    assert saved["Star 2"]["setups"] == ["second@200mm"]
    assert saved["Star 2"]["sessions"] == ["night-b"]
    assert saved["Star 1"]["flux"] == _FLUX_A


@pytest.mark.parametrize("with_curve", [True, False])
def test_a_star_with_no_variability_record_keeps_both_sessions(
    catalog: CatalogAccess, with_curve: bool
) -> None:
    """The other camera's session entry stays without a variability record."""
    _run(catalog, "A", ["Star 1"], "job-a", with_variability=False, with_curve=with_curve)
    _run(catalog, "B", ["Star 1"], "job-b", with_variability=False, with_curve=with_curve)
    _run(catalog, "A", ["Star 1"], "job-a2", with_variability=False, with_curve=with_curve)

    saved = _saved(catalog)["Star 1"]
    assert saved["flux"] == _FLUX_A + _FLUX_B
    assert saved["sessions"] == ["night-a", "night-b"]


def test_folding_a_position_only_row_keeps_the_other_cameras_points(catalog: CatalogAccess) -> None:
    """A named star with its own row takes the position-only row's points."""
    _run(catalog, "B", ["FIELD_J1"], "job-b")
    _run(catalog, "A", ["Gaia DR3 1"], "job-a")

    saved = _saved(catalog)
    assert set(saved) == {"Gaia DR3 1"}
    assert saved["Gaia DR3 1"] == {
        "flux": _FLUX_A + _FLUX_B,
        "setups": ["first@400mm", "second@200mm"],
        "sessions": ["night-a", "night-b"],
        "mean_flux": 100.0,
    }


def test_folding_keeps_the_named_stars_point_on_a_shared_frame(catalog: CatalogAccess) -> None:
    """On a frame both rows have, the survivor's point wins."""
    survivor = StellarObject(id="Gaia DR3 1", name="Gaia DR3 1", light_curve=_curve("A", "job-a"))
    other = StellarObject(id="FIELD_J1", name="FIELD_J1", light_curve=_curve("A", "job-old"))
    other.light_curve["flux"] = other.light_curve["flux"] * 2

    merge_duplicate_into_survivor(survivor, other)

    assert sorted(float(value) for value in survivor.light_curve["flux"].value) == _FLUX_A


def test_a_star_with_points_of_one_camera_only_is_removed(catalog: CatalogAccess) -> None:
    """With one camera, a star that is not saved again is deleted."""
    _run(catalog, "A", ["Star 1", "Star 2"], "job-a")
    _run(catalog, "A", ["Star 1"], "job-a2")

    assert set(_saved(catalog)) == {"Star 1"}


def test_points_of_an_older_method_are_counted_until_their_frames_are_measured_again(
    catalog: CatalogAccess,
) -> None:
    """A light curve keeps older points while a run has not replaced them."""
    _run(catalog, "A", ["Star 1", "Star 2"], "job-a")
    _run(catalog, "B", ["Star 1"], "job-b")
    context = PipelineRunContext.from_options(
        "M 13", "photometry", "9.0.0", {"job_id": "job-b", "measured_at": datetime.now(UTC)}
    )
    assert context is not None
    spec = next(spec for spec in PHOTOMETRY_CHECKS if spec.name == PHOTOMETRY_NOTICE_LOGGED_WARNINGS)
    record_run_measurements(
        [notice_measurement(spec, 1.0, context, context.run_subject(), "made up")], config=catalog.config
    )

    # Camera A's run has no record of this version, so its two stars count.
    assert catalog.count_light_curve_stars_of_older_runs("M 13", "9.0.0", "job-c") == 2
    # The run's own job is never older.
    assert catalog.count_light_curve_stars_of_older_runs("M 13", "9.0.0", "job-a") == 0


def test_replaced_frames_lose_their_points_even_without_a_new_one(catalog: CatalogAccess) -> None:
    """A measured frame with no new point keeps no older point."""
    _run(catalog, "A", ["Star 1"], "job-a")
    first_frame_only = _curve("A", "job-a2")[:1]

    catalog.write_light_curve_rows(
        "Star 1",
        first_frame_only,
        replaced_frames=[("M 13", frame_path("M 13", index)) for index in _CAMERAS["A"][3]],
    )

    assert _saved(catalog)["Star 1"]["flux"] == _FLUX_A[:1]


def test_a_write_that_fails_keeps_the_points_it_would_have_replaced(catalog: CatalogAccess) -> None:
    """Old points go and new ones come together, or neither."""
    _run(catalog, "A", ["Star 1"], "job-a")
    wrong = _curve("A", "job-a2")
    wrong["frame_path"][0] = "/no/such/frame.fits"

    with pytest.raises(StorageError):
        catalog.write_light_curve_rows(
            "Star 1",
            wrong,
            replaced_frames=[("M 13", frame_path("M 13", index)) for index in _CAMERAS["A"][3]],
        )

    assert _saved(catalog)["Star 1"]["flux"] == _FLUX_A
