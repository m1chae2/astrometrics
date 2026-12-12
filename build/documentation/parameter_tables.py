"""Purpose: Write the developer page that lists every tuned parameter.

Description: Each tuned value in ``astrometricslib`` and ``wayfindinglib`` is a
``TunedParameter`` declaration. It carries its name, default, unit,
description and an evidence status (Measured, Partly measured or Design
estimate) with the targets it was measured on. This Sphinx extension reads the
declarations when the build starts and writes ``documentation/developers/
parameters.md``, one section per first segment of the parameter name and one
table per section. The page is generated, so it is not tracked in git.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from sphinx.application import Sphinx

from astrometricslib.parameters import TunedParameter, collect_parameters

LIBRARIES = ("astrometricslib", "wayfindinglib")
PAGE = Path(__file__).resolve().parents[2] / "documentation" / "developers" / "parameters.md"
COLUMNS = ("Name", "Default", "Unit", "Description", "Status", "Measured on")
INTRO = (
    "Each value below is declared in the code. Status tells how well a value was checked on real data: "
    "Measured, Partly measured or Design estimate."
)


def _cell(value: object) -> str:
    """Format a table cell, escaping pipes and line breaks.

    Parameters
    ----------
    value : `object`
        The value to show.

    Returns
    -------
    text : `str`
        A single line of Markdown that does not break the table.
    """
    text = " ".join(str(value).split())
    return text.replace("|", "\\|")


def _row(parameter: TunedParameter) -> str:
    """Build the table row of one parameter.

    Parameters
    ----------
    parameter : `TunedParameter`
        A declaration.

    Returns
    -------
    row : `str`
        The Markdown table row.
    """
    cells = (
        f"`{_cell(parameter.name)}`",
        f"`{_cell(parameter.default)}`",
        _cell(parameter.unit),
        _cell(parameter.description),
        _cell(parameter.status.value),
        _cell(", ".join(parameter.measured_on)),
    )
    return "| " + " | ".join(cells) + " |"


def render_page(parameters: list[TunedParameter]) -> str:
    """Render the whole page.

    Parameters
    ----------
    parameters : `list` [`TunedParameter`]
        Every declaration of both libraries.

    Returns
    -------
    text : `str`
        The Markdown of the Parameters page.
    """
    sections: dict[str, list[TunedParameter]] = defaultdict(list)
    for parameter in parameters:
        sections[parameter.name.split(".")[0]].append(parameter)
    lines = ["# Parameters", "", INTRO, ""]
    for section in sorted(sections):
        lines += [f"## {section}", "", "| " + " | ".join(COLUMNS) + " |", "|" + " --- |" * len(COLUMNS)]
        lines += [_row(parameter) for parameter in sorted(sections[section], key=lambda item: item.name)]
        lines.append("")
    return "\n".join(lines)


def write_parameters_page(app: Sphinx) -> None:
    """Write ``developers/parameters.md`` from the code's declarations.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.
    """
    parameters = [parameter for library in LIBRARIES for parameter in collect_parameters(library).all()]
    text = render_page(parameters)
    if not PAGE.exists() or PAGE.read_text(encoding="utf-8") != text:
        PAGE.write_text(text, encoding="utf-8")


def setup(app: Sphinx) -> dict[str, bool]:
    """Register the extension.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.

    Returns
    -------
    metadata : `dict` [`str`, `bool`]
        Sphinx extension metadata.
    """
    app.connect("builder-inited", write_parameters_page)
    return {"parallel_read_safe": True, "parallel_write_safe": True}
