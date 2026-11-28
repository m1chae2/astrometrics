r"""Rename the stored background model names to background sky names, once.

The stack's background gradient step used to describe GraXpert's background
model. Since 2026-11-28 it describes the stack's own sky bins, so two names
were wrong. This script renames them, so the code no longer has to read the
old names.

What it changes (the old name, then the new one):

- Quality database, `quality_measurements.metric`:
  `stacking.background_model_level_stack_unit` becomes
  `stacking.background_sky_level_stack_unit`.
- Stored stack summaries, `targets.data_json`: the same metric name and the
  file suffix `_background_model.fits`, if either appears there, become the
  new name and `_background_sky_map.fits`.
- Files, with ``--stacks-folder``: every `*_background_model.fits` map found
  under that folder (and below it) becomes `*_background_sky_map.fits`.
  ``--expected-map-count`` stops the run, before anything is renamed, when
  the number of maps found differs.

Log messages and the `reason` text of old quality rows are history and are
left as they are.

Run it without ``--apply`` first. That counts what would change and writes
nothing. With ``--apply`` it first copies each database (with the SQLite
backup call) into ``--backup-folder`` under a dated name, checks that each
copy opens and has the same row counts, and only then renames. When it is
done it counts what still carries an old name; the count must be zero::

    python migrate_background_sky_names.py \
        --library-folder ~/.local/share/astrometrics \
        --stacks-folder ~/Astrometrics/Library/stacks/lights

    python migrate_background_sky_names.py \
        --library-folder ~/.local/share/astrometrics \
        --stacks-folder ~/Astrometrics/Library/stacks/lights --apply

Stop the app first, so nothing writes to the database while it runs.
"""

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

DATABASE_NAME = "astrometrics.db"

METRIC_RENAMES = {
    "stacking.background_model_level_stack_unit": "stacking.background_sky_level_stack_unit",
}
"""Old metric name to new metric name."""

SUMMARY_RENAMES = {
    **METRIC_RENAMES,
    "_background_model.fits": "_background_sky_map.fits",
}
"""Old text to new text inside a stored stack summary (`targets.data_json`)."""

OLD_MAP_SUFFIX = "_background_model.fits"
NEW_MAP_SUFFIX = "_background_sky_map.fits"


def _count_old_rows(connection: sqlite3.Connection) -> dict[str, int]:
    """Count the stored rows that still carry an old name.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the library database.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        The old name (or text) mapped to the number of rows that hold it.
        Metric names count `quality_measurements` rows; the texts count
        `targets` rows.
    """
    counts: dict[str, int] = {}
    for old in METRIC_RENAMES:
        row = connection.execute(
            "SELECT COUNT(*) FROM quality_measurements WHERE metric = ?", (old,)
        ).fetchone()
        counts[f"metric {old}"] = int(row[0])
    for old in SUMMARY_RENAMES:
        row = connection.execute(
            "SELECT COUNT(*) FROM targets WHERE instr(data_json, ?) > 0", (old,)
        ).fetchone()
        counts[f"summary {old}"] = int(row[0])
    return counts


def _find_maps(stacks_folder: Path | None, suffix: str) -> list[Path]:
    """List the map files that end with a suffix.

    Parameters
    ----------
    stacks_folder : `pathlib.Path` or `None`
        The folder to search, below and including itself.
    suffix : `str`
        The file name ending to look for.

    Returns
    -------
    maps : `list` [`pathlib.Path`]
        The matching files, sorted. Empty when no folder is given.
    """
    if stacks_folder is None:
        return []
    return sorted(path for path in stacks_folder.rglob(f"*{suffix}") if path.is_file())


def _table_counts(path: Path) -> dict[str, int]:
    """Count the rows of every table of a database.

    Parameters
    ----------
    path : `pathlib.Path`
        The database file.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        Table name to row count.
    """
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        # SQLite writes each count statement itself, with the table name quoted
        # (a quote inside a name is doubled). No SQL text is built from a name
        # in Python, and the names come from the database's own table list.
        statements = connection.execute(
            "SELECT name, 'SELECT COUNT(*) FROM \"' || replace(name, '\"', '\"\"') || '\"' "
            "FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        return {name: int(connection.execute(statement).fetchone()[0]) for name, statement in statements}
    finally:
        connection.close()


def _back_up(database: Path, backup_folder: Path) -> Path:
    """Copy the database, then check the copy.

    Parameters
    ----------
    database : `pathlib.Path`
        The library database.
    backup_folder : `pathlib.Path`
        The folder that receives the dated copy.

    Returns
    -------
    copy : `pathlib.Path`
        The copy made.

    Raises
    ------
    RuntimeError
        If the copy does not open, fails its integrity check, or its row
        counts differ from the source.
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_folder.mkdir(parents=True, exist_ok=True)
    target = backup_folder / f"{database.stem}_before_background_sky_rename_{stamp}{database.suffix}"
    source = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
        result = destination.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        destination.close()
        source.close()
    if result != "ok":
        raise RuntimeError(f"the copy {target} fails its integrity check: {result}")
    if _table_counts(target) != _table_counts(database):
        raise RuntimeError(f"the copy {target} has different row counts from {database}")
    return target


def _rename_in_database(database: Path) -> dict[str, int]:
    """Rename the stored names inside the database, in one transaction.

    Parameters
    ----------
    database : `pathlib.Path`
        The library database.

    Returns
    -------
    changed : `dict` [`str`, `int`]
        How many rows changed for each old name. A rewritten stack summary
        that is no longer valid JSON raises an error and rolls the
        transaction back.
    """
    connection = sqlite3.connect(database)
    changed: dict[str, int] = {}
    try:
        connection.execute("BEGIN")
        for old, new in METRIC_RENAMES.items():
            cursor = connection.execute(
                "UPDATE quality_measurements SET metric = ? WHERE metric = ?", (new, old)
            )
            changed[f"metric {old}"] = cursor.rowcount
        for old in SUMMARY_RENAMES:
            changed[f"summary {old}"] = 0
        rows = connection.execute("SELECT id, data_json FROM targets").fetchall()
        for target_id, text in rows:
            if not isinstance(text, str):
                continue
            new_text = text
            for old, new in SUMMARY_RENAMES.items():
                if old in new_text:
                    changed[f"summary {old}"] += 1
                    new_text = new_text.replace(old, new)
            if new_text != text:
                json.loads(new_text)
                connection.execute("UPDATE targets SET data_json = ? WHERE id = ?", (new_text, target_id))
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return changed


def _rename_maps(maps: list[Path]) -> int:
    """Rename the map files to the new suffix.

    Parameters
    ----------
    maps : `list` [`pathlib.Path`]
        The files that end with the old suffix.

    Returns
    -------
    count : `int`
        How many files were renamed.

    Raises
    ------
    FileExistsError
        If a file with the new name already exists. Nothing is overwritten.
    """
    targets = [path.with_name(path.name[: -len(OLD_MAP_SUFFIX)] + NEW_MAP_SUFFIX) for path in maps]
    for target in targets:
        if target.exists():
            raise FileExistsError(f"{target} already exists")
    for path, target in zip(maps, targets, strict=True):
        path.rename(target)
    return len(maps)


def main(arguments: list[str] | None = None) -> int:
    """Count, back up and rename, as the command line asks.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command-line arguments. Default is ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0 when the run finished (and, with ``--apply``, no old name is left),
        1 otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--library-folder", required=True, type=Path, help="The folder that holds astrometrics.db."
    )
    parser.add_argument("--stacks-folder", type=Path, help="The folder to search for the sky map files.")
    parser.add_argument(
        "--expected-map-count",
        type=int,
        help="Stop, with nothing renamed, if the number of old map files differs.",
    )
    parser.add_argument(
        "--backup-folder",
        type=Path,
        default=Path.home() / ".cache" / "astrometrics" / "backup",
        help="Where the dated copy goes (default: ~/.cache/astrometrics/backup).",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Back up, then rename. Without it nothing is written."
    )
    options = parser.parse_args(arguments)

    database = options.library_folder.expanduser() / DATABASE_NAME
    stacks_folder = options.stacks_folder.expanduser() if options.stacks_folder else None
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        before = _count_old_rows(connection)
    finally:
        connection.close()
    maps = _find_maps(stacks_folder, OLD_MAP_SUFFIX)
    print("Rows holding an old name now:")
    for name, count in before.items():
        print(f"  {name}: {count}")
    print(f"  files ending {OLD_MAP_SUFFIX}: {len(maps)}")
    if options.expected_map_count is not None and len(maps) != options.expected_map_count:
        print(f"Stopped: expected {options.expected_map_count} map files, found {len(maps)}.")
        return 1
    if not options.apply:
        print("Dry run: nothing was written. Add --apply to back up and rename.")
        return 0

    copy = _back_up(database, options.backup_folder.expanduser())
    print(f"Backed up and checked: {copy}")
    changed = _rename_in_database(database)
    print("Rows changed:")
    for name, count in changed.items():
        print(f"  {name}: {count}")
    print(f"  files renamed: {_rename_maps(maps)}")

    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        after = _count_old_rows(connection)
    finally:
        connection.close()
    left = sum(after.values()) + len(_find_maps(stacks_folder, OLD_MAP_SUFFIX))
    print(f"Rows and files still holding an old name: {left}")
    return 0 if left == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
