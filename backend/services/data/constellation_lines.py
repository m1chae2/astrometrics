"""Purpose: The constellation stick figures the Planetarium draws.

Description: Which stars a figure connects is a tradition, not a
measurement, so the lines are a small file next to this one. It is read
once. The end points of each line are already in the file, so no star
catalog is needed.

The lines come from d3-celestial (https://github.com/ofrohn/d3-celestial),
Copyright (c) 2015 Olaf Frohn, BSD-3-Clause license.
"""

import functools
import json
from pathlib import Path
from typing import Any

LINES_PATH = Path(__file__).with_name("constellation_lines.json")
"""The file that holds the lines."""


@functools.cache
def read_constellation_lines() -> list[dict[str, Any]]:
    """Read every line of every constellation.

    Returns
    -------
    lines : `list` [`dict`]
        One entry per line: ``constellation`` (such as ``"Ori"``) and the
        two ends ``ra1``, ``dec1``, ``ra2`` and ``dec2`` in degrees.
    """
    figures = json.loads(LINES_PATH.read_text(encoding="utf-8"))["constellations"]
    return [
        {"constellation": figure["abbreviation"], "ra1": ra1, "dec1": dec1, "ra2": ra2, "dec2": dec2}
        for figure in figures
        for ra1, dec1, ra2, dec2 in figure["segments"]
    ]
