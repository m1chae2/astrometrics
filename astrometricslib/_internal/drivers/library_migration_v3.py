"""Moves the library database from storage layout version 2 to version 3.

What changes (issue #239, step 3c):

- ``spectra`` gets one row for each star and stack (``stack_key``,
  ``UNIQUE(star_key, stack_key)``) in place of one row for each star. The
  FITS files of the spectra stay where they are.
- ``photometry_measurements`` gets one row for each star and frame. The old
  light-curve points are dropped; photometry is rerun afterwards and fills
  the new rows.
- ``stack_detections`` is new. A star's pixel position, flux and radius move
  there from the star's record, but only for a star of one target that has
  exactly one stack. The rest are left empty and fill in when astrometry
  runs.
- A star saved as ``<id>::spectroscopy`` (an old copy that held a spectrum) is
  folded into the star ``<id>``, and the copy is deleted.

The move is never made when the library opens. `migrate_library_to_v3` is
called by `astrometricslib/scripts/migrate_library_v3.py`, which only reports
what it would do unless told to apply it.

How an apply is made safe:

1. The database is opened for writing by this program alone: it is switched
   out of write-ahead logging (which SQLite refuses while another program
   has the file open) and a write lock is taken. Readers may still read the
   old file.
2. The database is copied to the local backup folder
   (``~/.cache/astrometrics/backup`` on Linux; never uploaded), together
   with the spectrum files that the move leaves without a row.
3. The version 3 database is built in a new file beside the old one: a safe
   copy of the old file that is changed inside one transaction. Row counts
   are checked, SQLite's own checks are run, and the file is compacted.
4. The new file replaces the old one with one atomic rename. A program that
   still holds the old file open keeps reading the old file; a program that
   opens the library again finds the new file, whose layout version the
   older code refuses (`LibrarySchemaError`).

Any failure before the rename removes the new file and leaves the library as
it was. A database that is not in version 2 is refused, so running the move
twice does nothing the second time.
"""

import json
import logging
import os
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from urllib.parse import quote

from astrometricslib._internal.drivers.library_tables import (
    _SCHEMA_STATEMENTS,
    LIBRARY_SCHEMA_VERSION,
    LibrarySchemaError,
    coerce_float,
    forget_checked_databases,
    library_schema_version,
    split_target_ids,
    table_row_counts,
)
from astrometricslib._internal.drivers.local_database import (
    backup_database_into_folder,
    copy_files_into_backup,
    snapshot_sqlite_database,
)
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage.data_versions import STARS_KIND, TARGETS_KIND, bump_data_version
from astrometricslib.foundation.storage.local_database import safe_json_dumps

__all__ = [
    "MigrationPlan",
    "MigrationReport",
    "migrate_library_to_v3",
    "plan_migration",
]

logger = logging.getLogger(__name__)

SPECTRUM_COPY_SUFFIX = "::spectroscopy"
"""The end of the id of an old copy of a star that held a spectrum."""

SOURCE_LAYOUT_VERSION = 2
"""The only layout version this move accepts."""

_NEW_FILE_SUFFIX = ".v3-new"
"""Added to the database's file name for the new layout's file."""

_DETECTION_KEYS = ("starData", "flux", "radiusPx")
"""The keys of a star's record that leave it. `_detection_values` reads them
first, so the move puts the radius into ``stack_detections.radius_px``; the
new record keeps no copy."""


@dataclass
class MigrationPlan:
    """What the move would do, worked out from the version 2 database.

    Attributes
    ----------
    light_curve_points : `int`
        Light-curve points that are dropped.
    star_count : `int`
        Stars in the library before the move.
    spectrum_rows : `int`
        Spectrum rows before the move.
    kept_spectra : `list` [`tuple` [`int`, `int`, `int`]]
        (old ``spectrum_key``, ``star_key`` of the star that keeps the row,
        ``stack_key`` of the row).
    dropped_spectra : `list` [`tuple` [`str`, `str`]]
        (star id, reason) of each spectrum row that is not kept.
    renamed_stars : `dict` [`int`, `str`]
        Copy stars (``star_key``) that are renamed to the id of the star they
        copy, because that star has no row.
    folded_copies : `list` [`str`]
        Ids of the copy stars that are deleted after their spectra are folded
        into the star they copy.
    merged_target_ids : `dict` [`int`, `str`]
        Stars (``star_key``) that gain target ids from a folded copy, with
        the new comma-joined target ids.
    detections_moved : `int`
        Stars whose pixel position, flux and radius move to
        ``stack_detections``.
    detections_cleared : `int`
        Stars that had such values and are left empty (no single stack).
    orphaned_files : `list` [`str`]
        Spectrum files (relative to the stacks folder) that no row names after
        the move. They are copied to the backup and left in place.
    stars_without_measurements : `int`
        Stars that hold no spectrum and no light curve after the move; the
        photometry rerun gives them a light curve again.
    """

    light_curve_points: int = 0
    star_count: int = 0
    spectrum_rows: int = 0
    kept_spectra: list[tuple[int, int, int]] = field(default_factory=list)
    dropped_spectra: list[tuple[str, str]] = field(default_factory=list)
    renamed_stars: dict[int, str] = field(default_factory=dict)
    folded_copies: list[str] = field(default_factory=list)
    merged_target_ids: dict[int, str] = field(default_factory=dict)
    detections_moved: int = 0
    detections_cleared: int = 0
    orphaned_files: list[str] = field(default_factory=list)
    stars_without_measurements: int = 0


@dataclass
class MigrationReport:
    """The result of `migrate_library_to_v3`.

    Attributes
    ----------
    plan : `MigrationPlan`
        What was (or would be) done.
    applied : `bool`
        `True` when the library was changed; `False` for a dry run.
    backup_folder : `str` or `None`
        The folder that holds the database backup, after an apply.
    copied_files : `list` [`str`]
        Spectrum files copied into the backup, by relative name.
    """

    plan: MigrationPlan
    applied: bool = False
    backup_folder: str | None = None
    copied_files: list[str] = field(default_factory=list)


def _require_version_2(connection: sqlite3.Connection, database_path: str) -> None:
    """Refuse a database that is not in layout version 2.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    database_path : `str`
        The database file, for the message.

    Raises
    ------
    LibrarySchemaError
        If the database is in another layout (version 3 means the move was
        already made).
    """
    version = library_schema_version(connection)
    if version != SOURCE_LAYOUT_VERSION:
        raise LibrarySchemaError(
            f"The library database {database_path} uses storage layout version {version}; the move to "
            f"version {LIBRARY_SCHEMA_VERSION} needs version {SOURCE_LAYOUT_VERSION}.",
            details={"database": database_path, "version": version},
        )


def _stack_tables(connection: sqlite3.Connection) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Group the stacks of each target.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the version 2 database.

    Returns
    -------
    all_stacks : `dict` [`str`, `list` [`int`]]
        The ``stack_key`` of every stack, by target id.
    spectral_stacks : `dict` [`str`, `list` [`int`]]
        The ``stack_key`` of the stacks made from spectroscopy (grating)
        frames, by target id.
    """
    from astrometricslib.utilities.frame_identity import frame_is_spectral

    all_stacks: dict[str, list[int]] = defaultdict(list)
    spectral_stacks: dict[str, list[int]] = defaultdict(list)
    for stack_key, target_id, stack_filter in connection.execute(
        "SELECT s.stack_key, t.id, s.filter FROM stacks s JOIN targets t USING (target_key) "
        "ORDER BY s.stack_key"
    ):
        all_stacks[target_id].append(int(stack_key))
        if frame_is_spectral({"filter": stack_filter}):
            spectral_stacks[target_id].append(int(stack_key))
    return all_stacks, spectral_stacks


def _detection_candidates(
    connection: sqlite3.Connection, *, only_keys: bool = False
) -> Iterator[tuple[int, str, str | None, str]]:
    """Walk the stars whose stored record holds per-image detection values.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the version 2 database.
    only_keys : `bool`, optional
        Give only the row key (the other three values are empty), so a long
        list of stars does not hold every record in memory.

    Yields
    ------
    star_key : `int`
        The star's row key.
    star_id : `str`
        The star's id.
    target_ids : `str` or `None`
        The star's comma-joined target ids.
    data_json : `str`
        The stored record.
    """
    if only_keys:
        for row in connection.execute(
            "SELECT star_key FROM stellar_objects "
            "WHERE data_json LIKE '%\"starData\"%' OR data_json LIKE '%\"radiusPx\"%' "
            "OR data_json LIKE '%\"flux\"%'"
        ):
            yield int(row[0]), "", None, ""
        return
    for row in connection.execute(
        "SELECT star_key, id, target_id, data_json FROM stellar_objects "
        "WHERE data_json LIKE '%\"starData\"%' OR data_json LIKE '%\"radiusPx\"%' "
        "OR data_json LIKE '%\"flux\"%'"
    ):
        yield int(row[0]), str(row[1]), row[2], str(row[3])


def _detection_values(
    record: dict[str, object],
) -> tuple[dict[str, object], float | None, float | None] | None:
    """Pick the detection values out of a star's stored record.

    Parameters
    ----------
    record : `dict`
        The parsed record.

    Returns
    -------
    values : `tuple` or `None`
        (star finder row, flux, radius in pixels), or `None` when the record
        holds none of them.
    """
    star_data = record.get("starData")
    star_data = star_data if isinstance(star_data, dict) else {}
    flux = coerce_float(record.get("flux"))
    radius = coerce_float(record.get("radiusPx"))
    if not star_data and flux is None and radius is None:
        return None
    return star_data, flux, radius


def plan_migration(connection: sqlite3.Connection) -> MigrationPlan:
    """Work out what the move to version 3 would do. Changes nothing.

    How a spectrum row finds its stack: the row's target must have exactly
    one stack made from grating frames; that stack is the row's. A row whose
    target has none, or several, cannot be told apart (the old rows record
    no stack), so it is dropped and listed. When a star and its
    ``::spectroscopy`` copy both have a spectrum for the same stack, the
    newest is kept. A copy with no star of the original id is renamed.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the version 2 database.

    Returns
    -------
    plan : `MigrationPlan`
        The plan. A database that is not in layout version 2 raises a
        `LibrarySchemaError`.
    """
    _require_version_2(connection, "the connection")
    plan = MigrationPlan()
    plan.light_curve_points = int(
        connection.execute("SELECT COUNT(*) FROM photometry_measurements").fetchone()[0]
    )
    star_keys = {
        str(row[0]): int(row[1]) for row in connection.execute("SELECT id, star_key FROM stellar_objects")
    }
    star_targets = {
        int(row[0]): split_target_ids(row[1])
        for row in connection.execute("SELECT star_key, target_id FROM stellar_objects")
    }
    plan.star_count = len(star_keys)
    all_stacks, spectral_stacks = _stack_tables(connection)

    candidates: dict[tuple[str, int], list[tuple[str, bool, int, int, str | None, str]]] = defaultdict(list)
    all_paths: set[str] = set()
    for row in connection.execute(
        "SELECT p.spectrum_key, p.star_key, p.target_id, p.file_path, p.updated_at, s.id "
        "FROM spectra p JOIN stellar_objects s USING (star_key) ORDER BY p.spectrum_key"
    ):
        spectrum_key, star_key, row_target, file_path, updated_at, star_id = row
        plan.spectrum_rows += 1
        if file_path:
            all_paths.add(str(file_path))
        is_copy = str(star_id).endswith(SPECTRUM_COPY_SUFFIX)
        base_id = str(star_id)[: -len(SPECTRUM_COPY_SUFFIX)] if is_copy else str(star_id)
        target_id = row_target or (star_targets.get(int(star_key)) or [None])[0]
        stacks = spectral_stacks.get(target_id, []) if target_id else []
        if len(stacks) != 1:
            reason = (
                f"target {target_id!r} has {len(stacks)} spectral stacks, so the stack of the "
                "spectrum is unknown"
                if target_id
                else "the spectrum names no target"
            )
            plan.dropped_spectra.append((str(star_id), reason))
            continue
        candidates[base_id, stacks[0]].append((
            str(star_id),
            is_copy,
            int(spectrum_key),
            int(star_key),
            file_path,
            str(updated_at),
        ))

    kept_paths: set[str] = set()
    owners_with_rows: set[int] = set()
    for (base_id, stack_key), rows in candidates.items():
        rows.sort(key=lambda item: (item[5], not item[1], item[2]))
        winner = rows[-1]
        for loser in rows[:-1]:
            plan.dropped_spectra.append((
                loser[0],
                f"an older spectrum of {base_id!r} for the same stack ({loser[5]}) is replaced",
            ))
        if base_id in star_keys:
            owner_key = star_keys[base_id]
        else:
            owner_key = winner[3]
            plan.renamed_stars[owner_key] = base_id
        owners_with_rows.add(owner_key)
        plan.kept_spectra.append((winner[2], owner_key, stack_key))
        if winner[4]:
            kept_paths.add(str(winner[4]))

    for star_id, star_key in star_keys.items():
        if not star_id.endswith(SPECTRUM_COPY_SUFFIX) or star_key in plan.renamed_stars:
            continue
        plan.folded_copies.append(star_id)
        base_key = star_keys.get(star_id[: -len(SPECTRUM_COPY_SUFFIX)])
        if base_key is not None:
            merged = list(star_targets.get(base_key, []))
            merged.extend(target for target in star_targets.get(star_key, []) if target not in merged)
            if merged != star_targets.get(base_key, []):
                plan.merged_target_ids[base_key] = ",".join(merged)
    plan.orphaned_files = sorted(all_paths - kept_paths)

    for _, star_id, target_ids, data_json in _detection_candidates(connection):
        values = _detection_values(json.loads(data_json))
        if values is None:
            continue
        targets = split_target_ids(target_ids)
        if (
            not star_id.endswith(SPECTRUM_COPY_SUFFIX)
            and len(targets) == 1
            and len(all_stacks.get(targets[0], [])) == 1
        ):
            plan.detections_moved += 1
        else:
            plan.detections_cleared += 1

    deleted_stars = len(plan.folded_copies)
    plan.stars_without_measurements = plan.star_count - deleted_stars - len(owners_with_rows)
    return plan


def _build_version_3_file(new_path: str, plan: MigrationPlan) -> tuple[int, int]:
    """Change the safe copy of the library into the version 3 layout.

    The whole change is one transaction, so a failure leaves nothing behind.

    Parameters
    ----------
    new_path : `str`
        The copy of the version 2 database to change.
    plan : `MigrationPlan`
        What to do (made from the same data).

    Returns
    -------
    counts : `tuple` [`int`, `int`]
        (stars with detection rows moved, spectrum rows kept) as written.

    Raises
    ------
    StorageError
        If a check after the change fails.
    """
    connection = sqlite3.connect(new_path, timeout=60.0)
    try:
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        all_stacks, _ = _stack_tables(connection)
        for index_name in ("photometry_by_frame", "spectra_target", "spectra_type"):
            connection.execute(f"DROP INDEX IF EXISTS {index_name}")
        connection.execute("DROP TABLE photometry_measurements")
        connection.execute("ALTER TABLE spectra RENAME TO spectra_v2")
        for statement in _SCHEMA_STATEMENTS:
            connection.execute(statement)
        if "light_curve_hash" in {row[1] for row in connection.execute("PRAGMA table_info(stellar_objects)")}:
            connection.execute("ALTER TABLE stellar_objects DROP COLUMN light_curve_hash")

        for spectrum_key, owner_key, stack_key in plan.kept_spectra:
            connection.execute(
                "INSERT INTO spectra (spectrum_key, star_key, stack_key, file_path, file_sha256, "
                "point_count, "
                "wavelength_min_angstrom, wavelength_max_angstrom, self_determined_spectral_type, "
                "self_determined_spectral_type_rms, is_emission_line_source, valid_fraction, "
                "generated_by_job_id, result_json, updated_at) "
                "SELECT spectrum_key, ?, ?, file_path, file_sha256, point_count, wavelength_min_angstrom, "
                "wavelength_max_angstrom, self_determined_spectral_type, self_determined_spectral_type_rms, "
                "is_emission_line_source, valid_fraction, generated_by_job_id, result_json, updated_at "
                "FROM spectra_v2 WHERE spectrum_key = ?",
                (owner_key, stack_key, spectrum_key),
            )
        connection.execute("DROP TABLE spectra_v2")

        for star_key, base_id in plan.renamed_stars.items():
            connection.execute("UPDATE stellar_objects SET id = ? WHERE star_key = ?", (base_id, star_key))
        for star_key, joined_target_ids in plan.merged_target_ids.items():
            connection.execute(
                "UPDATE stellar_objects SET target_id = ? WHERE star_key = ?", (joined_target_ids, star_key)
            )
            _set_target_ids_in_record(connection, star_key, joined_target_ids)
        for star_id in plan.folded_copies:
            connection.execute("DELETE FROM stellar_objects WHERE id = ?", (star_id,))

        connection.execute(
            "UPDATE stellar_objects SET has_photometry = 0, light_curve_points = 0, light_curve_lists = 0"
        )
        connection.execute(
            "UPDATE stellar_objects SET has_spectra = "
            "EXISTS (SELECT 1 FROM spectra WHERE spectra.star_key = stellar_objects.star_key)"
        )
        moved = _move_detections(connection, all_stacks)

        connection.execute("UPDATE library_schema SET version = ?", (LIBRARY_SCHEMA_VERSION,))
        bump_data_version(connection, STARS_KIND)
        bump_data_version(connection, TARGETS_KIND)
        connection.execute("COMMIT")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise StorageError("The new library file has rows that name a missing star, stack or frame.")
        result = connection.execute("PRAGMA integrity_check").fetchall()
        if [row[0] for row in result] != ["ok"]:
            raise StorageError(f"The new library file failed SQLite's integrity check: {result[:3]}")
        kept = int(connection.execute("SELECT COUNT(*) FROM spectra").fetchone()[0])
        connection.execute("VACUUM")
        connection.execute("PRAGMA journal_mode=DELETE")
        return moved, kept
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _set_target_ids_in_record(connection: sqlite3.Connection, star_key: int, joined_target_ids: str) -> None:
    """Update the target ids kept inside a star's record, when it keeps them.

    A record holds ``targetIds`` only when the list differs from the row's
    own column, so the key is changed only when it is there.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the file being built.
    star_key : `int`
        The star's row key.
    joined_target_ids : `str`
        The comma-joined target ids now in the row's column.
    """
    row = connection.execute(
        "SELECT data_json FROM stellar_objects WHERE star_key = ?", (star_key,)
    ).fetchone()
    record = json.loads(row[0])
    if "targetIds" in record:
        record["targetIds"] = split_target_ids(joined_target_ids)
        connection.execute(
            "UPDATE stellar_objects SET data_json = ? WHERE star_key = ?", (safe_json_dumps(record), star_key)
        )


def _move_detections(connection: sqlite3.Connection, all_stacks: dict[str, list[int]]) -> int:
    """Move each star's pixel position, flux and radius to a new table.

    Every star's record loses the three keys. A star of exactly one target
    that has exactly one stack keeps its values as a row of that stack; the
    other stars are left empty.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the file being built, inside its transaction.
    all_stacks : `dict` [`str`, `list` [`int`]]
        The ``stack_key`` of every stack, by target id.

    Returns
    -------
    moved : `int`
        Detection rows written.
    """
    moved = 0
    star_keys = [star_key for star_key, _, _, _ in _detection_candidates(connection, only_keys=True)]
    for star_key in star_keys:
        star_id, target_ids, data_json = connection.execute(
            "SELECT id, target_id, data_json FROM stellar_objects WHERE star_key = ?", (star_key,)
        ).fetchone()
        record = json.loads(data_json)
        values = _detection_values(record)
        for key in _DETECTION_KEYS:
            record.pop(key, None)
        targets = split_target_ids(target_ids)
        if (
            values is not None
            and not star_id.endswith(SPECTRUM_COPY_SUFFIX)
            and len(targets) == 1
            and len(all_stacks.get(targets[0], [])) == 1
        ):
            star_data, flux, radius = values
            connection.execute(
                "INSERT INTO stack_detections "
                "(star_key, stack_key, xcentroid, ycentroid, flux, fwhm, radius_px, star_data_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    star_key,
                    all_stacks[targets[0]][0],
                    coerce_float(star_data.get("xcentroid")),
                    coerce_float(star_data.get("ycentroid")),
                    flux,
                    coerce_float(star_data.get("fwhm")),
                    radius,
                    safe_json_dumps(star_data),
                ),
            )
            moved += 1
        connection.execute(
            "UPDATE stellar_objects SET data_json = ? WHERE star_key = ?", (safe_json_dumps(record), star_key)
        )
    return moved


def _check_counts(
    before: dict[str, int],
    after: dict[str, int],
    plan: MigrationPlan,
    detections_moved: int,
    spectra_kept: int,
) -> None:
    """Check that the new file holds exactly what the plan says.

    Parameters
    ----------
    before : `dict` [`str`, `int`]
        Row counts of the version 2 database.
    after : `dict` [`str`, `int`]
        Row counts of the new file.
    plan : `MigrationPlan`
        The plan the new file was built from.
    detections_moved : `int`
        Detection rows written.
    spectra_kept : `int`
        Spectrum rows in the new file.

    Raises
    ------
    StorageError
        If any count differs from what is expected.
    """
    expected = {name: count for name, count in before.items() if name != "data_versions"}
    expected["photometry_measurements"] = 0
    expected["spectra"] = len(plan.kept_spectra)
    expected["stack_detections"] = plan.detections_moved
    expected["stellar_objects"] = before["stellar_objects"] - len(plan.folded_copies)
    problems = [
        f"{name}: expected {expected[name]}, found {after.get(name)}"
        for name in expected
        if after.get(name) != expected[name]
    ]
    if detections_moved != plan.detections_moved or spectra_kept != len(plan.kept_spectra):
        problems.append("the rows written differ from the plan")
    if problems:
        raise StorageError(
            "The new library file does not hold what the plan says: " + "; ".join(problems),
            details={"problems": problems},
        )


def _open_read_only(database_path: str) -> sqlite3.Connection:
    """Open a database for reading only.

    Parameters
    ----------
    database_path : `str`
        The database file.

    Returns
    -------
    connection : `sqlite3.Connection`
        The connection.
    """
    return sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True, timeout=30.0)


def migrate_library_to_v3(
    database_path: str, stacks_path: str | None, *, apply: bool = False, backup_root: str | None = None
) -> MigrationReport:
    """Report, or make, the move to storage layout version 3.

    Parameters
    ----------
    database_path : `str`
        The library database (``astrometrics.db``).
    stacks_path : `str` or `None`
        The stacks folder that holds the spectrum files. Needed to copy the
        files the move leaves without a row; without it none are copied.
    apply : `bool`, optional
        Make the move. Without it the call only works out the plan.
    backup_root : `str`, optional
        The folder to back up into. The local backup folder when omitted.

    Returns
    -------
    report : `MigrationReport`
        The plan, and after an apply the backup folder and copied files.

    Raises
    ------
    StorageError
        If another program has the library open, the backup or a check
        fails. The library is left as it was. A database that is not in
        layout version 2 (one already moved, for example) raises a
        `LibrarySchemaError`.
    """
    if not os.path.exists(database_path):
        raise StorageError(
            f"There is no library database at {database_path}.", details={"database": database_path}
        )
    if not apply:
        connection = _open_read_only(database_path)
        try:
            _require_version_2(connection, database_path)
            return MigrationReport(plan=plan_migration(connection))
        finally:
            connection.close()

    lock = sqlite3.connect(database_path, timeout=10.0)
    lock.isolation_level = None
    new_path = database_path + _NEW_FILE_SUFFIX
    try:
        try:
            mode = str(lock.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower()
        except sqlite3.OperationalError:
            mode = "locked"
        if mode != "delete":
            raise StorageError(
                f"Another program has the library database {database_path} open. Stop the app and the "
                "scripts that use it, then try again.",
                details={"database": database_path, "journal_mode": mode},
            )
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            raise StorageError(
                f"Another program is writing to the library database {database_path}. Stop it and try again.",
                details={"database": database_path},
            ) from error
        _require_version_2(lock, database_path)
        plan = plan_migration(lock)
        report = MigrationReport(plan=plan, applied=True)
        report.backup_folder = backup_database_into_folder(database_path, backup_root, "library-v3")
        if stacks_path:
            report.copied_files = copy_files_into_backup(
                ((os.path.join(stacks_path, *path.split("/")), path) for path in plan.orphaned_files),
                report.backup_folder,
            )
        for stale in (new_path, new_path + "-wal", new_path + "-shm", new_path + "-journal"):
            if os.path.exists(stale):
                os.remove(stale)
        if not snapshot_sqlite_database(database_path, new_path):
            raise StorageError(f"Could not copy {database_path} to build the new layout in.")
        before = table_row_counts(lock)
        detections_moved, spectra_kept = _build_version_3_file(new_path, plan)
        built = sqlite3.connect(new_path)
        try:
            _check_counts(before, table_row_counts(built), plan, detections_moved, spectra_kept)
        finally:
            built.close()
        os.replace(new_path, database_path)
        _sync_folder(os.path.dirname(database_path))
    except BaseException:
        for leftover in (new_path, new_path + "-wal", new_path + "-shm", new_path + "-journal"):
            if os.path.exists(leftover):
                os.remove(leftover)
        raise
    finally:
        if lock.in_transaction:
            lock.execute("ROLLBACK")
        lock.close()
    forget_checked_databases()
    logger.info(
        "Library %s is now in storage layout version %s: %s spectrum rows kept, %s dropped, "
        "%s light-curve points dropped, %s detection rows moved.",
        database_path,
        LIBRARY_SCHEMA_VERSION,
        len(plan.kept_spectra),
        len(plan.dropped_spectra),
        plan.light_curve_points,
        plan.detections_moved,
    )
    return report


def _sync_folder(folder: str) -> None:
    """Flush a folder's entries to disk, so the rename survives a power loss.

    Parameters
    ----------
    folder : `str`
        The folder.
    """
    try:
        descriptor = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)
