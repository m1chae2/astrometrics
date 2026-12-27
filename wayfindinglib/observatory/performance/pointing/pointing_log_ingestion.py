"""Purpose: Event-driven pointing-model ingestion pipeline.

Description: The analyze -> expose chain for plate-solve alignment
attempts, per `Wayfinding_Library_Architecture.md` Section 6.7. Unlike
guiding (`guiding_log_ingestion.py`), this half needs
no remote fetch and no `RemoteTransferDriver` dependency:
`AlignmentService.compute_pointing_model` already reads plate-solve
attempts from the *local* database as they happen -- there is no file
on a remote host to sync, unlike PHD2's guide log.

Deliberately session-scoped, never persisted: `PointingModel`'s
polar-misalignment/index-error terms (`ME`/`MA`/`IH`/`ID`) describe
tonight's specific setup, not the mount itself, and reset every time
polar alignment is redone. Persisting or feeding them forward across
sessions would apply a stale alignment's correction to a setup that no
longer has that error -- unlike `guiding_log_ingestion.py`'s spectrum
analysis, which *is* mount-mechanical and correctly persists cumulatively.

Rewiring `AlignmentService.compute_pointing_model` to call this instead
of importing `fit_pointing_model` directly is a separate backend
cleanup, not part of this module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from wayfindinglib.models.session.telemetry import PointingModel
from wayfindinglib.observatory.performance.pointing.pointing_model import fit_pointing_model

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext


def compute_pointing_model(
    context: ControlContext,
    records: Any,
    session_id: str | None = None,
    limit: int = 5000,
) -> PointingModel:
    """Fit the geometric pointing model from locally recorded plate solves.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the observer latitude and longitude for the fit; with no
        known location the call raises `ConfigurationError`.
    records : `ControlRecordStore`
        Source of recorded alignment attempts.
    session_id : `str` | `None`, optional
        Target session to fit, or `None` to fit all recorded historical
        solves.
    limit : `int`, optional
        Maximum number of historical attempts to read when `session_id`
        is `None`, default 5000.

    Returns
    -------
    model : `PointingModel`
        The freshly-fit model -- not persisted or fed forward across
        sessions (see module docstring).
    """
    if session_id:
        attempts = records.get_session_alignment_attempts(session_id)
    else:
        attempts = records.get_alignment_attempts(limit=limit)

    return fit_pointing_model(
        attempts,
        latitude_deg=context.observer_latitude_deg(),
        longitude_deg=context.observer_longitude_deg(),
    )
