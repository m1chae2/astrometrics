r"""One-time move of the stored plans to observations and night packages.

Until now the library stored a plan for a target (an observation package) and
a plan for a night (an observing session) apart from each other. Now each
planned target is an observation, and a night's package lists its
observations. The move is never made when the app starts. Run this script at a
time you choose, with the app and every other script that uses the library
stopped.

What it does, in order:

1. Counts the stored rows and shows them.
2. Copies ``wayfinding.db`` to the local backup folder
   (``~/.cache/astrometrics/backup``; nothing uploads it).
3. Turns each package of yours into a planned observation with the same
   exposures, dithering, framing and notes. Only then it removes the old
   tables: the packages, the old night plans, the depth goals and the log of
   old suggestions. If it fails in between, nothing is lost and it can run
   again. Suggestions that you never accepted are not kept: the next refresh
   makes them again.
4. Gives every night that a target was photographed an observation, from the
   frames in the library. A planned observation takes the first later night
   whose frames it asked for. This may take a few minutes.

No frame file is touched.

Check first, then apply::

    python -m wayfindinglib.scripts.migrate_plans

    python -m wayfindinglib.scripts.migrate_plans --apply

Running it again changes nothing that is already moved. To go back, use the
older version of the app, keep the app stopped, and copy ``wayfinding.db`` from
the backup folder over the library's. The script prints the folder.
"""

import argparse
import json
import logging
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from astrometricslib import Astrometrics, configure_logging, get_configuration
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.jobs import registered_job
from wayfindinglib.analytics.observation_reading import record_captured_observations
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.stored_plan import StoredObservation

OLD_TABLES = {
    "observation_packages": "packages (one target each)",
    "wayfinding_observation_sessions": "old night plans",
    "target_depth_goals": "depth goals",
    "package_suggestion_events": "lines of the suggestion log",
}
"""The tables that go, and what their rows are."""

SUGGESTION_FIELDS = {
    "sourceKind": "source_kind",
    "ruleName": "rule_name",
    "sourceKey": "source_key",
    "reason": "reason",
    "confidence": "confidence",
    "evidenceFingerprint": "evidence_fingerprint",
    "rankingUse": "ranking_use",
    "observingNightId": "observing_night_id",
    "updatedAt": "updated_at",
}
"""The parts of an old suggestion that are kept, by old and new name."""


def read_old_rows(database: Path) -> dict[str, list[dict[str, Any]]]:
    """Read the rows of the old tables. Nothing is written.

    Parameters
    ----------
    database : `pathlib.Path`
        The database file.

    Returns
    -------
    rows : `dict` [`str`, `list` [`dict`]]
        The rows of each old table that exists, by table name.
    """
    if not database.exists():
        return {}
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        existing = {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        statements = {
            "observation_packages": "SELECT data_json FROM observation_packages",
            "wayfinding_observation_sessions": "SELECT data_json FROM wayfinding_observation_sessions",
            "target_depth_goals": "SELECT data_json FROM target_depth_goals",
            "package_suggestion_events": "SELECT data_json FROM package_suggestion_events",
        }
        return {
            table: [json.loads(text) for (text,) in connection.execute(statement)]
            for table, statement in statements.items()
            if table in existing
        }
    finally:
        connection.close()


def is_own_package(row: dict[str, Any]) -> bool:
    """Say whether a stored package is the user's own.

    Parameters
    ----------
    row : `dict` [`str`, `Any`]
        The stored package.

    Returns
    -------
    is_own : `bool`
        `True` for one made by hand and for a suggestion that was accepted.
    """
    return row.get("status", "PLANNED") != "SUGGESTED"


def convert_package(row: dict[str, Any], now: datetime) -> StoredObservation:
    """Turn a stored package into a planned observation.

    Parameters
    ----------
    row : `dict` [`str`, `Any`]
        The stored package.
    now : `datetime`
        The creation time of an observation whose package was reopened: the
        frames from before that time were counted already.

    Returns
    -------
    observation : `StoredObservation`
        The observation, with the package's id. It has no night yet.
    """
    rows = row.get("exposure_requests") or []
    reopened = any(request.get("baselineCaptured") for request in rows)
    name, notes = row.get("name") or "", row.get("notes") or ""
    if name and name != row["target_id"]:
        notes = f"{name}. {notes}".strip()
    suggestion = row.get("suggestion")
    return StoredObservation.model_validate({
        "id": row["id"],
        "target_id": row["target_id"],
        "plan": {
            "exposures": rows,
            "dither": row.get("dither_config"),
            "minimum_altitude_deg": row.get("minimum_altitude_deg"),
            "framing": row.get("framing"),
        },
        "suggestion": None
        if suggestion is None
        else {new: suggestion[old] for old, new in SUGGESTION_FIELDS.items() if suggestion.get(old) is not None},
        "notes": notes,
        "created_at": now if reopened else row.get("created_at", now),
        "revision": row.get("revision", 0),
    })


def back_up(database: Path, backup_root: Path) -> Path:
    """Copy the database into a new folder and check the copy.

    Parameters
    ----------
    database : `pathlib.Path`
        The database file.
    backup_root : `pathlib.Path`
        Where the folder is made.

    Returns
    -------
    folder : `pathlib.Path`
        The new folder.

    Raises
    ------
    OSError
        If the copy is not a sound database.
    """
    folder = backup_root / f"plans-{datetime.now():%Y%m%d_%H%M%S}"
    folder.mkdir(parents=True)
    source = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    copy = sqlite3.connect(folder / database.name)
    try:
        source.backup(copy)
        (verdict,) = copy.execute("PRAGMA integrity_check").fetchone()
    finally:
        copy.close()
        source.close()
    if verdict != "ok":
        raise OSError(f"The backup in {folder} is damaged: {verdict}")
    return folder


def move_plans(butler: DiskButler, observations: list[StoredObservation]) -> None:
    """Store the converted observations and remove the old tables.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    observations : `list` [`StoredObservation`]
        The converted packages. One that is stored already is kept as it is.
    """

    def add(records: PlanRecords) -> None:
        """Add the observations that are not there yet."""
        for observation in observations:
            records.observations.setdefault(observation.id, observation)

    # The observations are stored before the old rows go, so a failure
    # between the two steps loses nothing and the script can run again.
    butler.change_plan(add)
    connection = sqlite3.connect(butler.library_path / "wayfinding.db", isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        for statement in (
            "DROP TABLE IF EXISTS observation_packages",
            "DROP TABLE IF EXISTS wayfinding_observation_sessions",
            "DROP TABLE IF EXISTS target_depth_goals",
            "DROP TABLE IF EXISTS package_suggestion_events",
        ):
            connection.execute(statement)
        connection.execute("COMMIT")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()


def main(argv: list[str] | None = None) -> int:
    """Report or make the move.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success, ``1`` when the move was refused or failed.
    """
    parser = argparse.ArgumentParser(
        prog="migrate_plans", description="Move the stored plans to observations and night packages."
    )
    parser.add_argument("--apply", action="store_true", help="Make the move. Without this only count.")
    parser.add_argument(
        "--backup-root", type=Path, default=None, help="Where to put the backup (default: the local folder)."
    )
    arguments = parser.parse_args(argv)
    configure_logging("migrate_plans", level=logging.WARNING, log_dir="")

    config = get_configuration()
    butler = DiskButler(app_config=config)
    database = butler.library_path / "wayfinding.db"
    print(f"Database: {database}")
    old = read_old_rows(database)
    for table, meaning in OLD_TABLES.items():
        print(f"  {meaning}: {len(old[table]) if table in old else 'no table'}")
    now = datetime.now(UTC)
    packages = old.get("observation_packages", [])
    observations = [convert_package(row, now) for row in packages if is_own_package(row)]
    print(f"Your packages that become planned observations: {len(observations)}")
    for observation in observations:
        frames = sum(row.count for row in observation.plan.exposures)
        print(f"  {observation.target_id}: {len(observation.plan.exposures)} exposure rows, {frames} frames")
    print(f"Suggestions never accepted, not kept: {len(packages) - len(observations)}")
    if not arguments.apply:
        print("Nothing was changed. Add --apply to make the move.")
        return 0
    try:
        astrometrics = Astrometrics(config)
        # The job claims the library, so this stops here while the app runs.
        with registered_job(job_type="planning", target_id="observations"):
            if database.exists():
                root = arguments.backup_root or Path.home() / ".cache" / "astrometrics" / "backup"
                print(f"Backup: {back_up(database, root)}")
            move_plans(butler, observations)
            target_ids = [target.id for target in astrometrics.targets.query().items]
            recorded = record_captured_observations(butler, astrometrics, target_ids, now)
    except (AstrometricsError, OSError, sqlite3.Error) as error:
        print(f"The move was not finished: {error}", file=sys.stderr)
        return 1
    records = butler.read_plan()
    print(f"Nights filled in from the frames: {len(recorded)}")
    print(f"Observations now: {len(records.observations)}. Packages now: {len(records.packages)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
