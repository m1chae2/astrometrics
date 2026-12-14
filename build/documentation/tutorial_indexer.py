"""Purpose: Sphinx extension that writes the notebook tutorials index.

Description: At the start of each build it finds every notebook under
``documentation/notebooks/`` and writes ``documentation/notebooks/index.md``:
one card per notebook, grouped by library, and a hidden toctree.
"""

import json
import logging
from pathlib import Path
from typing import Any

from sphinx.application import Sphinx

logger = logging.getLogger(__name__)


def generate_tutorials_index(app: Sphinx) -> None:
    """Find the notebooks and write ``notebooks/index.md``.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application; its source folder holds the notebooks.
    """
    doc_dir = Path(app.srcdir)
    notebooks_dir = doc_dir / "notebooks"
    if not notebooks_dir.exists():
        return

    sections = {
        "Astrometrics library tutorials": {
            "user_guide": ("User Guide", []),
        },
        "Wayfinding library tutorials": {
            "planning": ("Observation Planning & Mosaics", []),
            "control": ("Hardware Control & Remote Ingestion", []),
            "execution": ("Session Execution & Automation", []),
        },
    }

    for nb_path in sorted(notebooks_dir.rglob("*.ipynb")):
        rel_path = nb_path.relative_to(doc_dir)
        doc_link = "/" + str(rel_path.with_suffix(""))

        # Parse notebook title and summary from first markdown cell
        title = nb_path.stem.replace("_", " ").title()
        summary = "Executable Jupyter Notebook tutorial."
        try:
            with open(nb_path, encoding="utf-8") as f:
                data = json.load(f)
                for cell in data.get("cells", []):
                    if cell.get("cell_type") == "markdown":
                        lines = cell.get("source", [])
                        if isinstance(lines, str):
                            lines = lines.splitlines()
                        for i, line in enumerate(lines):
                            sline = line.strip()
                            if sline.startswith("# "):
                                title = sline.lstrip("# ").strip()
                                for next_line in lines[i + 1 :]:
                                    next_s = next_line.strip()
                                    if next_s and not next_s.startswith("#") and not next_s.startswith("---"):
                                        summary = next_s
                                        break
                                break
                        break
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            # OSError: the file cannot be read. ValueError: it is not JSON.
            # AttributeError and TypeError: the JSON is not a notebook.
            logger.debug("Failed to parse title/summary from '%s': %s", nb_path, exc)

        parent_name = nb_path.parent.name
        for _group, cats in sections.items():
            if parent_name in cats:
                cats[parent_name][1].append({
                    "title": title,
                    "summary": summary,
                    "link": doc_link,
                })

    # The documentation style puts each paragraph on one line, so the
    # paragraphs are written unwrapped.
    intro_paragraph = (
        "These tutorials are Jupyter notebooks that call the two Python libraries "
        "directly. They cover targets and images, stacking, plate solving, photometry, "
        "spectroscopy, observation planning and telescope control. Each notebook lives "
        "in `documentation/notebooks/`. Open it in VS Code or JupyterLab to run it, or "
        "choose a card below to read it here. This page explains the notebooks of the "
        "Astrometrics library and of the Wayfinding library."
    )

    out = [
        "# Notebook tutorials",
        "",
        intro_paragraph,
        "",
        "---",
        "",
    ]

    for group_title, cats in sections.items():
        out.append(f"## {group_title}")
        out.append("")
        out.append("::::{grid} 1 2 2 2")
        out.append(":gutter: 3")
        out.append("")
        for _cat_key, (_cat_label, items) in cats.items():
            for item in items:
                out.append(f":::{'{grid-item-card}'} {item['title']}")
                out.append(f":link: {item['link']}")
                out.append(":link-type: doc")
                out.append("")
                out.append(item["summary"])
                out.append(":::")
                out.append("")
        out.append("::::")
        out.append("")
        out.append("---")
        out.append("")

    out.extend([
        "## Summary",
        "",
        "- The Astrometrics library notebooks take the M 13 sample data through stacking, plate "
        "solving, photometry and spectroscopy.",
        "- The Wayfinding library notebooks cover night planning and telescope control.",
        "- Each notebook runs in VS Code or JupyterLab.",
        "",
        "## Sections",
        "",
        "- [Using the libraries](../api/using_the_libraries.md)",
        "- [Installation](../Installation.md)",
        "- [Glossary](../Glossary.md)",
        "",
    ])

    out.append("```{toctree}")
    out.append(":maxdepth: 2")
    out.append(":hidden:")
    out.append("")
    for _group_title, cats in sections.items():
        for _cat_key, (_cat_label, items) in cats.items():
            for item in items:
                out.append(item["link"])
    out.append("```")
    out.append("")

    index_path = doc_dir / "notebooks" / "index.md"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


def setup(app: Sphinx) -> dict[str, Any]:
    """Register Sphinx extension hooks.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.

    Returns
    -------
    metadata : `dict`
        Sphinx extension metadata (version and parallel-safety flags).
    """
    app.connect("builder-inited", generate_tutorials_index)
    return {
        "version": "0.1",
        "parallel_read_safe": True,
        "parallel_write_safe": True,
    }
