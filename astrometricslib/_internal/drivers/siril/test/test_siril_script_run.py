"""Purpose: Tests that a Siril which never started is told as such.

Description: Siril can run inside Flatpak. When Flatpak itself cannot start
it, the command ends with an error code and no output of Siril, which looked
like a script that found nothing.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib._internal.drivers.siril.core import script_run

NOT_STARTED = (
    'F: Not sharing "/usr/local/lib" with sandbox: Path "/usr" is reserved by Flatpak\n'
    "bwrap: Can't find source path /run/user/1000/doc/by-app/org.siril.Siril: No such file or directory\n"
)


def _run(monkeypatch: pytest.MonkeyPatch, folder: Path, **completed: object) -> bool:
    """Run a script whose program ends as given.

    Returns
    -------
    succeeded : `bool`
        What `run_siril_script` answers.
    """
    monkeypatch.setattr(script_run, "prepare_private_settings", lambda _command: None)
    monkeypatch.setattr(script_run, "run_registered", lambda *_arguments: SimpleNamespace(**completed))
    return script_run.run_siril_script(str(folder), ["close"], "siril-cli", wait_for_slot=False)


def test_a_siril_that_flatpak_could_not_start_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The error holds Flatpak's own words."""
    with pytest.raises(OSError, match=r"by-app/org\.siril\.Siril"):
        _run(monkeypatch, tmp_path, returncode=1, stdout="", stderr=NOT_STARTED)


def test_a_siril_that_ran_and_failed_is_an_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Flatpak's remarks alone do not mean that Siril did not start."""
    said = "log: Plate solving failed: no match\n"
    assert not _run(monkeypatch, tmp_path, returncode=1, stdout=said, stderr=NOT_STARTED[:80])
    assert script_run.last_siril_output() == said
