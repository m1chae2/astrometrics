"""Tests of setup_simulator.ps1 with a pretended WSL, so nothing is installed.

A PowerShell function goes before a program of the same name, so the script
calls the ``wsl.exe`` and ``Start-Process`` written here.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Runs a PowerShell script.")

SCRIPT = Path(__file__).resolve().parents[1] / "setup_simulator.ps1"

POWERSHELL = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command"]

PRETENDED = r"""
$global:HasWsl = {has_wsl}; $global:List = @({distributions}); $global:User = '{user}'
function global:Get-PSDrive {{ [pscustomobject]@{{ Free = {free_gb} * 1GB }} }}
function global:Start-Process {{
    Add-Content $env:CALLS ('ADMIN ' + ($args -join ' ')); {on_admin}
    [pscustomobject]@{{ ExitCode = 0 }}
}}
function global:wsl.exe {{
    $line = $args -join ' '; Add-Content $env:CALLS $line; $global:LASTEXITCODE = 0
    if ($line -eq '--status') {{ if (-not $global:HasWsl) {{ $global:LASTEXITCODE = 50 }} }}
    elseif ($line -like '--list*') {{ $global:List }}
    elseif ($line -like '--install *') {{ $global:List += 'Astrometrics' }}
    elseif ($line -like '*id -un') {{ $global:User }}
    elseif ($line -like '*{fails}*') {{ $global:LASTEXITCODE = 1 }}
}}
& '{script}' {arguments}
"""


def _run(tmp_path: Path, **values: object) -> tuple[int, str, list[str]]:
    """Run the script on a pretended computer.

    Returns
    -------
    code : `int`
        The exit code.
    output : `str`
        What the script wrote.
    calls : `list` [`str`]
        The calls of ``wsl.exe``, and those with administrator rights.
    """
    usual = {
        "has_wsl": "$true",
        "distributions": "'Ubuntu'",
        "user": "root",
        "free_gb": 100,
        "on_admin": "",
        "fails": "nothing-fails",
        "arguments": "",
    }
    text = PRETENDED.format(script=SCRIPT, **(usual | values))
    calls = tmp_path / "calls.txt"
    calls.write_text("", encoding="utf-8")
    environ = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config"), "CALLS": str(calls)}
    done = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            text + "\nexit $LASTEXITCODE",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=environ,
        timeout=60,
    )
    return done.returncode, done.stdout + done.stderr, calls.read_text(encoding="utf-8-sig").splitlines()


def _note(tmp_path: Path) -> str | None:
    """Read which distribution the app is told to use.

    Returns
    -------
    distribution : `str` or `None`
        `None` when the script left no note.
    """
    path = tmp_path / "config" / "astrometrics" / "wsl_simulator.json"
    return json.loads(path.read_text(encoding="utf-8-sig"))["distribution"] if path.exists() else None


def test_it_makes_a_distribution_of_its_own(tmp_path: Path) -> None:
    """The user's Ubuntu is not touched, and nobody has to type a name."""
    code, output, calls = _run(tmp_path)
    assert code == 0, output
    assert _note(tmp_path) == "Astrometrics"
    assert "--install Ubuntu-26.04 --name Astrometrics --no-launch" in calls
    assert "--manage Astrometrics --set-default-user astrometrics" in calls
    assert not [call for call in calls if "--distribution Ubuntu" in call or call.startswith("ADMIN")]
    assert output.count("STEP: ") == 3


def test_a_second_run_keeps_what_is_there(tmp_path: Path) -> None:
    """Also a distribution of the user's own that was named before."""
    values = {"distributions": "'Ubuntu'", "user": "someone"}
    assert _run(tmp_path, arguments="-Distribution Ubuntu", **values)[0] == 0
    code, output, calls = _run(tmp_path, **values)
    assert code == 0, output
    assert _note(tmp_path) == "Ubuntu"
    assert not [call for call in calls if call.startswith(("--install", "--manage"))]


def test_without_wsl_it_asks_for_permission_and_a_restart(tmp_path: Path) -> None:
    """The restart has an exit code of its own."""
    code, output, calls = _run(tmp_path, has_wsl="$false")
    assert code == 3010, output
    assert [call for call in calls if call.startswith("ADMIN")]
    assert _note(tmp_path) is None


def test_it_goes_on_when_wsl_needs_no_restart(tmp_path: Path) -> None:
    """Some computers have the needed parts of Windows already."""
    code, output, _calls = _run(tmp_path, has_wsl="$false", on_admin="$global:HasWsl = $true")
    assert code == 0, output


@pytest.mark.parametrize(
    ("values", "words"),
    [
        ({"has_wsl": "$false", "on_admin": "throw 'The operation was canceled by the user.'"}, "permission"),
        ({"free_gb": 5}, "free space"),
        ({"fails": "setup_wsl_simulator.sh packages"}, "programs failed"),
        ({"fails": "setup_wsl_simulator.sh environment"}, "Setting up Python"),
        ({"arguments": "-Distribution Debian"}, "no distribution called Debian"),
        ({"arguments": "-Distribution Ubuntu"}, "has no user yet"),
    ],
)
def test_a_failure_says_why_and_leaves_no_note(tmp_path: Path, values: dict, words: str) -> None:
    """Without the note the app never starts WSL."""
    code, output, _calls = _run(tmp_path, **values)
    assert code == 1, output
    assert "ERROR: " in output and words in output
    assert _note(tmp_path) is None
