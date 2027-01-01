"""Purpose: Tests of the JSON text of the live events.

Description: One value that is not a number must not cost a window the whole
event: the desktop once stood still because of the mount's polar error.
"""

import json
from typing import NoReturn

import pytest

from backend.services.infrastructure.socket_manager import event_text


def _refuse(constant: str) -> NoReturn:
    """Fail as a browser does for a word that is not JSON.

    Raises
    ------
    ValueError
        Always.
    """
    raise ValueError(constant)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_value_that_is_not_a_number_is_sent_as_null(value: float) -> None:
    """The rest of the event arrives unchanged."""
    event = {"action": "system_state_update", "payload": {"polar": {"error": value, "status": "warning"}}}
    read = json.loads(event_text(event), parse_constant=_refuse)
    assert read == {
        "action": "system_state_update",
        "payload": {"polar": {"error": None, "status": "warning"}},
    }


def test_an_event_of_plain_values_is_written_as_it_is() -> None:
    """A normal event is not changed."""
    event = {"action": "log", "payload": {"message": "Ready", "count": 2, "share": 0.5}}
    assert json.loads(event_text(event)) == event
