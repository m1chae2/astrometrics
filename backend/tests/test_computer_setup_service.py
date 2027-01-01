"""Purpose: Tests of opening a terminal for the telescope computer's setup.

Description: The library's call, the search for a terminal program and the
start of a program are stand-ins, so no window is opened.
"""

from typing import Any

import pytest

from astrometricslib.exceptions import ConfigurationError
from backend.services.observatory.computer_setup_service import ComputerSetupService

COMMAND = "sh /opt/app/telescope_access.sh telescope"
DESKTOP = {"DISPLAY": ":0", "LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/usr/local/lib"}


def _service(
    command: str | None = COMMAND,
    *,
    environ: dict[str, str] | None = None,
    platform: str = "linux",
    programs: tuple[str, ...] = ("xdg-terminal-exec", "gnome-terminal"),
    started: list[tuple[list[str], dict[str, str]]] | None = None,
) -> ComputerSetupService:
    """Make the service with stand-ins.

    Returns
    -------
    service : `ComputerSetupService`
        It opens nothing; what it starts is put in `started`.
    """

    def start(words: list[str], env: dict[str, str], **_kwargs: Any) -> None:
        """Note what would be started."""
        if started is not None:
            started.append((words, env))

    return ComputerSetupService(
        lambda: command,
        environ=DESKTOP if environ is None else environ,
        platform=platform,
        which=lambda name: f"/usr/bin/{name}" if name in programs else None,
        start=start,
    )


def test_a_missing_step_opens_the_desktops_terminal() -> None:
    """With the system's own libraries, not those of the packaged app."""
    started: list[tuple[list[str], dict[str, str]]] = []
    service = _service(started=started)

    assert service.get_setup() == {"command": COMMAND, "can_open_terminal": True}
    service.open_terminal()

    [(words, environment)] = started
    assert words[:3] == ["/usr/bin/xdg-terminal-exec", "sh", "-c"]
    # The window stays open when the command fails, so that you see why.
    assert words[3].startswith(f"{COMMAND} || ") and "read -r" in words[3]
    assert environment["LD_LIBRARY_PATH"] == "/usr/local/lib"


def test_another_terminal_is_given_the_command_its_way() -> None:
    """Each has its own word before the command."""
    started: list[tuple[list[str], dict[str, str]]] = []

    _service(programs=("gnome-terminal",), started=started).open_terminal()

    assert started[0][0][:4] == ["/usr/bin/gnome-terminal", "--", "sh", "-c"]


@pytest.mark.parametrize(
    "kwargs",
    [{"platform": "win32"}, {"environ": {}}, {"programs": ()}],
    ids=["Windows", "no desktop", "no terminal program"],
)
def test_where_no_terminal_can_open_the_command_is_shown(kwargs: dict[str, Any]) -> None:
    """The screen then offers to copy it."""
    service = _service(**kwargs)

    assert service.get_setup() == {"command": COMMAND, "can_open_terminal": False}
    with pytest.raises(ConfigurationError):
        service.open_terminal()


def test_with_nothing_missing_nothing_opens() -> None:
    """The row is hidden."""
    started: list[tuple[list[str], dict[str, str]]] = []
    service = _service(None, started=started)

    assert service.get_setup() == {"command": None, "can_open_terminal": False}
    assert service.open_terminal()["command"] is None
    assert started == []
