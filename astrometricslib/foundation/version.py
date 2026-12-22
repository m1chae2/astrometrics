"""Purpose: The version number of the installed libraries.

Description: The version is written down once, in ``pyproject.toml``.
astrometricslib and wayfindinglib are installed together as one package named
``astrometrics``, so both read that same number instead of each keeping a
copy. It is here so that code below the package root can record it.
"""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _distribution_version

__all__ = ["__version__"]

try:
    __version__ = _distribution_version("astrometrics")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0+unknown"
