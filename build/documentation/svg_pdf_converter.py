"""Purpose: Sphinx extension that turns SVG figures into PDF for LaTeX.

Description: The diagrams under ``documentation/_static/diagrams/`` are SVG
files. The HTML site shows them as they are, but LaTeX cannot read SVG, so
the PDF build converts each one to PDF with ``rsvg-convert`` (Debian and
Ubuntu package ``librsvg2-bin``; conda package ``librsvg``). A build that
does not need the conversion never runs the tool.
"""

import os
import shutil
import subprocess
from typing import Any, ClassVar

from sphinx.application import Sphinx
from sphinx.errors import ExtensionError
from sphinx.transforms.post_transforms.images import ImageConverter


class SvgToPdfConverter(ImageConverter):
    """Convert an SVG image to PDF with ``rsvg-convert``."""

    conversion_rules: ClassVar[list[tuple[str, str]]] = [("image/svg+xml", "application/pdf")]

    def is_available(self) -> bool:
        """Report whether ``rsvg-convert`` is installed.

        Returns
        -------
        available : `bool`
            `True` when the command is on the search path.
        """
        return shutil.which("rsvg-convert") is not None

    def convert(self, _from: str | os.PathLike[str], _to: str | os.PathLike[str]) -> bool:
        """Write the PDF version of an SVG file.

        Parameters
        ----------
        _from : `str` or `os.PathLike`
            The SVG file.
        _to : `str` or `os.PathLike`
            The PDF file to write.

        Returns
        -------
        converted : `bool`
            `True` when the PDF was written.

        Raises
        ------
        sphinx.errors.ExtensionError
            If ``rsvg-convert`` exits with an error.
        """
        try:
            subprocess.run(
                ["rsvg-convert", "-f", "pdf", "-o", str(_to), str(_from)], capture_output=True, check=True
            )
        except subprocess.CalledProcessError as error:
            raise ExtensionError(f"rsvg-convert failed: {error.stderr!r}") from error
        return True


def setup(app: Sphinx) -> dict[str, Any]:
    """Register the converter.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The Sphinx application.

    Returns
    -------
    metadata : `dict`
        Extension metadata.
    """
    app.add_post_transform(SvgToPdfConverter)
    return {"version": "1.0", "parallel_read_safe": True, "parallel_write_safe": True}
