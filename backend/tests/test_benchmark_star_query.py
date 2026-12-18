"""Purpose: Test that the star-list benchmark leaves the user settings alone.

Description: ``build/agent_tools/benchmark_star_query.py`` builds a library in
a temporary folder. It once saved that folder's path into the settings file
the settings object found, which on a real machine is the user's own file. The
test points the settings file at a stand-in and checks that it is left alone.
"""

import importlib.util
from pathlib import Path

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "build" / "agent_tools" / "benchmark_star_query.py"
)
spec = importlib.util.spec_from_file_location("benchmark_star_query", SCRIPT_PATH)
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


def test_the_benchmark_library_saves_settings_inside_its_own_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stand-in for the user settings file is unchanged after the build."""
    stand_in = tmp_path / "users_settings" / "astrometrics.config.toml"
    stand_in.parent.mkdir()
    stand_in.write_text('["Image Library"]\npath = ""\n', encoding="utf-8")
    monkeypatch.setenv("ASTROMETRICS_CONFIG_PATH", str(stand_in))
    monkeypatch.setenv("ASTROMETRICS_CONFIG", str(stand_in))
    library_folder = tmp_path / "library"
    library_folder.mkdir()

    benchmark.make_configuration(library_folder)

    assert stand_in.read_text(encoding="utf-8") == '["Image Library"]\npath = ""\n'
