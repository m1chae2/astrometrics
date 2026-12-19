"""Purpose: Tests for the guard that stops MCP tools deleting real data.

Description: The backend MCP's ``backend_call_rpc`` tool must refuse the
obvious ways to delete catalog records, while ordinary reads and
calculations pass.
"""

import pytest

from backend.services.infrastructure.destructive_guard import destructive_rpc_reason


@pytest.mark.parametrize(
    "method", ["target:delete", "astronomy:delete", "images:delete_images", "x:Remove_all"]
)
def test_delete_style_rpc_methods_are_refused(method: str) -> None:
    """Methods whose action starts with a delete word are refused."""
    assert destructive_rpc_reason(method) is not None


@pytest.mark.parametrize("method", ["target:list", "images:last", "target:get", "astronomy:save"])
def test_ordinary_rpc_methods_are_allowed(method: str) -> None:
    """Reads and saves pass."""
    assert destructive_rpc_reason(method) is None
