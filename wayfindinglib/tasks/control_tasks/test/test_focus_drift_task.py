"""Purpose: Tests for the focus drift of one night.

Description: Builds a night whose stars widen as the focuser cools, and checks
that the drift is fitted to its frames and that a night with no focus
measurements says that the drift is not known.
"""

from types import SimpleNamespace
from typing import Any

from wayfindinglib.analytics.result_quality.library_inputs import times_and_directions
from wayfindinglib.analytics.test.stored_night_helpers import (
    REVIEWED,
    SETTING,
    STAR,
    make_row,
    make_rows,
    make_target,
)
from wayfindinglib.models.quality.statements import StatementKind
from wayfindinglib.models.session.ekos_session import EkosAutofocusRun, EkosSessionContext
from wayfindinglib.tasks.control_tasks.focus_drift_task import focus_drift_for_night

SITE = SimpleNamespace(latitude_deg=45.0, longitude_deg=-111.0, elevation_m=1500.0)
"""The observing site, which gives the airmass of each frame."""


def _drift(with_focus_rows: bool) -> tuple[Any, list[Any]]:
    """Fit the drift of a night of 40 frames that cools by 0.15 C a frame.

    Parameters
    ----------
    with_focus_rows : `bool`
        Whether the frames have a focuser temperature and a star width in
        pixels.

    Returns
    -------
    drift, statements : `tuple`
        What `focus_drift_for_night` gives.
    """
    target = make_target(STAR, 4, frames_per_night=40)
    frames = [frame for frame in target.frames if frame.capture.started_at.date().isoformat() == REVIEWED]
    rows = [row for row in make_rows(target, REVIEWED) if row.subject.observing_night_id == REVIEWED]
    for index, frame in enumerate(frames if with_focus_rows else []):
        drop = 0.15 * index
        width = (2.5**2 + (0.5 * drop) ** 2) ** 0.5
        rows.append(make_row("frame.focuser_temperature_degc", 1, 10.0 - drop, target, frame))
        rows.append(make_row("frame.star_width_moffat_px", 1, width, target, frame))
    start = frames[0].capture.started_at.timestamp() - 600.0
    session = EkosSessionContext(
        id="ctx",
        session_id=REVIEWED,
        started_at=start,
        ended_at=start + 7200.0,
        autofocus_runs=[EkosAutofocusRun(timestamp=start, succeeded=True, filter_name="L")],
    )
    epochs, directions = times_and_directions([target])
    return focus_drift_for_night(
        rows, {1: SETTING}, epochs, directions, [session], SimpleNamespace(site=SITE)
    )


def test_the_drift_is_fitted_to_the_frames_of_the_night() -> None:
    """The frames with a width and a temperature are used."""
    drift, _ = _drift(with_focus_rows=True)
    assert drift.frames_used > 10


def test_a_night_without_focus_measurements_says_so() -> None:
    """With no star width and temperature there is nothing to fit."""
    drift, statements = _drift(with_focus_rows=False)
    assert drift.frames_used == 0
    assert [statement.kind for statement in statements] == [StatementKind.INSUFFICIENT_DATA]
