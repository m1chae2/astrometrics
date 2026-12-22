"""Purpose: Tests for the guard that protects the real library from agent runs.

Description: ``build/agent_tools/copy_path_guard.py`` refuses a real-data run
when a copy database stores absolute paths outside the copy. These tests
build a small copy database through the library's target store (so its
``targets``, ``frames`` and ``stacks`` tables are the real ones) and check
that a clean copy passes, a real stacks path is refused (also inside the frames
folder), frames may stay under the frames folder, the copy's own folders must
be in the copy, a wayfinding database is scanned, and repointing fixes the
copy.
"""

import importlib.util
import json
import shutil
import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.library_tables import TargetStore
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

SCRIPT_PATH = Path(__file__).resolve().parent.parent.parent / "build" / "agent_tools" / "copy_path_guard.py"
spec = importlib.util.spec_from_file_location("copy_path_guard", SCRIPT_PATH)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

AWK = shutil.which("awk") or "awk"
REAL_STACKS = "/real/stacks"
REAL_FRAMES = "/real/frames"


def _make_copy(
    tmp_path: Path,
    stacked_images: Sequence[str] = (),
    frame_paths: Sequence[str] = (),
    frames_in_config: bool = True,
) -> Path:
    """Build a copy library with one target, its frames and its stacks.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The scratch folder.
    stacked_images : `Sequence` [`str`], optional
        The stack file of each of the target's stacks.
    frame_paths : `Sequence` [`str`], optional
        The file of each of the target's frames.
    frames_in_config : `bool`, optional
        Whether the config names the real frames folder.

    Returns
    -------
    config_file : `pathlib.Path`
        The copy config.
    """
    library = tmp_path / "library"
    library.mkdir()
    TargetStore(str(library / "astrometrics.db")).save([
        Target(
            id="m13",
            common_name="M 13",
            frames=[FrameRecord(path=path) for path in frame_paths],
            stacks=[
                StackConfigurationResult(configuration_key=f"camera{index}", filter="L", stacked_image=path)
                for index, path in enumerate(stacked_images)
            ],
        )
    ])
    config_file = tmp_path / "copy.config"
    lines = ["[Image Library]", f'path = "{library}"', f'stacks_path = "{tmp_path / "stacks"}"']
    lines += ["[Wayfinding Library]", f'path = "{tmp_path / "wayfinding"}"', "[Image Library]"]
    if frames_in_config:
        lines.append(f'frames_path = "{REAL_FRAMES}"')
    config_file.write_text("\n".join(lines) + "\n")
    return config_file


def _stored(tmp_path: Path, table: str, column: str) -> str:
    """Read one column of the first row of a table of the copy database.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The scratch folder.
    table : `str`
        ``frames`` or ``stacks``.
    column : `str`
        ``path`` or ``stacked_image``.

    Returns
    -------
    value : `str`
        The stored value.
    """
    connection = sqlite3.connect(tmp_path / "library" / "astrometrics.db")
    try:
        return connection.execute(f"SELECT {column} FROM {table}").fetchone()[0]  # ruff: ignore[hardcoded-sql-expression]
    finally:
        connection.close()


def test_clean_copy_passes(tmp_path: Path) -> None:
    """A copy whose stored paths are all inside the copy has no offenders."""
    config_file = _make_copy(tmp_path, stacked_images=[str(tmp_path / "stacks/lights/M13/M13_Stacked.fits")])
    assert guard.check(config_file, tmp_path) == []


def test_real_stacks_path_is_refused(tmp_path: Path) -> None:
    """A real stacks path is listed with its table and column."""
    config_file = _make_copy(tmp_path, stacked_images=[f"{REAL_STACKS}/lights/M13/M13_Stacked.fits"])
    offenders = guard.check(config_file, tmp_path)
    assert len(offenders) == 1
    assert offenders[0][1] == "stacks"
    assert offenders[0][3] == "stacked_image:"


def test_frames_path_is_allowed(tmp_path: Path) -> None:
    """Paths under the config's frames folder may stay at their real place."""
    config_file = _make_copy(tmp_path, frame_paths=[f"{REAL_FRAMES}/lights/M13/frame1.fits"])
    assert guard.check(config_file, tmp_path) == []


def test_repoint_fixes_the_copy(tmp_path: Path) -> None:
    """Repointing moves stacks paths into the copy, not frames paths."""
    config_file = _make_copy(
        tmp_path,
        stacked_images=[f"{REAL_STACKS}/lights/M13/M13_Stacked.fits"],
        frame_paths=[f"{REAL_FRAMES}/lights/M13/f.fits"],
    )
    assert guard.repoint(config_file, tmp_path, real_data_folder="/real/data") == 1
    assert guard.check(config_file, tmp_path) == []
    assert _stored(tmp_path, "stacks", "stacked_image") == str(
        tmp_path / "stacks" / "lights" / "M13" / "M13_Stacked.fits"
    )
    assert _stored(tmp_path, "frames", "path") == f"{REAL_FRAMES}/lights/M13/f.fits"


def test_repoint_refuses_database_outside_scratch(tmp_path: Path) -> None:
    """Repointing refuses a database outside the scratch folder."""
    config_file = _make_copy(tmp_path, stacked_images=["/real/stacks/lights/x"])
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(ValueError):
        guard.repoint(config_file, other)


def test_wayfinding_database_outside_path_is_refused(tmp_path: Path) -> None:
    """A wayfinding.db that stores a real path is found in its own folder."""
    config_file = _make_copy(tmp_path)
    wayfinding = tmp_path / "wayfinding"
    wayfinding.mkdir()
    connection = sqlite3.connect(wayfinding / "wayfinding.db")
    connection.execute("CREATE TABLE sessions (id TEXT, payload TEXT)")
    connection.execute(
        "INSERT INTO sessions VALUES ('s1', ?)", (json.dumps({"log": "/real/data/wayfinding/ekos.log"}),)
    )
    connection.commit()
    connection.close()
    offenders = guard.check(config_file, tmp_path)
    assert [(row[0], row[1], row[2]) for row in offenders] == [("wayfinding.db", "sessions", "s1")]
    assert guard.repoint(config_file, tmp_path, real_data_folder="/real/data") == 1
    assert guard.check(config_file, tmp_path) == []


def test_mirror_outside_moves_unmapped_paths_into_the_copy(tmp_path: Path) -> None:
    """With ``mirror_outside`` a stale path moves to ``<scratch>/outside``."""
    stale = "/old/place/lights/M1/M1_Stacked.fits"
    config_file = _make_copy(
        tmp_path, stacked_images=[stale], frame_paths=[f"{REAL_FRAMES}/lights/M13/f.fits"]
    )
    assert guard.repoint(config_file, tmp_path, mirror_outside=True) == 1
    assert guard.check(config_file, tmp_path) == []
    assert _stored(tmp_path, "stacks", "stacked_image") == str(tmp_path / "outside" / stale.lstrip("/"))
    assert _stored(tmp_path, "frames", "path") == f"{REAL_FRAMES}/lights/M13/f.fits"


@pytest.mark.parametrize("stacks_folder", [f"{REAL_FRAMES}/stacks", REAL_FRAMES])
@pytest.mark.parametrize("mirror_outside", [False, True])
def test_stacks_inside_the_frames_folder_are_refused_and_repointed(
    tmp_path: Path, stacks_folder: str, mirror_outside: bool
) -> None:
    """A real stack under the frames folder is refused, moved, then clean."""
    stack = f"{stacks_folder}/lights/M13/M13_Stacked.fits"
    frame = f"{REAL_FRAMES}/lights/M13/f.fits"
    config_file = _make_copy(tmp_path, stacked_images=[stack], frame_paths=[frame])
    assert [(row[1], row[4]) for row in guard.check(config_file, tmp_path)] == [("stacks", stack)]
    assert guard.repoint(config_file, tmp_path, mirror_outside=mirror_outside) == 1
    assert guard.check(config_file, tmp_path) == []
    expected = (
        tmp_path / "outside" / stack.lstrip("/")
        if mirror_outside
        else tmp_path / "stacks" / "lights" / "M13" / "M13_Stacked.fits"
    )
    assert _stored(tmp_path, "stacks", "stacked_image") == str(expected)
    assert _stored(tmp_path, "frames", "path") == frame


def test_frame_references_stay_and_stack_references_are_refused(tmp_path: Path) -> None:
    """Frames named in a stack's quality record may stay; group stacks not."""
    config_file = _make_copy(tmp_path, stacked_images=[str(tmp_path / "stacks/lights/M13/s.fits")])
    frame = f"{REAL_FRAMES}/lights/M13/f.fits"
    excluded = f"{REAL_FRAMES}/lights/M13/_excluded/bad.fits"
    group = f"{REAL_FRAMES}/stacks/lights/M13/groups/g.fits"
    quality = {
        "stacking": {
            "stackingMetrics": {
                "excludedFrames": [{"path": excluded}],
                "registrationReferenceFrame": frame,
                "spectralRegistrationFlags": [{"path": frame}],
                "exposureGroups": [{"stackPath": group}],
            }
        },
        "photometry": {
            "photometryMetrics": {
                "rejectedFrames": [{"path": excluded}],
                "frameEnsembleComposition": [{"framePath": frame}],
            }
        },
    }
    connection = sqlite3.connect(tmp_path / "library" / "astrometrics.db")
    connection.execute("UPDATE stacks SET quality_json = ?", (json.dumps(quality),))
    connection.commit()
    connection.close()
    assert [row[4] for row in guard.check(config_file, tmp_path)] == [group]
    assert guard.repoint(config_file, tmp_path) == 1
    assert guard.check(config_file, tmp_path) == []
    stored = json.loads(_stored(tmp_path, "stacks", "quality_json"))
    metrics = stored["stacking"]["stackingMetrics"]
    assert metrics["exposureGroups"][0]["stackPath"] == str(tmp_path / "stacks/lights/M13/groups/g.fits")
    assert metrics["excludedFrames"][0]["path"] == excluded


@pytest.mark.parametrize(
    ("key", "line"),
    [
        ("stacks_path", f'stacks_path = "{REAL_FRAMES}/stacks"'),
        ("stacks_path", ""),
        ("path", f'path = "{REAL_FRAMES}"'),
        ("path", ""),
    ],
)
def test_copy_folder_settings_outside_the_copy_are_refused(tmp_path: Path, key: str, line: str) -> None:
    """A library or stacks folder outside the copy, or unset, is refused."""
    config_file = _make_copy(tmp_path)
    lines = config_file.read_text().splitlines()
    position = next(index for index, text in enumerate(lines) if text.startswith(f"{key} = "))
    lines[position] = line
    config_file.write_text("\n".join(lines) + "\n")
    assert key in [row[3] for row in guard.check(config_file, tmp_path)]
    with pytest.raises(ValueError):
        guard.repoint(config_file, tmp_path)


def test_overlay_folder_may_hold_the_stacks(tmp_path: Path) -> None:
    """A writable folder outside the copy, an overlay, may hold stacks."""
    stack = f"{REAL_FRAMES}/stacks/lights/M13/s.fits"
    config_file = _make_copy(tmp_path, stacked_images=[stack])
    assert guard.check(config_file, tmp_path, writable_folders=(REAL_FRAMES,)) == []


def test_quoted_section_name_is_read(tmp_path: Path) -> None:
    """Read a TOML section written with quotes, ``["Wayfinding Library"]``.

    The TPM sandbox config is written this way. When the reader missed it,
    the guard fell back to the real data folder's wayfinding database.
    """
    config = tmp_path / "astrometrics.config.toml"
    config.write_text(f'["Wayfinding Library"]\npath = "{tmp_path / "wayfinding"}"\n')
    value = guard.read_config_value_in_section(config, "Wayfinding Library", "path")
    assert value == str(tmp_path / "wayfinding")


@pytest.mark.parametrize(
    "config_text",
    [
        '["Processing.Siril"]\nset_aside_bad_frames_enabled = "true"\nx = "1"\n["Other"]\ny = "2"\n',
        '["Processing.Siril"]\nx = "1"\n["Other"]\ny = "2"\n',
        '["Other"]\ny = "2"\n["Processing.Siril"]\nx = "1"\n',
        '["Other"]\ny = "2"\n',
    ],
)
def test_set_aside_off_filter_forces_the_key_off(tmp_path: Path, config_text: str) -> None:
    """Check the ``realrun.sh`` filter turns set-aside off in any config."""
    source = tmp_path / "copy.toml"
    source.write_text(config_text)
    awk_path = SCRIPT_PATH.parent / "set_aside_off.awk"
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] (fixed arguments)
        [AWK, "-f", str(awk_path), str(source)], capture_output=True, text=True, check=True
    )
    parsed = tomllib.loads(result.stdout)
    assert parsed["Processing.Siril"]["set_aside_bad_frames_enabled"] == "false"
    assert "x" in parsed["Processing.Siril"] or "x" not in config_text
    assert parsed.get("Other", {}).get("y", "2") == "2"
