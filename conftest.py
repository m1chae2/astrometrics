# ruff: file-ignore[module-import-not-at-top-of-file]
"""Root test configuration and session-wide test isolation for Astrometrics.

This is the only place that makes the temporary library, database folders and
settings file the tests use. Every test suite (astrometricslib,
wayfindinglib, and backend) shares them, so no test can reach the real
settings or data. The other `conftest.py` files add only what their own suite
needs on top of them.

A test that changes settings should not change the shared settings file. It
asks for the `config_in_tmp_path` fixture, which gives it a settings file of
its own. A guard checks that every settings object a test creates reads a
file inside the shared test folder or the test's own folder.
"""

import collections.abc
import functools
import logging
import os
import re
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# 1. Set testing flag immediately so any module loading later sees it
os.environ["ASTROMETRICS_TESTING"] = "1"
# A test must never reach a KStars that is open on this desktop.
os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)

# 2. Configure Matplotlib to use the headless Agg backend.
# Keep Matplotlib's font list in one lasting folder. Step 3 moves
# XDG_CACHE_HOME into a new temporary folder, so without this every test
# process (and every child process) rebuilds the font list first.
os.environ.setdefault(
    "MPLCONFIGDIR",
    os.path.join(
        os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")),
        "astrometrics-tests",
        "matplotlib",
    ),
)
import matplotlib

matplotlib.use("Agg")

# 3. Setup a global temporary directory for tests
_test_tmp_dir = tempfile.TemporaryDirectory()
TEST_TEMP_DIR = Path(_test_tmp_dir.name)

# Point the cache, data and state folders (locks, catalog caches, Siril
# work files, the default library) into the temporary folder, so no test
# writes to the real ~/.cache, ~/.local/share or ~/.local/state.
os.environ["XDG_CACHE_HOME"] = str(TEST_TEMP_DIR / "xdg_cache")
os.environ["XDG_DATA_HOME"] = str(TEST_TEMP_DIR / "xdg_data")
os.environ["XDG_STATE_HOME"] = str(TEST_TEMP_DIR / "xdg_state")
# Keep saved console scripts out of the repository's scripts folder.
os.environ["ASTROMETRICS_SCRIPTS_DIR"] = str(TEST_TEMP_DIR / "scripts")
(TEST_TEMP_DIR / "xdg_cache").mkdir(parents=True, exist_ok=True)
(TEST_TEMP_DIR / "xdg_data").mkdir(parents=True, exist_ok=True)
(TEST_TEMP_DIR / "xdg_state").mkdir(parents=True, exist_ok=True)

# 4. Create isolated library, frames, wayfinding, and logs directories
test_library_path = TEST_TEMP_DIR / "library"
test_frames_path = test_library_path / "frames"
test_wayfinding_path = TEST_TEMP_DIR / "wayfinding_library"
# Equal to what AppConfiguration.get_logs_path() returns:
# <state folder>/astrometrics/logs.
test_logs_path = TEST_TEMP_DIR / "xdg_state" / "astrometrics" / "logs"
test_targets_path = test_library_path / "targets"
test_calibration_path = test_library_path / "calibration"

test_library_path.mkdir(parents=True, exist_ok=True)
test_frames_path.mkdir(parents=True, exist_ok=True)
test_wayfinding_path.mkdir(parents=True, exist_ok=True)
test_logs_path.mkdir(parents=True, exist_ok=True)
test_targets_path.mkdir(parents=True, exist_ok=True)
test_calibration_path.mkdir(parents=True, exist_ok=True)


# Tests of parts that exist only on Linux, which Windows does not collect at
# all. The rules that differ between the systems live in per-system modules
# (`foundation/_system_posix.py` and `_system_windows.py`, and the Siril
# pipes in `siril/core/_pipes_posix.py` and `_pipes_windows.py`); each
# is tested on its own system, Windows by the "windows CI" workflow.
# Path (relative to the project, with "/") -> why.
LINUX_ONLY_TEST_PATHS = {
    "simulator/": "the simulator runs INDI, which is not available on Windows",
    "build/tpm/": "the TPM harness runs the simulator and Linux shell tools",
    "build/linux/": "the Linux setup steps (Flatpak, Siril GPU libraries) exist only on Linux",
    "astrometricslib/_internal/drivers/siril/test/test_siril_command_synchronisation.py": (
        "Siril's Linux pipes are FIFOs; the Windows named pipes are tested in test_siril_windows.py"
    ),
    "astrometricslib/_internal/drivers/siril/test/test_siril_process_cleanup.py": (
        "the cleanup uses fuser, pgrep and process groups; Windows uses taskkill (test_system_windows.py)"
    ),
    "backend/tests/test_copy_path_guard.py": "it tests the Linux-only real-data runs of build/agent_tools",
    "wayfindinglib/test/test_bright_star_catalog_read_only.py": "it uses Unix file owners and modes",
    "wayfindinglib/drivers/test/test_indi_property_dispatch.py": "INDI is not available on Windows",
    "wayfindinglib/drivers/test/test_indi_property_state.py": "INDI is not available on Windows",
    "wayfindinglib/drivers/test/test_indi_worker.py": "INDI is not available on Windows",
}


# Tests that every change runs on Windows. The "windows CI" workflow runs
# only these (`-m windows_sensitive`) on a pull request and a push to main,
# and the whole suite once a week and by hand. A test gets the
# `windows_sensitive` marker when its file mentions something that behaves
# differently on Windows. The rule reads the file's text, so a new test of
# these things is picked up without anyone adding it to a list. A pattern
# names code that does the Windows-relevant work itself (a per-system module,
# a platform check, `Popen`, `os.replace`, `platformdirs`), not code that only
# uses a scratch folder, mocks `subprocess`, or builds a path with `as_posix`;
# those run on Windows only once a week. Reason -> what in the file's text
# counts. A test marked `spawns_processes` (it starts
# real worker processes, slow on a two-core Windows runner) is left out of the
# short run (`not spawns_processes`) and still runs in the full suite.
WINDOWS_SENSITIVE_PATTERNS = {
    "it tests a per-system module or the Windows set-up": (
        r"_system_windows|_system_posix|foundation\.system\b|foundation import system\b"
        r"|_pipes_windows|_pipes_posix|siril\.core\.pipes|siril\.core import pipes"
        r"|set_up_programs|build/windows|setup_windows"
    ),
    "it checks which system runs": (
        r"sys\.platform|\bwin32\b|platform\.system|\bos\.name\b|PureWindowsPath|PurePosixPath"
    ),
    "it handles path separators or drive letters": r"\bos\.sep\b|\bos\.pathsep\b|\bos\.altsep\b|\bntpath\b",
    "it makes links": r"\bos\.symlink\b|symlink_to|is_symlink|readlink|hardlink|\bos\.link\b",
    "it starts or stops processes": (
        r"\bPopen\b|\bos\.kill\b|\bsignal\.(?:SIG|signal\b|raise_signal|alarm)|taskkill|\bstart_new_session\b"
    ),
    "it replaces or locks files": r"\bos\.replace\b|msvcrt|fcntl|filelock|FileLock",
    "it finds the settings, cache or data folders": (
        r"platformdirs|user_(?:config|data|cache|state|log)_(?:dir|path)"
    ),
    "it writes line endings": r"os\.linesep|CRLF",
}

# Extra test files that are Windows-sensitive although no pattern above
# finds them. Path (relative to the project, with "/") -> why.
WINDOWS_SENSITIVE_EXTRA_TEST_PATHS = {
    "mcp_servers/common/test/test_path_sandbox.py": (
        "it checks whether a path lies inside a folder, which depends on drive letters and separators"
    ),
    "backend/tests/test_static_mounts.py": "it turns folder paths into web addresses",
    "backend/tests/test_deletion_archive.py": (
        "the delete list must name files whose paths have no drive letter"
    ),
    "backend/tests/test_image_service_delete.py": (
        "the delete list must name files whose paths have no drive letter"
    ),
    "astrometricslib/_internal/drivers/siril/test/test_siril_star_lists.py": (
        "it stages frames for Siril, by a hard link on Windows and a symbolic link on Linux"
    ),
    "astrometricslib/pipelines/spectroscopy/test/pre_processing/test_extractor_c_equivalence.py": (
        "Windows builds the compiled spectrum fit with its own compiler"
    ),
}


@functools.cache
def windows_sensitive_reasons(test_file: Path) -> tuple[str, ...]:
    """Say why a test file is Windows-sensitive, if it is.

    Parameters
    ----------
    test_file : `pathlib.Path`
        A test file inside the project.

    Returns
    -------
    reasons : `tuple` [`str`]
        One reason from `WINDOWS_SENSITIVE_PATTERNS` for each pattern the
        file's text matches, and the reason from
        `WINDOWS_SENSITIVE_EXTRA_TEST_PATHS` when the file is listed there.
        Empty when the file is not Windows-sensitive.
    """
    try:
        text = test_file.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return ()
    reasons = [reason for reason, pattern in WINDOWS_SENSITIVE_PATTERNS.items() if re.search(pattern, text)]
    try:
        relative = _project_path(test_file)
    except ValueError:
        relative = ""
    if relative in WINDOWS_SENSITIVE_EXTRA_TEST_PATHS:
        reasons.append(WINDOWS_SENSITIVE_EXTRA_TEST_PATHS[relative])
    return tuple(reasons)


def _project_path(path: Path) -> str:
    """Give a path relative to the project, written with "/".

    Parameters
    ----------
    path : `pathlib.Path`
        A path inside the project.

    Returns
    -------
    relative : `str`
        The path from the project folder, with "/" between parts, and a
        "/" at the end of a folder.
    """
    relative = path.resolve().relative_to(Path(__file__).resolve().parent).as_posix()
    return relative + "/" if path.is_dir() else relative


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Leave out the tests of Linux-only parts on Windows.

    Returns
    -------
    ignore : `bool` or `None`
        `True` on Windows for a path in `LINUX_ONLY_TEST_PATHS`; `None`
        (no opinion) otherwise.
    """
    if sys.platform != "win32":
        return None
    try:
        relative = _project_path(collection_path)
    except ValueError:
        return None
    return True if any(relative.startswith(path) for path in LINUX_ONLY_TEST_PATHS) else None


def pytest_report_header(config: pytest.Config) -> list[str] | None:
    """Say which Linux-only tests a Windows run leaves out.

    Returns
    -------
    lines : `list` [`str`] or `None`
        One line per left-out path on Windows; `None` on Linux.
    """
    if sys.platform != "win32":
        return None
    return [f"Not collected on Windows: {path} ({why})" for path, why in LINUX_ONLY_TEST_PATHS.items()]


def pytest_configure(config: pytest.Config) -> None:
    """Register the ``linux_only`` marker."""
    config.addinivalue_line(
        "markers", "linux_only(reason): the test checks Linux-only behavior and is skipped on Windows"
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark the Windows-sensitive tests; skip ``linux_only`` ones on Windows.

    Every system adds the ``windows_sensitive`` marker (see
    `windows_sensitive_reasons`), so ``-m windows_sensitive`` picks the same
    tests on Linux and Windows. The hook runs first, before ``-m`` chooses
    the tests.
    """
    for item in items:
        if windows_sensitive_reasons(item.path):
            item.add_marker(pytest.mark.windows_sensitive)
    if sys.platform != "win32":
        return
    for item in items:
        marker = item.get_closest_marker("linux_only")
        if marker is not None:
            reason = marker.args[0] if marker.args else marker.kwargs.get("reason", "Linux only")
            item.add_marker(pytest.mark.skip(reason=f"Linux only: {reason}"))


def _shipped_camera_sections_toml() -> str:
    """Read the real camera sections out of the shipped config template.

    Keeps the test fixture's camera catalog (aliases, record names,
    quantum efficiency curves) identical to the shipped one without
    duplicating it by hand.

    Returns
    -------
    sections_text : `str`
        Every ``[Observatory.Camera.<name>]`` section's TOML text,
        concatenated.
    """
    import tomlkit

    template_path = Path(__file__).parent / "astrometricslib" / "astrometrics.config.example.toml"
    document = tomlkit.parse(template_path.read_text(encoding="utf-8"))
    blocks = []
    for section_name, table in document.items():
        if section_name.startswith("Observatory.Camera.") and "clip_ceiling_adu" in table:
            blocks.append(f'["{section_name}"]\n{tomlkit.dumps(table)}')
    return "\n".join(blocks)


test_config_path = TEST_TEMP_DIR / "astrometrics.config.toml"
# Paths are single-quoted (literal) TOML strings, so the backslashes of a
# Windows path are not read as escapes. The file is UTF-8 on every system.
test_config_path.write_text(
    f'["Image Library"]\n'
    f"path = '{test_library_path}'\n"
    f"frames_path = '{test_frames_path}'\n\n"
    f'["Wayfinding Library"]\n'
    f"path = '{test_wayfinding_path}'\n\n"
    # One process per job, so a test does not start a pool.
    f'["Processing.Parallelism"]\n'
    f'workers_per_job = "1"\n\n' + _shipped_camera_sections_toml(),
    encoding="utf-8",
)
os.environ["ASTROMETRICS_CONFIG"] = str(test_config_path)
os.environ["ASTROMETRICS_CONFIG_PATH"] = str(test_config_path)

# 5. Mock astroquery to avoid external network calls
mock_astroquery = MagicMock()
sys.modules.setdefault("astroquery", mock_astroquery)
sys.modules.setdefault("astroquery.simbad", mock_astroquery.simbad)
sys.modules.setdefault("astroquery.astrometry_net", mock_astroquery.astrometry_net)
# Code catches astroquery's own exception classes, so the stand-ins must be
# real exception classes rather than mock attributes.
mock_astroquery.exceptions.TimeoutError = type("TimeoutError", (Exception,), {})
mock_astroquery.exceptions.RemoteServiceError = type("RemoteServiceError", (Exception,), {})
mock_astroquery.exceptions.TableParseError = type("TableParseError", (Exception,), {})
sys.modules.setdefault("astroquery.exceptions", mock_astroquery.exceptions)

from astrometricslib import AppConfiguration
from astrometricslib.foundation import config as config_loader


@pytest.fixture(scope="session")
def test_directories() -> types.SimpleNamespace:
    """Name the shared temporary folders the tests work in.

    Returns
    -------
    directories : `types.SimpleNamespace`
        ``temp`` (the top folder), ``library``, ``frames``, ``wayfinding``,
        ``logs``, ``targets``, ``calibration`` and ``config`` (the shared
        settings file).
    """
    return types.SimpleNamespace(
        temp=TEST_TEMP_DIR,
        library=test_library_path,
        frames=test_frames_path,
        wayfinding=test_wayfinding_path,
        logs=test_logs_path,
        targets=test_targets_path,
        calibration=test_calibration_path,
        config=test_config_path,
    )


@pytest.fixture(scope="session")
def shipped_camera_sections() -> str:
    """Give the camera sections of the shipped settings template.

    Returns
    -------
    sections_text : `str`
        See `_shipped_camera_sections_toml`.
    """
    return _shipped_camera_sections_toml()


@pytest.fixture(scope="session", autouse=True)
def shared_test_settings_file() -> collections.abc.Generator[None]:
    """Point every settings object at the shared test settings file.

    Replaces the settings file lookup and the project root for the whole
    session, and puts the originals back at the end. Done here and not when
    this file is imported, so the change is visible, undoable and does not
    depend on import order.

    Yields
    ------
    None
        Control, while the tests run.
    """
    patcher = pytest.MonkeyPatch()
    patcher.setattr(AppConfiguration, "_find_config_file", lambda self: test_config_path)
    patcher.setattr(AppConfiguration, "get_project_root", lambda self: TEST_TEMP_DIR)
    try:
        yield
    finally:
        patcher.undo()


@pytest.fixture(scope="session", autouse=True)
def isolate_config_singleton(
    shared_test_settings_file: None,
) -> collections.abc.Generator[AppConfiguration]:
    """Make the shared settings object read the shared test settings file.

    This makes sure tests don't accidentally change the real settings used by
    the main program. It puts the original settings object back when the
    tests are done.

    Parameters
    ----------
    shared_test_settings_file : `None`
        Makes sure the settings file lookup is patched first.

    Yields
    ------
    sandbox_config : `AppConfiguration`
        The temporary settings object tests should use.
    """
    original_instance = getattr(config_loader, "_instance", None)
    sandbox_config = AppConfiguration()
    config_loader._instance = sandbox_config
    yield sandbox_config
    config_loader._instance = original_instance


@pytest.fixture(autouse=True)
def root_logging_is_restored() -> collections.abc.Generator[None]:
    """Put the root logger's level and handlers back after each test.

    A test that runs a script's ``main`` also runs its `configure_logging`
    call, which may set the root logger to a quieter level, such as
    ``WARNING``. Without this, later tests in the same process would lose
    their ``INFO`` messages, and a test that reads a job log would fail
    only when it happens to run after such a script test.
    """
    root = logging.getLogger()
    level = root.level
    handlers = list(root.handlers)
    yield
    root.setLevel(level)
    for handler in list(root.handlers):
        if handler not in handlers:
            root.removeHandler(handler)
    for handler in handlers:
        if handler not in root.handlers:
            root.addHandler(handler)


@pytest.fixture(autouse=True)
def settings_files_stay_in_test_folders(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Fail a test whose settings object reads a file outside the test folders.

    A settings object that reads the real settings file would change what the
    test sees depending on the machine, and a save could overwrite it. The
    allowed places are the shared test folder and the folders pytest makes for
    tests (``tmp_path``).
    """
    allowed_folders = (TEST_TEMP_DIR.resolve(), tmp_path_factory.getbasetemp().resolve())
    real_load_configuration = AppConfiguration.load_configuration

    def load_configuration_inside_test_folders(self: AppConfiguration) -> None:
        """Check which file would be read, and only then load the settings."""
        config_file = Path(self._find_config_file()).resolve()
        assert any(folder in config_file.parents for folder in allowed_folders), (
            f"A test made a settings object that reads '{config_file}', outside the test folders "
            f"{[str(folder) for folder in allowed_folders]}. Use the config_in_tmp_path fixture."
        )
        real_load_configuration(self)

    monkeypatch.setattr(AppConfiguration, "load_configuration", load_configuration_inside_test_folders)


@pytest.fixture(autouse=True)
def shared_settings_file_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> collections.abc.Generator[None]:
    """Keep every test's settings changes out of the shared settings file.

    Every test shares one settings file. A test that saves a change to it (for
    example with ``update_config`` on a settings object that reads it) changes
    what every later test sees, so a suite can pass in one order and fail in
    another. Two things stop that:

    - A settings object that would save into the shared file saves into a
      file in the test's own folder instead.
    - If the shared file changes anyway, by some other route, it is put back
      as it was and the test fails with a pointer to the fix, so one such test
      does not hide the others.

    Parameters
    ----------
    tmp_path : `Path`
        The test's own folder.
    monkeypatch : `pytest.MonkeyPatch`
        Used to replace the save for the length of the test.

    Yields
    ------
    None
        Control, while the test runs.
    """
    real_save_configuration = AppConfiguration.save_configuration

    def save_outside_the_shared_file(self: AppConfiguration) -> None:
        """Save to the test's own folder, not over the shared file."""
        target = Path(self.config_file_path or self._find_config_file())
        if target.resolve() == test_config_path.resolve():
            self.config_file_path = tmp_path / f"saved_{id(self)}.config.toml"
        real_save_configuration(self)

    monkeypatch.setattr(AppConfiguration, "save_configuration", save_outside_the_shared_file)
    text_before = test_config_path.read_text(encoding="utf-8")
    yield
    text_after = test_config_path.read_text(encoding="utf-8")
    if text_after != text_before:
        test_config_path.write_text(text_before, encoding="utf-8")
        pytest.fail(
            "This test changed the shared test settings file, which every other test also reads. "
            "Use the config_in_tmp_path fixture to give the test a settings file of its own.",
            pytrace=False,
        )


@pytest.fixture
def config_in_tmp_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Give a test a settings object with a settings file of its own.

    The file lies in the test's own folder, with an image library and a
    wayfinding library inside that folder. The test can change
    and save settings without touching the shared file or any other test.

    Returns
    -------
    configuration : `AppConfiguration`
        A new settings object reading the test's own settings file.
    """
    library_path = tmp_path / "library"
    library_path.mkdir()
    wayfinding_path = tmp_path / "wayfinding_library"
    wayfinding_path.mkdir()
    own_config_path = tmp_path / "astrometrics.config.toml"
    own_config_path.write_text(
        # Literal TOML strings ('...'): the backslashes of a Windows path stay
        # as they are instead of being read as escape codes.
        f"[\"Image Library\"]\npath = '{library_path}'\n\n"
        f"[\"Wayfinding Library\"]\npath = '{wayfinding_path}'\n\n" + _shipped_camera_sections_toml(),
        encoding="utf-8",
    )
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: own_config_path)
    return AppConfiguration()


@pytest.fixture(scope="session", autouse=True)
def setup_root_test_environment() -> collections.abc.Generator[None]:
    """Create the safe testing folder and delete it when tests are finished.

    SQLite connections can lazily create -wal/-shm files after the last
    query, which occasionally races the folder removal and raises ENOTEMPTY,
    so the removal is tried again once after a short pause.

    Windows does not delete a file that is still open, and a log handler the
    tests made may still hold its log file. On Windows the log handlers are
    closed first, and anything still held after the second try is left for
    the system's temporary-file cleanup instead of failing the run.
    """
    yield
    import time

    if sys.platform == "win32":
        logging.shutdown()
    try:
        _test_tmp_dir.cleanup()
    except OSError:
        time.sleep(0.5)
        if sys.platform == "win32":
            import shutil

            shutil.rmtree(_test_tmp_dir.name, ignore_errors=True)
        else:
            _test_tmp_dir.cleanup()


@pytest.fixture(autouse=True)
def isolated_cache_folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own cache folder, so nothing leaks across tests.

    The folder sits outside the test's own ``tmp_path``, because some tests
    check exactly which files they wrote there.
    """
    cache_folder = tmp_path_factory.mktemp("xdg_cache")
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_folder))


@pytest.fixture(autouse=True)
def no_tile_download(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop a test that makes a target from starting a star tile download."""
    from astrometricslib.pipelines.astrometry.utilities import tile_download

    # The real function stays reachable for its own tests.
    if not hasattr(tile_download, "real_start_tile_download"):
        tile_download.real_start_tile_download = tile_download.start_tile_download  # type: ignore[attr-defined]
    monkeypatch.setattr(tile_download, "start_tile_download", lambda config, target: False)


@pytest.fixture
def real_tile_download(no_tile_download: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the real function back, for the tests of its own checks."""
    from astrometricslib.pipelines.astrometry.utilities import tile_download

    monkeypatch.setattr(
        tile_download,
        "start_tile_download",
        tile_download.real_start_tile_download,  # type: ignore[attr-defined]
    )
