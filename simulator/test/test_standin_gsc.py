"""Purpose: Check which star catalog searches the stand-in deepens."""

import asyncio
import os
from pathlib import Path

import pytest

from simulator.observatory import STANDIN_GSC_SCRIPT


@pytest.mark.parametrize(("radius", "limit"), [("67.9", "12.50"), ("85.0", "11.00")])
def test_only_the_main_cameras_search_goes_deeper(tmp_path: Path, radius: str, limit: str) -> None:
    """The main camera gets fainter stars; the wider guide field does not."""
    link, real = tmp_path / "link", tmp_path / "real"
    link.mkdir()
    real.mkdir()
    (link / "gsc").symlink_to(STANDIN_GSC_SCRIPT)
    (real / "gsc").write_text('#!/bin/sh\necho "$@"\n', encoding="utf-8")
    (real / "gsc").chmod(0o755)
    search = ["-c", "10.000000", "-20.000000", "-r", radius, "-m", "0", "11.00", "-n", "3000"]
    path = os.pathsep.join([str(link), str(real), "/usr/bin", "/bin"])

    async def run() -> str:
        """Run the stand-in and give what the stand-in catalog printed.

        Returns
        -------
        output : `str`
            The words it got.
        """
        process = await asyncio.create_subprocess_exec(
            str(link / "gsc"), *search, env={"PATH": path}, stdout=asyncio.subprocess.PIPE
        )
        output, _ = await asyncio.wait_for(process.communicate(), timeout=10)
        return output.decode()

    assert asyncio.run(run()).split() == [*search[:7], limit, *search[8:]]
