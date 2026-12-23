"""Tests for reading the quality of stored stacks, light curves and spectra.

They check that rows saved before the quality held plain numbers still give
their numbers, that a stack takes only the measurements of the job that made
it, and that a star seen on several nights gets the coverage of all of them.
"""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from astrometricslib._internal.drivers.library_tables import (
    StarStore,
    TargetStore,
    forget_checked_databases,
)
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib._internal.drivers.stored_quality import (
    SPECTRUM_SIGNAL_TO_NOISE_SQL,
    fill_stack_noise,
    plain_spectrum_quality,
    stored_signal_to_noise,
)
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import FrameRecord, Stack, StackNoise, Target
from astrometricslib.pipelines.shared.quality.metric_registry import get_metric_registry
from astrometricslib.pipelines.shared.quality.pipeline_measurements import (
    PipelineRunContext,
    build_measurement,
)

FRAMES = [f"/f/{index}.fits" for index in range(6)]

OLD_ENTRY = {"value_err": None, "unit": "", "status": "measured", "reason": "", "job_id": "job-1"}


@pytest.fixture
def database(tmp_path: Path) -> str:
    """Give a library with target M 27: six frames and one spectral stack.

    Returns
    -------
    path : `str`
        The database file.
    """
    forget_checked_databases()
    path = str(tmp_path / "library" / "astrometrics.db")
    stack = Stack(configuration_id="setup-1", filter="Star Analyzer 200", stacked_image="/s/spec.fits")
    frames = [FrameRecord(path=path) for path in FRAMES]
    TargetStore(path).save([Target(id="M 27", frames=frames, stacks=[stack])])
    return path


def _summary(job_id: str) -> StackQualitySummary:
    """Build the record of a stacking run.

    Parameters
    ----------
    job_id : `str`
        The run's job.

    Returns
    -------
    summary : `StackQualitySummary`
        The record.
    """
    return StackQualitySummary(
        target_id="M 27",
        provenance_activity_id=job_id,
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False, frames_submitted=6, frames_stacked=6
        ),
    )


def _store_noise(database: str, job_id: str, depth: float) -> None:
    """Store the noise measurements of a stacking run.

    Parameters
    ----------
    database : `str`
        The database file.
    job_id : `str`
        The run's job.
    depth : `float`
        The faintest star reached, in magnitudes.
    """
    context = PipelineRunContext(
        "M 27", "stacking", "1.3.0", job_id, job_id, datetime(2026, 12, 1, tzinfo=UTC)
    )
    stack = context.stack_subject("L.fits")
    QualityStore(database).write_measurements([
        build_measurement(
            get_metric_registry().get(f"stacking.{name}"),
            value,
            context,
            stack,
            uncertainty=error,
            reason="x",
        )
        for name, value, error in (
            ("point_source_depth_5sigma_mag", depth, 0.05),
            ("empty_aperture_noise_normalized", 4e-4, 2e-5),
            ("measured_to_predicted_noise_ratio", 1.2, None),
            ("effective_time_s", None, None),
        )
    ])


def test_a_stack_takes_the_noise_of_the_job_that_made_it(database: str) -> None:
    """A later job's numbers may be about an image that was replaced."""
    store = TargetStore(database)
    (target,) = store.load()
    target.stacks[0]._runs.stacking = _summary("job-made")
    store.save([target])
    assert target.stacks[0].quality.limiting_magnitude is None

    _store_noise(database, "job-made", 17.5)
    _store_noise(database, "job-later", 19.9)
    (read,) = store.load()

    quality = read.stacks[0].quality
    assert (quality.limiting_magnitude, quality.limiting_magnitude_err) == (17.5, 0.05)
    assert (quality.noise_fraction, quality.noise_fraction_err) == (4e-4, 2e-5)
    assert quality.noise_over_predicted == pytest.approx(1.2)
    assert quality.effective_exposure_s is None


def test_a_stack_saved_without_the_noise_ratio_reads_it_later(database: str) -> None:
    """Numbers saved before the ratio was kept with them are looked up."""
    (target,) = TargetStore(database).load()
    stack = target.stacks[0]
    stack._runs.stacking = _summary("job-made")
    stack._runs.noise = StackNoise(limiting_magnitude=17.5)
    _store_noise(database, "job-made", 17.5)

    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        fill_stack_noise(connection, target.stacks)

    assert stack.quality.noise_over_predicted == pytest.approx(1.2)


def test_a_saved_stack_keeps_its_noise_with_it(database: str) -> None:
    """The save looks the numbers up, for the stack in memory as well."""
    store = TargetStore(database)
    (target,) = store.load()
    _store_noise(database, "job-made", 17.5)
    target.stacks[0]._runs.stacking = _summary("job-made")

    store.save([target])

    assert target.stacks[0].quality.limiting_magnitude == pytest.approx(17.5)
    with closing(sqlite3.connect(database)) as connection, connection:
        stored = json.loads(connection.execute("SELECT quality_json FROM stacks").fetchone()[0])
        assert stored["noise"]["limiting_magnitude"] == pytest.approx(17.5)
        connection.execute("DELETE FROM quality_measurements")
    (read,) = store.load()
    assert read.stacks[0].quality.noise_fraction == pytest.approx(4e-4)


@pytest.fixture
def two_nights(
    database: str, make_light_curve: Callable[..., Any], make_star: Callable[..., Any]
) -> StarStore:
    """Save a star seen in 4 frames of one night and 1 of 2 of another.

    A second star was measured in the last frame, so both frames of the
    second night hold a point.

    Returns
    -------
    store : `StarStore`
        The star storage.
    """
    curve = make_light_curve(FRAMES[:5])
    curve["session_id"] = ["night-1"] * 4 + ["night-2"]
    curve["saturated"] = [True, False, False, False, False]
    other = make_light_curve([FRAMES[5]])
    other["session_id"] = ["night-2"]
    store = StarStore(database, None)
    stars = []
    for star_id, table in (("A", curve), ("B", other)):
        star = make_star(star_id, target_ids=["M 27"])
        star.light_curve = table
        star.photometry = _photometry()
        stars.append(star)
    store.save(stars)
    return store


def _photometry() -> Any:
    """Build a photometry summary with nothing measured beside the points.

    Returns
    -------
    summary : `PhotometrySummary`
        The summary.
    """
    from astrometricslib.models.light_curve import PhotometrySummary

    return PhotometrySummary(job_id="job-1")


def test_a_star_seen_on_several_nights_gets_the_coverage_of_all_of_them(two_nights: StarStore) -> None:
    """Three usable points of 4 frames and one of 2 frames cover 4 of 6."""
    (star,) = two_nights.get_by_ids(["A"])

    assert star.photometry.quality.frame_coverage_fraction == pytest.approx(4 / 6)
    assert star.photometry.quality.saturated_points_removed == 1


def test_frames_with_no_point_count_when_the_run_recorded_them(two_nights: StarStore) -> None:
    """A night of 8 frames, 4 with a point, counts 8."""
    (star,) = two_nights.get_by_ids(["A"])
    star.photometry._session_frame_counts = {"night-1": 8, "night-2": 1}
    two_nights.save([star])

    (read,) = two_nights.get_by_ids(["A"])

    assert read.photometry._session_frame_counts == {"night-1": 8, "night-2": 2}
    # The second night holds points on 2 frames, so a count of 1 is too low.
    assert read.photometry.quality.frame_coverage_fraction == pytest.approx(4 / 10)


def test_an_old_star_of_one_night_keeps_its_stored_coverage(
    database: str, make_light_curve: Callable[..., Any], make_star: Callable[..., Any]
) -> None:
    """The stored share knows the frames in which no star was measured."""
    star = make_star("A", target_ids=["M 27"])
    star.light_curve = make_light_curve(FRAMES[:3])
    star.photometry = _photometry()
    store = StarStore(database, None)
    store.save([star])

    # Put the record of the older version in place.
    with closing(sqlite3.connect(database)) as connection, connection:
        record = json.loads(connection.execute("SELECT data_json FROM stellar_objects").fetchone()[0])
        record.pop("session_frame_counts")
        record["photometry"]["quality"] = {"frame_coverage_fraction": {"value": 0.25, **OLD_ENTRY}}
        connection.execute("UPDATE stellar_objects SET data_json = ?", (json.dumps(record),))
    (read,) = store.get_by_ids(["A"])

    assert read.photometry.quality.frame_coverage_fraction == pytest.approx(0.25)
    assert read.photometry.quality.saturated_points_removed == 0
    # The count of 12 frames is kept, so a later save does not lose it.
    store.save([read])
    assert store.get_by_ids(["A"])[0].photometry._session_frame_counts == {"night-1": 12}


def test_the_quality_records_of_an_old_spectrum_become_numbers() -> None:
    """Old names, records, removed metrics and the match limit are read."""
    fields, limit = plain_spectrum_quality({
        "sky_contamination_fraction": {"value": 0.1, **OLD_ENTRY},
        "zero_order_saturated_fraction": {"value": 0.0, **OLD_ENTRY},
        "signal_to_noise": {"value": 40.0, **OLD_ENTRY, "status": "assumed", "reason": "gain assumed"},
        "signal_to_noise_post_hoc": {"value": 24.0, **OLD_ENTRY},
        "classification_rms": {"value": 0.07, **OLD_ENTRY, "limit": {"value": 0.12}},
        "valid_sample_fraction": {"value": 0.9, **OLD_ENTRY},
        "gaia_xp_comparison": {"status": "not_checked"},
        "headline": {"value": 40.0, **OLD_ENTRY},
        "catalog_comparison": {"spectralTypeNote": "far"},
    })

    assert fields == {
        "sky_contaminated_fraction": 0.1,
        "saturated_fraction": 0.0,
        "signal_to_noise": 24.0,
        "classification_rms": 0.07,
        "catalog_comparison": {"spectralTypeNote": "far"},
    }
    assert limit == pytest.approx(0.12)


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ({"signal_to_noise": {"value": 40.0}, "signal_to_noise_post_hoc": {"value": 24.0}}, 24.0),
        ({"signal_to_noise": {"value": 40.0}, "signal_to_noise_post_hoc": {"value": None}}, None),
        ({"signal_to_noise": 40.0}, None),
        ({"signal_to_noise": 24.0, "signal_to_noise_source": "scatter"}, 24.0),
        ({}, None),
    ],
)
def test_python_and_sql_read_the_same_signal_to_noise(stored: dict[str, Any], expected: float | None) -> None:
    """A number of the error bars is never given as the kept one."""
    assert stored_signal_to_noise(stored) == expected
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE spectra (signal_to_noise REAL, result_json TEXT)")
        connection.execute(
            "INSERT INTO spectra VALUES (?, ?)",
            (plain_number(stored.get("signal_to_noise")), json.dumps({"quality": stored})),
        )
        query = SPECTRUM_SIGNAL_TO_NOISE_SQL.join(("SELECT ", " FROM spectra"))
        (found,) = connection.execute(query).fetchone()
    assert found == expected


def plain_number(entry: Any) -> float | None:
    """Give the number of a stored entry, a record or a plain one.

    Returns
    -------
    number : `float` or `None`
        The number.
    """
    return entry.get("value") if isinstance(entry, dict) else entry


def test_a_spectrum_saves_plain_numbers_and_reads_them_back(
    database: str, tmp_path: Path, make_spectrum: Callable[..., Any], make_star: Callable[..., Any]
) -> None:
    """The private match limit survives as well."""
    spectrum = make_spectrum(target_id="M 27", configuration_id="setup-1", signal_to_noise=12.0)
    spectrum.quality._classification_rms_limit = 0.12
    store = StarStore(database, str(tmp_path))
    store.save([make_star("A", target_ids=["M 27"], spectra=[spectrum])])

    (read,) = store.get_by_ids(["A"])

    assert read.spectra[0].quality == spectrum.quality
    assert read.spectra[0].quality._classification_rms_limit == pytest.approx(0.12)
    with closing(sqlite3.connect(database)) as connection:
        stored = json.loads(connection.execute("SELECT result_json FROM spectra").fetchone()[0])
    assert stored["quality"]["signal_to_noise"] == pytest.approx(12.0)
