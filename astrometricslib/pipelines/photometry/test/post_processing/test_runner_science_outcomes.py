"""Test that the photometry run stores the target's catalog amplitude.

The real `validate_output` is run on an empty result.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.models.target import Target
from astrometricslib.pipelines.photometry import runner
from astrometricslib.pipelines.photometry.metrics import PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG
from astrometricslib.pipelines.pipeline_base import PipelineRequest

MEASURED_AT = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)


def _store_and_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[QualityStore, PipelineRequest]:
    """Point the quality store at a temporary library and build a request.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The temporary library folder.
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the library path for the test.

    Returns
    -------
    store, request : `tuple` [`QualityStore`, `PipelineRequest`]
        The store and a request for a target.
    """
    from astrometricslib.foundation.config import get_configuration

    configuration = get_configuration()
    monkeypatch.setattr(configuration, "get_library_path", lambda: tmp_path)
    request = PipelineRequest(
        target=Target(id="M 99"),
        catalog_access=None,
        options={"job_id": "job-11", "measured_at": MEASURED_AT},
    )
    return QualityStore(str(tmp_path / "astrometrics.db")), request


def test_the_run_stores_the_catalog_amplitude_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty result still stores the row, with no value."""
    store, request = _store_and_request(tmp_path, monkeypatch)

    runner.PhotometryPipelineAdapter().validate_output(
        request, runner._empty_photometry_result("no frames for the requested filter")
    )

    rows = {
        row.metric: row for row in store.query(target_id="M 99", latest_only=False) if row.run_id == "job-11"
    }
    assert rows[PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG].value is None
    assert rows[PHOTOMETRY_TARGET_CATALOG_AMPLITUDE_MAG].reason
