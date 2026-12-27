"""Purpose: Test the words of a wait for the first picture."""

from datetime import UTC, datetime
from types import SimpleNamespace

from backend.services.observatory.session_rules import wait_label


def test_a_wait_for_a_time_or_darkness_says_until_when() -> None:
    """Only the observation the telescope is on, and only those two waits."""
    until = datetime(2026, 12, 26, 2, 6, tzinfo=UTC)

    def item(kind: str | None) -> SimpleNamespace:
        """Give an observation of M 42 with that wait.

        Returns
        -------
        observation : `SimpleNamespace`
            What the label reads of one.
        """
        return SimpleNamespace(target_id="M 42", expected=SimpleNamespace(wait_kind=kind, wait_until=until))

    local = until.astimezone()
    words = f"Waiting until {local.hour % 12 or 12}:{local:%M %p}"
    assert wait_label("Waiting", [item("start_time")], "M 42") == words
    assert wait_label("Waiting", [item("darkness")], "M 42") == words
    assert wait_label("Waiting", [item("altitude")], "M 42") == "Waiting"
    assert wait_label("Waiting", [item("start_time")], "M 31") == "Waiting"
