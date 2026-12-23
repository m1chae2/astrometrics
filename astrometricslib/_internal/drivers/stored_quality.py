"""Purpose: Read the ``quality`` of stored stacks, light curves and spectra.

Description: Some of the numbers in a product's ``quality`` are not stored
with it as they are shown:

- The depth, the noise and the effective exposure of a stack are measurements
  of the job that made it. They are looked up when the stack is saved, and
  when a stack saved before they were kept with it is read.
- The quality of a light curve describes all of its points, whichever runs
  measured them, so it is worked out from the points each time.
- A spectrum saved before its quality held plain numbers has a small record
  for each number. The number is taken out of it. Its signal-to-noise was then
  the one of the error bars, with the one of the spectrum's own scatter beside
  it. Only the second is a spectrum's signal-to-noise now, so that one is read.

Nothing here changes a stored row.
"""

import sqlite3
from collections.abc import Collection, Iterable, Mapping
from typing import Any

import numpy as np

from astrometricslib.models.quality.product_quality import LightCurveQuality, finite_or_none
from astrometricslib.models.target import Stack, StackNoise
from astrometricslib.utilities.light_curve_quality import light_curve_quality

__all__ = [
    "SIGNAL_TO_NOISE_SOURCE",
    "SIGNAL_TO_NOISE_SOURCE_KEY",
    "SPECTRUM_SIGNAL_TO_NOISE_SQL",
    "fill_stack_noise",
    "plain_spectrum_quality",
    "read_light_curve_quality",
    "stored_signal_to_noise",
]

SIGNAL_TO_NOISE_SOURCE_KEY = "signal_to_noise_source"
"""The key of a stored spectrum's ``quality`` that says where its
``signal_to_noise`` comes from."""

SIGNAL_TO_NOISE_SOURCE = "scatter"
"""The value of that key: the spectrum's own scatter. A record without the key
holds the signal-to-noise of the error bars, which is on another scale."""

_EARLIER_SIGNAL_TO_NOISE_KEY = "signal_to_noise_post_hoc"

SPECTRUM_SIGNAL_TO_NOISE_SQL = (
    f"(CASE WHEN json_type(result_json, '$.quality.{_EARLIER_SIGNAL_TO_NOISE_KEY}') IS NOT NULL "
    f"THEN json_extract(result_json, '$.quality.{_EARLIER_SIGNAL_TO_NOISE_KEY}.value') "
    f"WHEN json_extract(result_json, '$.quality.{SIGNAL_TO_NOISE_SOURCE_KEY}') = '{SIGNAL_TO_NOISE_SOURCE}' "
    "THEN signal_to_noise END)"
)
"""The SQL that reads the signal-to-noise of a ``spectra`` row, saved before or
after there was only one. The plain column is right only for the newer rows."""

_NOISE_METRICS = {
    "stacking.point_source_depth_5sigma_mag": ("limiting_magnitude", "limiting_magnitude_err"),
    "stacking.empty_aperture_noise_normalized": ("noise_fraction", "noise_fraction_err"),
    "stacking.measured_to_predicted_noise_ratio": ("noise_over_predicted", None),
    "stacking.effective_time_s": ("effective_exposure_s", None),
}
"""The measurements that `StackNoise` holds, with the fields of the value and
of its error bar."""


def fill_stack_noise(connection: sqlite3.Connection, stacks: Iterable[Stack]) -> None:
    """Look up the noise numbers of the stacks that do not hold them yet.

    Only the measurements of the job that made the stacked image count, since
    the newest ones may be about an image that was replaced. A stack whose job
    stored none is left as it is. A stack saved before ``noise_over_predicted``
    was kept with it is looked up again.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the library database.
    stacks : `~collections.abc.Iterable` [`Stack`]
        The stacks. Their private record of runs is filled in.
    """
    waiting = [
        (stack, stack._runs.stacking.provenance_activity_id)
        for stack in stacks
        if (stack._runs.noise is None or "noise_over_predicted" not in stack._runs.noise.model_fields_set)
        and stack._runs.stacking is not None
        and stack._runs.stacking.provenance_activity_id
    ]
    if not waiting or not _table_exists(connection, "quality_measurements"):
        return
    marks = ",".join("?" * len(_NOISE_METRICS))
    for stack, job_id in waiting:
        rows = connection.execute(
            "SELECT metric, value, uncertainty FROM quality_measurements "
            f"WHERE run_id = ? AND metric IN ({marks}) AND subject_level = 'stack'",
            (job_id, *_NOISE_METRICS),
        ).fetchall()
        if not rows:
            continue
        values: dict[str, float | None] = {}
        for row in rows:
            value_field, error_field = _NOISE_METRICS[row["metric"]]
            values[value_field] = finite_or_none(row["value"])
            if error_field is not None:
                values[error_field] = finite_or_none(row["uncertainty"])
        stack._runs.noise = StackNoise(**values)


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    """Tell whether the database has a table.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    name : `str`
        The table's name.

    Returns
    -------
    exists : `bool`
        `True` when it is there.
    """
    found = connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,))
    return found.fetchone() is not None


def _entry_value(entry: Any) -> float | None:
    """Take the number out of a stored quality value.

    Parameters
    ----------
    entry : `Any`
        The stored value: a number, `None`, or the record of an older row
        (``{"value": ..., "status": ...}``).

    Returns
    -------
    value : `float` or `None`
        The number.
    """
    return finite_or_none(entry.get("value") if isinstance(entry, dict) else entry)


def stored_signal_to_noise(stored: Mapping[str, Any]) -> float | None:
    """Find the signal-to-noise of a stored spectrum (see the SQL above).

    Parameters
    ----------
    stored : `~collections.abc.Mapping`
        The ``quality`` part of the spectrum's stored record.

    Returns
    -------
    signal_to_noise : `float` or `None`
        The number. `None` when the record holds none, or only the one of the
        error bars.
    """
    if _EARLIER_SIGNAL_TO_NOISE_KEY in stored:
        return _entry_value(stored[_EARLIER_SIGNAL_TO_NOISE_KEY])
    if stored.get(SIGNAL_TO_NOISE_SOURCE_KEY) == SIGNAL_TO_NOISE_SOURCE:
        return _entry_value(stored.get("signal_to_noise"))
    return None


def plain_spectrum_quality(stored: Mapping[str, Any] | None) -> tuple[dict[str, Any], float | None]:
    """Give the ``quality`` fields of a stored spectrum as plain numbers.

    Parameters
    ----------
    stored : `~collections.abc.Mapping` or `None`
        The ``quality`` part of the spectrum's stored record, old or new.

    Returns
    -------
    fields, match_limit : `tuple` [`dict`, `float` or `None`]
        The fields of `SpectrumQuality`, and the largest
        ``classification_rms`` that counts as a good match when the stored
        record holds one.
    """
    stored = stored or {}
    match = stored.get("classification_rms")
    limit = (match.get("limit") or {}).get("value") if isinstance(match, dict) else None
    fields = {
        "saturated_fraction": stored.get("saturated_fraction", stored.get("zero_order_saturated_fraction")),
        "sky_contaminated_fraction": stored.get(
            "sky_contaminated_fraction", stored.get("sky_contamination_fraction")
        ),
        "signal_to_noise": stored_signal_to_noise(stored),
        "classification_rms": match,
    }
    return (
        {
            **{name: _entry_value(value) for name, value in fields.items()},
            "catalog_comparison": stored.get("catalog_comparison"),
        },
        finite_or_none(stored.get("classification_rms_limit", limit)),
    )


def read_light_curve_quality(
    connection: sqlite3.Connection,
    star_keys: Collection[int],
    session_frame_counts: Mapping[int, Mapping[str, int]],
    stored_coverage: Mapping[int, float],
) -> dict[int, tuple[LightCurveQuality, dict[str, int]]]:
    """Work out the quality of stored light curves from their points.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the library database.
    star_keys : `~collections.abc.Collection` [`int`]
        The keys of the stars.
    session_frame_counts : `~collections.abc.Mapping`
        For each star, how many frames each session measured, as the runs
        recorded it. The frames of a session that hold a point of any star
        count too, so a session that was only partly measured again is not
        counted short.
    stored_coverage : `~collections.abc.Mapping` [`int`, `float`]
        For a star saved before those counts were kept, the coverage that was
        stored. It is about one session, so it gives the count of a star with
        one session only.

    Returns
    -------
    found : `dict` [`int`, `tuple`]
        For each star that has a point, its quality and the number of frames
        of each of its sessions.
    """
    points: dict[int, list[Any]] = {}
    marks = ",".join("?" * len(star_keys))
    for row in connection.execute(
        "SELECT m.star_key, m.session_id, m.configuration_id, m.filter, m.is_saturated, m.flux_normalized, "
        "m.flux_normalized_error, m.flux_detrended, m.flux_detrended_error, f.target_key "
        "FROM photometry_measurements m JOIN frames f USING (frame_key) "
        f"WHERE m.star_key IN ({marks}) ORDER BY m.star_key, m.time_bjd_tdb, m.frame_key",
        tuple(star_keys),
    ):
        points.setdefault(row["star_key"], []).append(row)
    target_keys = {row["target_key"] for rows in points.values() for row in rows}
    frames_with_a_point = _frames_by_session(connection, target_keys)
    found = {}
    for star_key, rows in points.items():
        usable_points = dict.fromkeys((row["session_id"] or "" for row in rows), 0)
        setups: dict[tuple[str, str], list[Any]] = {}
        for row in rows:
            if not row["is_saturated"]:
                usable_points[row["session_id"] or ""] += 1
                setups.setdefault((row["configuration_id"] or "", row["filter"] or ""), []).append(row)
        recorded = session_frame_counts.get(star_key, {})
        frame_counts = {
            session: max(recorded.get(session, 0), frames_with_a_point.get(session, 0))
            for session in usable_points
        }
        coverage = stored_coverage.get(star_key)
        if coverage and len(usable_points) == 1:
            frame_counts = {session: round(count / coverage) for session, count in usable_points.items()}
        quality = light_curve_quality(
            usable_points,
            len(rows) - sum(usable_points.values()),
            frame_counts,
            ((setup, *_series(setup_rows)) for setup, setup_rows in setups.items()),
        )
        found[star_key] = (quality, frame_counts)
    return found


def _frames_by_session(connection: sqlite3.Connection, target_keys: Collection[int]) -> dict[str, int]:
    """Count the frames of each session that hold a point of any star.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    target_keys : `~collections.abc.Collection` [`int`]
        The targets whose frames to count.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        The number of frames, by session id.
    """
    counts: dict[str, int] = {}
    marks = ",".join("?" * len(target_keys))
    for row in connection.execute(
        "SELECT (SELECT m.session_id FROM photometry_measurements m WHERE m.frame_key = f.frame_key LIMIT 1) "
        f"AS session_id FROM frames f WHERE f.target_key IN ({marks})",
        tuple(target_keys),
    ):
        if row["session_id"] is not None:
            counts[row["session_id"]] = counts.get(row["session_id"], 0) + 1
    return counts


def _series(rows: list[Any]) -> tuple[np.ndarray, np.ndarray]:
    """Give the brightness that the tests read, with its error bars.

    Parameters
    ----------
    rows : `list` [`sqlite3.Row`]
        The usable points of one setup and filter.

    Returns
    -------
    values, errors : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
        The detrended brightness when any point has one, otherwise the
        normalized brightness. An unknown value is NaN.
    """
    detrended = np.array([row["flux_detrended"] for row in rows], dtype=float)
    if np.isfinite(detrended).any():
        return detrended, np.array([row["flux_detrended_error"] for row in rows], dtype=float)
    return (
        np.array([row["flux_normalized"] for row in rows], dtype=float),
        np.array([row["flux_normalized_error"] for row in rows], dtype=float),
    )
