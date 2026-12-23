"""Purpose: Tests for the shared reply budget helper.

Description: Checks that the limit equals the MCP tool registry's, that the
measure of a reply is the registry's own (``model_dump`` with compact
``json.dumps`` and ``default=str``), and that the budget keeps 10 percent
headroom.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from mcp_servers.common.reply_budget import (
    MAXIMUM_REPLY_CHARACTERS,
    reply_budget,
    reply_characters,
)


class _Reply(BaseModel):
    """A small reply with a date and a list."""

    when: datetime
    items: list[str]


def test_the_limit_equals_the_mcp_tool_registry_limit() -> None:
    """The registry's constant is read from its source, not imported."""
    source = Path(__file__).resolve().parents[1] / "tool_registry.py"
    match = re.search(r"^MAXIMUM_REPLY_BYTES = (\d+)", source.read_text(), re.MULTILINE)
    assert match is not None
    assert int(match.group(1)) == MAXIMUM_REPLY_CHARACTERS


def test_the_budget_keeps_headroom() -> None:
    """The budget is the limit less ten percent."""
    assert reply_budget() == 36_000
    assert reply_budget(1000) == 900


def test_a_reply_is_measured_like_the_registry_measures_it() -> None:
    """A date is written with ``str``, as ``default=str`` does."""
    reply = _Reply(when=datetime(2026, 10, 1, tzinfo=UTC), items=["a"])
    expected = len(json.dumps(reply.model_dump(), separators=(",", ":"), default=str))
    assert reply_characters(reply) == expected
