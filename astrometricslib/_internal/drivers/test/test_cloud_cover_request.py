"""Purpose: Test what the cloud forecast request sends and how it reads.

Description: No test here uses the network: the URL opener is replaced. The
place used is made up.
"""

import io
import json
import urllib.request
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from astrometricslib._internal.drivers.outside_services import get_cloud_cover, host_state
from astrometricslib.exceptions import ExternalServiceError


@pytest.fixture(autouse=True)
def _online(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """Let the gateway run, with its own state folder and no real opener."""
    monkeypatch.delenv("ASTROMETRICS_OFFLINE", raising=False)
    monkeypatch.setattr(host_state, "pause_remaining", lambda _host: 0.0)
    monkeypatch.setattr(host_state, "reserve_slot", lambda _host, _rate: 0.0)
    monkeypatch.setattr(host_state, "record_success", lambda _host: None)
    monkeypatch.setattr(host_state, "record_failure", lambda _host, **_kwargs: 0.0)


def test_only_the_rounded_latitude_and_longitude_are_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """The request holds the rounded place, fixed settings and nothing else."""
    sent: list[urllib.request.Request] = []

    def open_url(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        """Keep the request and answer with two hours.

        Returns
        -------
        reply : `io.BytesIO`
            The answer.
        """
        sent.append(request)
        answer = {"hourly": {"time": ["2026-01-01T00:00", "2026-01-01T01:00"], "cloud_cover": [20, None]}}
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(urllib.request, "urlopen", open_url)

    hours = get_cloud_cover(40.001234, -104.998765, days=3)

    address = urlsplit(sent[0].full_url)
    assert (address.scheme, address.netloc, address.path) == ("https", "api.open-meteo.com", "/v1/forecast")
    assert parse_qs(address.query) == {
        "latitude": ["40.00"],
        "longitude": ["-105.00"],
        "hourly": ["cloud_cover"],
        "timezone": ["UTC"],
        "past_days": ["1"],
        "forecast_days": ["3"],
    }
    assert sent[0].header_items() == [("User-agent", "forecast-client")]
    assert sent[0].data is None
    assert hours == [
        (datetime(2026, 1, 1, 0, tzinfo=UTC), 20.0),
        (datetime(2026, 1, 1, 1, tzinfo=UTC), None),
    ]


@pytest.mark.parametrize("reply", [OSError("unreachable"), b"not json", b"{}"])
def test_a_failure_is_one_error_that_does_not_name_the_place(
    monkeypatch: pytest.MonkeyPatch, reply: object
) -> None:
    """No answer and a wrong answer raise the same error."""

    def open_url(_request: urllib.request.Request, timeout: float) -> io.BytesIO:
        """Fail, or answer with something that is no forecast.

        Returns
        -------
        reply : `io.BytesIO`
            The answer.
        """
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    monkeypatch.setattr(urllib.request, "urlopen", open_url)

    with pytest.raises(ExternalServiceError) as error:
        get_cloud_cover(40.0, -105.0, days=3)

    assert "40" not in str(error.value)
    assert error.value.__cause__ is None
