"""Unit tests for the MCP HTTP helper.

An unreachable backend raises an error category instead of returning an
error dictionary.
"""

import pytest

from astrometricslib.exceptions import ExternalServiceError
from mcp_servers.backend import mcp_http


@pytest.mark.anyio
async def test_an_unreachable_backend_is_an_external_service_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backend nobody listens on raises ExternalServiceError."""
    monkeypatch.setattr(mcp_http, "API_BASE", "http://127.0.0.1:9")

    with pytest.raises(ExternalServiceError, match="Could not connect"):
        await mcp_http.post_to_backend("/api/rpc", {}, timeout=2.0)
