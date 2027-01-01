"""Purpose: Test what the app passes on of PHD2's warnings.

Description: The library gives a code, PHD2's own text and the time of each
warning. The backend words them, leaves out what another alert already says,
and tells nothing while no session runs and PHD2 does not guide.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from backend.services.observatory.guider_alerts import guider_alerts
from backend.tests.test_device_loss_watch import _GuidedNight

_SINCE = 1_800_000_000.0


def _warning(code: str, text: str = "PHD2's own words") -> dict[str, Any]:
    """Make a warning as the live guiding gives it.

    Returns
    -------
    warning : `dict`
        The warning.
    """
    return {"code": code, "text": text, "since": _SINCE}


def _alerts(warnings: list[dict[str, Any]], **facts: Any) -> list[dict[str, str]]:
    """Make the alerts, by default in a running session that guides.

    Returns
    -------
    alerts : `list` of `dict`
        The alerts.
    """
    facts = {"others": [], "phase": "running", "guiding_state": "guiding", **facts}
    return guider_alerts(warnings, **facts)


def test_a_warning_is_told_in_plain_words_under_one_id() -> None:
    """The same id while it lasts, so it is announced once."""
    (alert,) = _alerts([_warning("ra_correction")])

    assert alert["id"] == f"guider_warning:ra_correction:{int(_SINCE)}"
    assert alert["kind"] == "guider_warning"
    assert alert["message"] == "PHD2 cannot correct RA"
    assert alert["since"] == "2027-01-15T08:00:00+00:00"


def test_an_unknown_error_keeps_phd2s_text() -> None:
    """Nothing better can be said about it."""
    (alert,) = _alerts([_warning("error", "Error writing to GC USB ST4")])

    assert alert["message"] == "Error writing to GC USB ST4"


@pytest.mark.parametrize("code", ["camera_lost", "mount_lost"])
@pytest.mark.parametrize("kind", ["guiding_lost", "device_lost"])
def test_what_another_alert_says_is_not_told_again(code: str, kind: str) -> None:
    """The loss is shown once."""
    assert _alerts([_warning(code)], others=[{"kind": kind}]) == []
    assert len(_alerts([_warning(code)], others=[{"kind": "wrong_filter"}])) == 1


def test_a_correction_that_fails_is_told_beside_lost_guiding() -> None:
    """It says why, which the other alert does not."""
    assert len(_alerts([_warning("dec_correction")], others=[{"kind": "guiding_lost"}])) == 1


@pytest.mark.parametrize(
    ("phase", "guiding_state", "count"),
    [
        ("running", None, 1),
        ("paused", None, 1),
        (None, "guiding", 1),
        (None, None, 0),
        ("closing", "guiding", 0),
    ],
)
def test_nothing_is_told_while_nothing_runs(phase: str | None, guiding_state: str | None, count: int) -> None:
    """A calibration tried by hand in PHD2 is seen there."""
    alerts = _alerts([_warning("calibration_failed")], phase=phase, guiding_state=guiding_state)

    assert len(alerts) == count


def test_the_poll_publishes_the_warning_with_the_other_alerts(monkeypatch: pytest.MonkeyPatch) -> None:
    """It reaches the desktop app and the phone through the system state."""
    night = _GuidedNight(monkeypatch)
    night.service._guiding_service = SimpleNamespace(
        get_status=lambda: {
            "history": list(night.history),
            "state": "guiding",
            "warnings": [_warning("ra_correction")],
        }
    )

    raised = night.run(10.0)

    assert [(kind, message) for _id, kind, message in raised] == [
        ("guider_warning", "PHD2 cannot correct RA")
    ]
