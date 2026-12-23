"""Purpose: Tests for the focus drift of one night.

Description: Builds a night whose stars widen as the focuser cools, and checks
that the drift is fitted to its frames and that a night with no focus
measurements says that the drift is not known.
"""

from types import SimpleNamespace
from typing import Any

from wayfindinglib.analytics.result_quality.frame_observations import target_observations
from wayfindinglib.analytics.test.stored_night_helpers import STAR, make_target
from wayfindinglib.models.quality.statements import StatementKind
from wayfindinglib.models.session.ekos_session import EkosAutofocusRun, EkosSessionContext
from wayfindinglib.tasks.control_tasks.focus_drift_task import focus_drift_for_night

SITE = SimpleNamespace(latitude_deg=45.0, longitude_deg=-111.0, elevation_m=1500.0)
"""The observing site, which gives the airmass of each frame."""


def _drift(with_focus_values: bool) -> tuple[Any, list[Any]]:
    """Fit the drift of a night of 40 frames that cools by 0.15 C a frame.

    Parameters
    ----------
    with_focus_values : `bool`
        Whether the frames have a focuser temperature and a star width.

    Returns
    -------
    drift, statements : `tuple`
        What `focus_drift_for_night` gives.
    """
    target = make_target(STAR, 1, frames_per_night=40)
    widths = {}
    for index, frame in enumerate(target.frames if with_focus_values else []):
        drop = 0.15 * index
        frame.capture.focuser_temperature_c = 10.0 - drop
        widths[target._frame_subject_id(frame)] = ((2.5**2 + (0.5 * drop) ** 2) ** 0.5, 1)
    # A few frames measured in the other way do not join the fit.
    for frame_id in list(widths)[:3]:
        widths[frame_id] = (90.0, 2)
    start = target.frames[0].capture.started_at.timestamp() - 600.0
    session = EkosSessionContext(
        id="ctx",
        session_id="2026-09-23",
        started_at=start,
        ended_at=start + 7200.0,
        autofocus_runs=[EkosAutofocusRun(timestamp=start, succeeded=True, filter_name="L")],
    )
    return focus_drift_for_night(target_observations(target, {}), widths, [session], SITE)


def test_the_drift_is_fitted_to_the_frames_of_the_night() -> None:
    """The frames with a width and a temperature are used."""
    drift, _ = _drift(with_focus_values=True)
    assert 10 < drift.frames_used <= 37


def test_a_night_without_focus_measurements_says_so() -> None:
    """With no star width and temperature there is nothing to fit."""
    drift, statements = _drift(with_focus_values=False)
    assert drift.frames_used == 0
    assert [statement.kind for statement in statements] == [StatementKind.INSUFFICIENT_DATA]
