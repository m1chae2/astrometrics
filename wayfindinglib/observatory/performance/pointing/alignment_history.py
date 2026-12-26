"""Purpose: Read stored plate solves as `AlignmentAttempt` records.

Description: Every plate solve that checks the mount's pointing is stored as
an alignment attempt: the centering loop of
``observatory.mount.slew(center=True)``, the syncs another program sends to
the mount, and the solves read back from downloaded frames.
"""

from typing import Any

from wayfindinglib.models.session.telemetry import AlignmentAttempt

__all__ = ["attempt_models"]


def attempt_models(rows: list[dict[str, Any]]) -> list[AlignmentAttempt]:
    """Turn alignment log rows into `AlignmentAttempt` models.

    Parameters
    ----------
    rows : `list` [`dict` [`str`, `Any`]]
        Alignment log rows, oldest first.

    Returns
    -------
    attempts : `list` [`AlignmentAttempt`]
        One per row.
    """
    return [
        AlignmentAttempt(
            status=row.get("status"),
            delta_ra_arcsec=row.get("delta_ra_arcsec"),
            delta_dec_arcsec=row.get("delta_dec_arcsec"),
            ra=row.get("mount_ra"),
            dec=row.get("mount_dec"),
            pointing_error_arcsec=row.get("pointing_error_arcsec"),
            timestamp=row.get("timestamp"),
            target_name=row.get("target_name"),
            session_id=row.get("session_id"),
        )
        for row in rows
    ]
