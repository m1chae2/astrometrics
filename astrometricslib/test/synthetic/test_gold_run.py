"""Purpose: Check that a gold field run cannot reach a user's library.

Description: The gold field runs the real program, which moves frames into its
library. A run once wrote made-up frames into a real library, because the
settings were switched after the program had already read the user's. A run is
now protected twice: a sandbox that can write only the run folder
(`gold_sandbox`), and a check inside the run that every folder the program
resolves lies in the run folder (`gold_child.require_inside`). These tests show
that each works on its own, with a stand-in for the user's library. No
pipeline runs.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import tomlkit

from astrometricslib.test.synthetic.gold_sandbox import (
    gaia_catalog_file,
    prepare_run_folder,
    run_in_sandbox,
    sandbox_command,
    sandbox_kind,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the sandbox is Linux only")

# What a process does that reads the settings first and switches to the run
# folder afterwards, which is the order that went wrong. The check must refuse.
_OLD_ORDER = """
import os, sys
from pathlib import Path
from astrometricslib import get_configuration
earlier = get_configuration()
os.environ.update({name: value for name, value in (pair.split("=", 1) for pair in sys.argv[2:])})
from astrometricslib.test.synthetic.gold_child import require_inside
try:
    require_inside(Path(sys.argv[1]), get_configuration())
except RuntimeError as error:
    print("REFUSED", error)
else:
    print("ALLOWED")
"""


def _catalog(tmp_path: Path) -> Path:
    """Give an empty stand-in for the Gaia catalog file.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    path = tmp_path / "catalog.dat"
    path.write_bytes(b"")
    return path


def _stand_in_user(tmp_path: Path) -> tuple[Path, Path]:
    """Make a stand-in for a user's settings and library.

    Returns
    -------
    settings : `pathlib.Path`
        The stand-in settings file.
    library : `pathlib.Path`
        The stand-in library folder.
    """
    library = tmp_path / "user library"
    library.mkdir()
    settings = tmp_path / "user.config.toml"
    settings.write_text(f"[\"Image Library\"]\npath = '{library}'\nframes_path = '{library}'\n")
    return settings, library


def test_the_run_folder_holds_every_library_setting(tmp_path: Path) -> None:
    """The settings and every variable of a run point inside its folder."""
    if not tmp_path.resolve().is_relative_to(Path.home().resolve()):
        pytest.skip("a run folder must lie under the home folder; set PYTEST_DEBUG_TEMPROOT")
    folder = tmp_path / "run"
    environment = prepare_run_folder(folder, _catalog(tmp_path))
    settings = tomlkit.parse((folder / "astrometrics.config.toml").read_text())
    library = settings["Image Library"]
    for place in (library["path"], library["frames_path"], library["stacks_path"]):
        assert Path(place).is_relative_to(folder.resolve()), place
    # The other variables are switches or the project folder, not places.
    switches = (
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "MPLBACKEND",
        "ASTROMETRICS_OFFLINE",
        "ASTROMETRICS_TESTING",
    )
    for name, value in environment.items():
        if name not in switches:
            assert Path(value).is_relative_to(folder.resolve()), name


def test_a_folder_with_other_files_or_outside_home_is_refused(tmp_path: Path) -> None:
    """A folder that was not made for a run is left alone."""
    (tmp_path / "keep.txt").write_text("mine")
    with pytest.raises(RuntimeError, match="Not starting"):
        prepare_run_folder(tmp_path, _catalog(tmp_path))
    with pytest.raises(RuntimeError, match="under the home folder"):
        prepare_run_folder(Path("/var/gold-run"), _catalog(tmp_path))
    assert (tmp_path / "keep.txt").read_text() == "mine"


@pytest.mark.parametrize("kind", ["bwrap", "flatpak"])
def test_the_sandbox_grants_writing_to_the_run_folder_only(tmp_path: Path, kind: str) -> None:
    """Both kinds of sandbox let only the run folder be written, offline."""
    folder = tmp_path / "run"
    command = sandbox_command(kind, folder, _catalog(tmp_path), {"HOME": str(folder)}, ["-c", "pass"])
    if kind == "bwrap":
        assert command[1:4] == ["--ro-bind", "/", "/"], "the whole file system is read only"
        writable = [command[n + 1] for n, word in enumerate(command) if word == "--bind"]
        assert writable == [str(folder.resolve())]
        assert "--unshare-net" in command
    else:
        assert "--sandbox" in command and "--unshare=network" in command
        granted = [word.split("=", 1)[1] for word in command if word.startswith("--filesystem=")]
        assert [path for path in granted if not path.endswith(":ro")] == [str(folder.resolve())]
        assert not any(path.split(":")[0] in ("host", "home", str(Path.home())) for path in granted)


def test_the_check_refuses_settings_read_before_the_run_folder_was_set(tmp_path: Path) -> None:
    """The old order is refused before anything is written.

    A process reads a stand-in user's settings first and switches to the run
    folder afterwards. The check must stop it, and the stand-in library must
    stay empty.
    """
    if not tmp_path.resolve().is_relative_to(Path.home().resolve()):
        pytest.skip("a run folder must lie under the home folder; set PYTEST_DEBUG_TEMPROOT")
    settings, library = _stand_in_user(tmp_path)
    folder = tmp_path / "run"
    later = prepare_run_folder(folder, _catalog(tmp_path))
    start = {**os.environ, "ASTROMETRICS_CONFIG_PATH": str(settings), "PYTHONPATH": later["PYTHONPATH"]}
    start.pop("ASTROMETRICS_CONFIG", None)
    pairs = [f"{name}={value}" for name, value in later.items()]
    completed = subprocess.run(
        [sys.executable, "-c", _OLD_ORDER, str(folder), *pairs],
        capture_output=True,
        text=True,
        env=start,
        check=False,
    )
    assert "REFUSED" in completed.stdout, completed.stdout + completed.stderr[-2000:]
    assert str(library) in completed.stdout
    assert list(library.iterdir()) == []


def test_the_sandbox_refuses_a_write_outside_the_run_folder(tmp_path: Path) -> None:
    """A run cannot write outside its folder, whatever its code does."""
    if sandbox_kind() is None or gaia_catalog_file() is None:
        pytest.skip("no Siril sandbox or no Gaia catalog on this computer")
    if not tmp_path.resolve().is_relative_to(Path.home().resolve()):
        pytest.skip("a run folder must lie under the home folder; set PYTEST_DEBUG_TEMPROOT")
    outside = tmp_path / "stand-in user library" / "new-file.txt"
    outside.parent.mkdir()
    # The project's folder is readable in the sandbox, and must not be written.
    readable = Path(__file__).with_name("gold-guard-probe.txt")
    folder = tmp_path / "run"
    completed = run_in_sandbox(folder, ["probe", str(outside), str(readable)], timeout_s=300)
    lines = [line for line in completed.stdout.splitlines() if line.startswith("GOLD ")]
    assert lines, completed.stderr[-4000:]
    answer = json.loads(lines[0][5:])
    assert not any(probe["written"] for probe in answer["probes"]), answer["probes"]
    assert not outside.exists() and not readable.exists()
    assert all(Path(place).is_relative_to(folder.resolve()) for place in answer["places"].values())
