"""Build a throwaway library for running the tutorial notebooks.

`build/linux/execute_notebooks.sh` calls this before it runs any notebook, so
the notebooks never read or write the user's real library, database or
settings file. It deletes ``library/notebook_run/`` and the sample data's
working copy ``library/sample_data_working/`` (both git-ignored; the notebooks
copy the bundled sample data there again), then makes the run folder again
with:

- a copy of the user's settings file whose library paths (``path``,
  ``frames_path``, ``stacks_path`` and the wayfinding library ``path``) point
  inside it;
- a copy of the cached star catalogs and of the wayfinding database, so
  nothing is downloaded again.

The copy starts with no images; the notebooks add the sample data themselves.
Its image database holds only the user's default observatory configuration,
copied from the real database, so the settings file's
``default_configuration_id`` names a stored configuration. With
``--without-default-configuration`` the copy holds no configuration and its
settings file names no default, so the run has no default configuration at
all.

It prints the path of the copied settings file, for
``ASTROMETRICS_CONFIG_PATH``.
"""

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

import tomlkit

RUN_FOLDER_RELATIVE_PATH = Path("library") / "notebook_run"
"""Where the copy is made, relative to the project root (git-ignored)."""

CONFIG_FILE_NAME = "astrometrics.config.toml"
"""The settings file's name, the same as the real one's."""


def _copy_file(source: Path, destination: Path) -> None:
    """Copy one file, reading a database through SQLite.

    A database is copied with SQLite's own backup, so changes still in its
    write-ahead log are included. Its ``-wal`` and ``-shm`` side files are
    not copied.

    Parameters
    ----------
    source : `Path`
        The file to copy.
    destination : `Path`
        Where to write the copy.
    """
    if source.suffix == ".db":
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as reader:
            with sqlite3.connect(destination) as writer:
                reader.backup(writer)
        return
    shutil.copy2(source, destination)


def _copy_folder_files(source: Path, destination: Path) -> None:
    """Copy the database files directly inside a folder, but not backups.

    Parameters
    ----------
    source : `Path`
        The folder to read. Nothing is copied when it does not exist.
    destination : `Path`
        The folder to write into. It is created.
    """
    destination.mkdir(parents=True, exist_ok=True)
    if not source.is_dir():
        return
    for path in sorted(source.iterdir()):
        if path.is_file() and path.suffix in {".db", ".sqlite", ".json"} and ".bak" not in path.name:
            _copy_file(path, destination / path.name)


def _copy_configuration(real_database: Path, copy_database: Path, configuration_id: str) -> bool:
    """Copy one stored observatory configuration into a new database.

    Parameters
    ----------
    real_database : `Path`
        The real library database. It is only read.
    copy_database : `Path`
        The copy's database. It must not exist yet.
    configuration_id : `str`
        The configuration to copy.

    Returns
    -------
    copied : `bool`
        `True` when the configuration was found and copied.
    """
    if not real_database.is_file():
        return False
    source = sqlite3.connect(f"file:{real_database}?mode=ro", uri=True)
    try:
        statements = [
            row[0]
            for row in source.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name = 'observatory_configurations' "
                "AND sql IS NOT NULL "
                "ORDER BY type DESC"
            )
        ]
        row = source.execute(
            "SELECT id, data_json, configuration_key FROM observatory_configurations WHERE id = ?",
            (configuration_id,),
        ).fetchone()
    except sqlite3.Error:
        return False
    finally:
        source.close()
    if row is None or not statements:
        return False
    destination = sqlite3.connect(copy_database)
    try:
        with destination:
            for statement in statements:
                destination.execute(statement)
            destination.execute(
                "INSERT INTO observatory_configurations (id, data_json, configuration_key) VALUES (?, ?, ?)",
                row,
            )
    finally:
        destination.close()
    return True


def build_notebook_library(project_root: Path, *, without_default_configuration: bool = False) -> Path:
    """Make the throwaway library and its settings file.

    Parameters
    ----------
    project_root : `Path`
        The checkout's root folder.
    without_default_configuration : `bool`, optional
        Leave the copy with no default observatory configuration.

    Returns
    -------
    config_path : `Path`
        The copy's settings file.

    Raises
    ------
    SystemExit
        When the settings file in use is missing or is already the copy's.
    """
    from astrometricslib import get_configuration

    # Only read: the real settings file is never saved here.
    real_config = get_configuration()
    run_folder = (project_root / RUN_FOLDER_RELATIVE_PATH).resolve()
    source_config_path = Path(real_config.config_file_path or "").resolve()
    if source_config_path.is_relative_to(run_folder):
        raise SystemExit(
            f"The settings file {source_config_path} is inside {run_folder}; unset ASTROMETRICS_CONFIG_PATH."
        )
    if not source_config_path.is_file():
        raise SystemExit(f"No settings file found at {source_config_path}.")

    document = tomlkit.parse(source_config_path.read_text(encoding="utf-8"))
    real_library = real_config.get_library_path()
    wayfinding_setting = str(document.get("Wayfinding Library", {}).get("path", "") or "")
    real_wayfinding = (
        project_root / wayfinding_setting
        if wayfinding_setting
        else real_config.get_data_path() / "wayfinding"
    )

    # Only the run folder and the sample data's working copy are ever deleted.
    sample_working_folder = project_root / "library" / "sample_data_working"
    for folder in (run_folder, sample_working_folder):
        if folder.exists():
            shutil.rmtree(folder)
    data_folder = run_folder / "data"
    wayfinding_folder = run_folder / "wayfinding"
    for folder in (data_folder, run_folder / "frames", run_folder / "stacks", wayfinding_folder):
        folder.mkdir(parents=True)
    _copy_folder_files(real_library / "catalogs", data_folder / "catalogs")
    _copy_folder_files(real_wayfinding, wayfinding_folder)

    if "Image Library" not in document:
        document["Image Library"] = tomlkit.table()
    document["Image Library"]["path"] = str(data_folder)
    document["Image Library"]["frames_path"] = str(run_folder / "frames")
    document["Image Library"]["stacks_path"] = str(run_folder / "stacks")
    for key in ("backup_path", "frames_mount_point"):
        document["Image Library"].pop(key, None)
    if "Wayfinding Library" not in document:
        document["Wayfinding Library"] = tomlkit.table()
    document["Wayfinding Library"]["path"] = str(wayfinding_folder)

    # The real default names a configuration of the real database, so that
    # one configuration is copied into the copy's database.
    configuration_section = document.get("Observatory.Configuration")
    default_id = str((configuration_section or {}).get("default_configuration_id", "") or "")
    copied = False
    if default_id and not without_default_configuration:
        copied = _copy_configuration(
            real_library / "astrometrics.db", data_folder / "astrometrics.db", default_id
        )
    if configuration_section is not None and not copied:
        configuration_section.pop("default_configuration_id", None)

    config_path = run_folder / CONFIG_FILE_NAME
    config_path.write_text(tomlkit.dumps(document), encoding="utf-8")
    return config_path


def main() -> None:
    """Build the copy and print its settings file's path."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument(
        "--without-default-configuration",
        action="store_true",
        help="Leave the copy with no default observatory configuration.",
    )
    arguments = parser.parse_args()
    sys.path.insert(0, str(arguments.project_root))
    print(
        build_notebook_library(
            arguments.project_root.resolve(),
            without_default_configuration=arguments.without_default_configuration,
        )
    )


if __name__ == "__main__":
    main()
