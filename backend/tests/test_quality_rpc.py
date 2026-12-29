"""Purpose: Test the ``quality:query`` RPC method.

Description: Calls the method through the RPC registry with a stand-in for the
library's stored measurements, and checks that the reply holds plain JSON
values.
"""

import asyncio
import json
from datetime import UTC, datetime

import pytest

from astrometricslib import Target
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject
from astrometricslib.arguments import Page
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from backend.container import container
from backend.routers.rpc_router import rpc_registry
from backend.services.rpc_protocol import serialize_rpc_result


def test_query_returns_measurements_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """A measurement comes back with camelCase keys and a text time."""
    stored = QualityMeasurement(
        metric="frame.star_width_moffat_arcsec",
        definition_version=1,
        subject=QualitySubject(level=SubjectLevel.FRAME, subject_id="M31/a.fits", target_id="M31"),
        status=MeasurementStatus.MEASURED,
        value=2.5,
        origin=MeasurementOrigin.MEASURED,
        run_id="run-1",
        measured_at=datetime(2026, 10, 1, 3, 0, tzinfo=UTC),
    )
    asked: dict[str, object] = {}

    def fake_query(**arguments: object) -> Page:
        """Record the arguments and give one measurement.

        Returns
        -------
        answer : `Page`
            The answer holding the one stored measurement.
        """
        asked.update(arguments)
        return Page.of([stored])

    monkeypatch.setattr(container.astrometrics.quality.records, "query", fake_query)
    monkeypatch.setattr(
        container.astrometrics.targets, "get", lambda target_id, *args, **kwargs: Target(id=target_id)
    )

    result = serialize_rpc_result(
        asyncio.run(rpc_registry.execute("quality:query", {"target_id": "M31", "level": "frame"}))
    )

    assert asked["target"].id == "M31"
    assert asked["level"] == "frame"
    assert len(result) == 1
    assert result[0]["value"] == pytest.approx(2.5)
    assert result[0]["measured_at"].startswith("2026-10-01T03:00")
    json.dumps(result)
