"""Purpose: Tests for the terminal_add_script tool of the backend MCP server.

Description: The tool lets an AI write a new script into the repository's
``scripts`` folder for the person to open in VS Code, and never run it.
These tests point the tool at a temporary folder. They check the saved text
and its header, that an existing name is never replaced (the tool picks a
new name and returns the path), that a bad file name is refused before
anything is written, and that the profile offers the tool and still
withholds the generic RPC call. The description must state the script
convention.
"""

from datetime import date
from pathlib import Path

import pytest

from astrometricslib.exceptions import InvalidArgumentError
from mcp_servers.backend import definition


@pytest.fixture
def scripts_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the tool at a folder that does not exist yet.

    Returns
    -------
    folder : `Path`
        The ``scripts`` folder the tool writes into. The tool creates it.
    """
    folder = tmp_path / "scripts"
    monkeypatch.setattr(definition, "SCRIPTS_DIRECTORY", folder)
    return folder


@pytest.mark.anyio
async def test_a_new_script_is_saved_with_a_header(scripts_directory: Path) -> None:
    """The saved text starts with the AI header and ends with the code."""
    result = await definition.tool_terminal_add_script("plot_it.py", "print(1)\n", "Plots it.\nTwo lines.")
    saved = (scripts_directory / "plot_it.py").read_text(encoding="utf-8")
    assert saved.startswith("# Added by an AI client")
    assert f"# Date added: {date.today().isoformat()}" in saved
    assert "# Description: Plots it.\n# Description: Two lines.\n" in saved
    assert saved.endswith("\n\nprint(1)\n")
    assert result["filename"] == "plot_it.py"
    assert result["path"] == str(scripts_directory / "plot_it.py")
    assert result["renamed"] is False
    assert "VS Code" in result["next_step"]


@pytest.mark.anyio
async def test_a_description_cannot_add_code(scripts_directory: Path) -> None:
    """Every line of the description stays a comment."""
    await definition.tool_terminal_add_script("a.py", "x = 1\n", "ok\nimport os")
    header = (scripts_directory / "a.py").read_text(encoding="utf-8").split("\n\n")[0]
    assert all(line.startswith("#") for line in header.splitlines())


@pytest.mark.anyio
async def test_an_existing_script_is_never_overwritten(scripts_directory: Path) -> None:
    """A taken name gets a number and the old file is kept."""
    scripts_directory.mkdir()
    (scripts_directory / "mine.py").write_text("keep me", encoding="utf-8")

    first = await definition.tool_terminal_add_script("MINE.py", "x = 1\n")
    second = await definition.tool_terminal_add_script("mine.py", "x = 2\n")

    assert (scripts_directory / "mine.py").read_text(encoding="utf-8") == "keep me"
    assert first["filename"] == "MINE_2.py" and first["renamed"] is True
    assert second["filename"] == "mine_3.py"
    assert Path(second["path"]).read_text(encoding="utf-8").endswith("x = 2\n")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad_name",
    ["../x.py", "sub/x.py", "x.txt", "x", ".py", "a b.py", "x.py.py", "/etc/x.py", ".hidden.py", ""],
)
async def test_a_bad_file_name_is_refused_before_a_write(scripts_directory: Path, bad_name: str) -> None:
    """Only a plain ``.py`` name is accepted."""
    with pytest.raises(InvalidArgumentError):
        await definition.tool_terminal_add_script(bad_name, "x = 1\n")
    assert not scripts_directory.exists()


@pytest.mark.anyio
async def test_empty_content_is_refused(scripts_directory: Path) -> None:
    """A blank script is not saved."""
    with pytest.raises(InvalidArgumentError):
        await definition.tool_terminal_add_script("blank.py", "  \n")
    assert not scripts_directory.exists()


def test_the_profile_offers_the_tool_and_withholds_the_generic_rpc_call() -> None:
    """The tool is served; the generic RPC call is not."""
    registry = definition.build_registry()
    registry.apply_profile(definition.MANIFEST_PATH)
    assert "terminal_add_script" in registry.tools
    assert "backend_call_rpc" in registry.withheld


def test_the_description_states_the_script_convention() -> None:
    """The tool tells the AI how to write a script that can be promoted.

    The analysis goes in a function with explicit inputs, the app client only
    in driver lines, and the script starts with its imports.
    """
    description = definition.build_registry().tools["terminal_add_script"]["tool_def"].description
    assert "function with explicit inputs" in description
    assert "driver lines" in description
    assert "# %%" in description
    assert "AstrometricsApp" in description
