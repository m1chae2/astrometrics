"""Purpose: Test that the synthetic TPM library can still be seeded.

Description: The seed script writes through the library's private writers,
so a change of what the library checks can break it without any other test
noticing. It is run as `run_tpm.sh` runs it, in a throwaway folder.
"""

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- the script is run for real
import sys
from pathlib import Path

_TPM = Path(__file__).resolve().parents[1]


def test_the_seed_script_fills_a_throwaway_library(tmp_path: Path) -> None:
    """It ends well and says what it wrote."""
    environment = {
        **os.environ,
        "ASTROMETRICS_CONFIG": str(tmp_path / "astrometrics.config.toml"),
        "XDG_DATA_HOME": str(tmp_path / "xdg_data"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg_cache"),
        "XDG_STATE_HOME": str(tmp_path / "xdg_state"),
    }
    # The tests' own settings file, which is read before the one named here.
    environment.pop("ASTROMETRICS_CONFIG_PATH", None)
    environment.pop("TPM_SCALE", None)
    environment.pop("TPM_STACKABLE_TARGET", None)
    for command in (
        [_TPM / "write_sandbox_config.py", tmp_path, "--profile", "offline"],
        [_TPM / "seed_library.py", tmp_path],
    ):
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- the repo's scripts
            [sys.executable, *map(str, command)],
            env=environment,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-2000:]

    assert "Seeded: " in done.stdout
