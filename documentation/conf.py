"""Sphinx documentation configuration file for Astrometrics.

Includes PyData Sphinx Theme, numpydoc, sphinx-automodapi,
MyST-NB notebook execution, and InterSphinx mappings to
Astropy, NumPy, SciPy, and Matplotlib. It also sets up the site features a
reader expects on Read the Docs: an "Edit on GitHub" button, the date each page
last changed, a sitemap and a 404 page.
"""

import os
import re
import sys
import tomllib
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as installed_version
from pathlib import Path

from docutils import nodes
from sphinx import addnodes
from sphinx.application import Sphinx
from sphinx.transforms.post_transforms import SphinxPostTransform
from sphinx.writers.latex import LaTeXTranslator

# Insert root project path into sys.path to enable Sphinx autodoc reflection
sys.path.insert(0, os.path.abspath(".."))
sys.path.insert(0, os.path.abspath("../build/documentation"))

# Project information
# The version and author come from pyproject.toml, so each is written once.
_PYPROJECT_PATH = Path(__file__).resolve().parent.parent / "pyproject.toml"
_PYPROJECT = tomllib.loads(_PYPROJECT_PATH.read_text(encoding="utf-8"))["project"]

project = "Astrometrics"
author = _PYPROJECT["authors"][0]["name"]
copyright = f"2022-2026, {author}"
try:
    # The installed version. Read the Docs and CI install the package first.
    release = installed_version("astrometrics")
except PackageNotFoundError:
    release = _PYPROJECT["version"]
# The short X.Y version.
version = ".".join(release.split(".")[:2])

# Sphinx extension module names
extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.napoleon",
    "sphinx.ext.intersphinx",
    "sphinx.ext.viewcode",
    "sphinx.ext.mathjax",
    "svg_pdf_converter",
    "sphinx_automodapi.automodapi",
    "sphinx_automodapi.smart_resolver",
    "numpydoc",
    "myst_nb",
    "sphinx_copybutton",
    "sphinx_design",
    "sphinx_rtd_dark_mode",
    "sphinxcontrib.mermaid",
    "sphinx_sitemap",
    "notfound.extension",
    "sphinx_last_updated_by_git",
    "ui_autodoc",
    "tutorial_indexer",
    "library_result_fields",
]


# Source suffix options
source_suffix = {
    ".rst": "restructuredtext",
    ".md": "myst-nb",
    ".ipynb": "myst-nb",
}

# Template and static paths
templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store", "README.md", ".venv"]

# PDF downloads: one PDF for each navigation group of index.rst. A build
# with ASTROMETRICS_PDF_BUILD=1 (build/linux/build_pdfs.sh) writes a root
# page for each group into _pdf/ and builds them with the LaTeX builder.
# Other builds leave _pdf/ out.
_DOCS_DIR = Path(__file__).resolve().parent
_PDF_DIR = _DOCS_DIR / "_pdf"


def _navigation_groups() -> list[tuple[str, list[str]]]:
    """Read the captioned toctrees of index.rst.

    Returns
    -------
    list of tuple of (str, list of str)
        The caption and the page names of each group, in page order.
    """
    groups: list[tuple[str, list[str]]] = []
    lines = (_DOCS_DIR / "index.rst").read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines):
        if line.strip() != ".. toctree::":
            continue
        caption = ""
        pages: list[str] = []
        for entry in lines[number + 1 :]:
            if entry and not entry.startswith(" "):
                break
            text = entry.strip()
            if text.startswith(":caption:"):
                caption = text.removeprefix(":caption:").strip()
            elif text and not text.startswith(":"):
                pages.append(text)
        if caption:
            groups.append((caption, pages))
    return groups


def _pdf_slug(caption: str) -> str:
    """Turn a group caption into a file name, for example "python_libraries".

    Parameters
    ----------
    caption : str
        The caption of the group.

    Returns
    -------
    str
        The caption in lowercase, with runs of other characters replaced by
        underscores.
    """
    return re.sub(r"[^a-z0-9]+", "_", caption.lower()).strip("_")


latex_documents = []
if os.environ.get("ASTROMETRICS_PDF_BUILD") == "1":
    _PDF_DIR.mkdir(exist_ok=True)
    for _caption, _pages in _navigation_groups():
        _slug = _pdf_slug(_caption)
        _entries = "\n".join(f"   /{page}" for page in _pages)
        (_PDF_DIR / f"{_slug}.rst").write_text(
            f":orphan:\n\n{_caption}\n{'=' * len(_caption)}\n\n.. toctree::\n   :maxdepth: 2\n\n{_entries}\n",
            encoding="utf-8",
        )
        latex_documents.append((
            f"_pdf/{_slug}",
            f"astrometrics_{_slug}.tex",
            f"Astrometrics: {_caption}",
            # No author name on the title page.
            "",
            "manual",
        ))
else:
    exclude_patterns.append("_pdf")

# XeLaTeX handles the minus sign, Greek letters and symbols such as the warning
# sign, which pdfLaTeX rejects.
# The Glossary is the last page of every section PDF, so each PDF defines
# the terms it uses and its Glossary links stay inside the PDF.
latex_appendices = ["Glossary"]
latex_engine = "xelatex"
latex_show_urls = "no"
# The index uses makeindex, which TeX Live installs by default; xindy is an
# extra package.
latex_use_xindy = False
latex_elements = {
    "papersize": "letterpaper",
    "pointsize": "11pt",
    # On a screen or e-reader, a chapter starts on the next page, with no
    # blank page before it.
    "extraclassoptions": "openany,oneside",
    # The green "In Python" box. The translator below gives it the hint style.
    "sphinxsetup": (
        "div.hint_border-TeXcolor={RGB}{46,139,87},"
        "div.hint_background-TeXcolor={RGB}{231,246,236},"
        "div.hint_title-background-TeXcolor={RGB}{198,236,210},"
    ),
}

html_static_path = ["_static"]
html_css_files = ["custom.css"]
# Prints in light mode, whatever theme the reader chose.
html_js_files = ["print_light.js"]

# Read the Docs theme: a fixed left navigation panel lists every page under
# its section caption (the captioned toctrees in index.rst) and expands the
# current page into its headings.
html_theme = "sphinx_rtd_theme"
html_logo = "_static/logo.png"
html_favicon = "_static/logo.png"
html_title = "Astrometrics documentation"
# "display_github" and the "github_*" values feed the "Edit on GitHub" link.
html_context = {
    "display_github": True,
    "github_user": "m1chae2",
    "github_repo": "astrometrics",
    "github_version": "main",
    "conf_py_path": "/documentation/",
}
# A button at the top right switches between dark and light; the reader's
# choice is kept by the browser. Pages open dark by default.
default_dark_mode = True
html_theme_options = {
    "collapse_navigation": True,
    "navigation_depth": 3,
    "titles_only": False,
    "style_external_links": False,
}

# Each page shows the date of the last commit that changed it
# (sphinx-last-updated-by-git). Read the Docs fetches the full history first.
html_last_updated_fmt = "%Y-%m-%d"
# Generated pages have no history of their own; they are not given a date.
git_untracked_show_sourcelink = False

# The sitemap and the 404 page need the site's address. Read the Docs sets
# READTHEDOCS_CANONICAL_URL for each version it builds.
html_baseurl = os.environ.get("READTHEDOCS_CANONICAL_URL", "https://astrometrics.readthedocs.io/en/latest/")
sitemap_url_scheme = "{link}"

# Intersphinx mapping for external scientific library links. Each project has
# two inventory locations: its website first, then a saved copy in
# documentation/intersphinx_inventories/. When a website is down, Sphinx logs
# a note and uses the saved copy, so the -W build does not fail. Refresh the
# copies with build/documentation/refresh_intersphinx_inventories.sh.
_INVENTORY_DIR = "intersphinx_inventories"
intersphinx_mapping = {
    "python": ("https://docs.python.org/3", (None, f"{_INVENTORY_DIR}/python.inv")),
    "astropy": ("https://docs.astropy.org/en/stable/", (None, f"{_INVENTORY_DIR}/astropy.inv")),
    "numpy": ("https://numpy.org/doc/stable/", (None, f"{_INVENTORY_DIR}/numpy.inv")),
    "scipy": ("https://docs.scipy.org/doc/scipy/", (None, f"{_INVENTORY_DIR}/scipy.inv")),
    "matplotlib": ("https://matplotlib.org/stable/", (None, f"{_INVENTORY_DIR}/matplotlib.inv")),
}

# MyST-NB Execution Configuration
nb_execution_mode = "off"  # Set to auto for live dynamic generation
# Results that a notebook writes as Markdown are read like the pages, so that
# their tables and formulas show.
nb_render_markdown_format = "myst"

# Tutorial notebooks intentionally carry no `kernelspec` metadata. myst-nb then
# cannot pick a Pygments lexer for their code cells and emits a "No source code
# lexer found" warning per cell. myst-nb has no config hook to supply a default
# lexer (see the TODO in myst_nb.core.render._get_nb_source_code_lexer), so the
# warning is suppressed.
suppress_warnings = [
    "myst-nb.lexer",
    # In a shallow clone (one commit, as CI checks out by default) git cannot
    # date each page. The page then shows no date; that is no reason to fail
    # the build. The docs workflow and Read the Docs fetch the full history.
    "git.too_shallow",
]

myst_enable_extensions = [
    "dollarmath",
    "amsmath",
    "colon_fence",
    "html_admonition",
    "fieldlist",
]

# Route ```mermaid fences to sphinxcontrib-mermaid's directive. Without this
# MyST hands them to Pygments as an ordinary code block, and since there is no
# "mermaid" lexer every diagram raises a highlighting warning and renders as
# plain text instead of a diagram.
myst_fence_as_directive = ["mermaid"]

# Generate slug anchors for headings down to level 4. The user guides link to
# their own sections (e.g. "#1-calibration--pre-processing"); without this
# MyST creates no such targets and every in-page link fails to resolve.
myst_heading_anchors = 4

# numpydoc and automodapi configuration
numpydoc_show_class_members = False
numpydoc_attributes_as_param_list = True
automodapi_toctreedirnm = "api/generated"


def _builtin_type_xrefs(app: Sphinx, doctree: nodes.document) -> None:
    """Point the builtin ``type`` in annotations at Python, not a field.

    Constants such as ``DATA_ERRORS`` are annotated
    ``tuple[type[Exception], ...]``. Sphinx looks such a name up with a
    suffix search, which also matches every
    provenance model field named ``type`` and fails the ``-W`` build as
    ambiguous. An exact lookup finds no local ``type``, so intersphinx links it
    to the Python documentation.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.
    doctree : `docutils.nodes.document`
        The document just read.
    """
    for node in doctree.findall(addnodes.pending_xref):
        if node.get("refdomain") == "py" and node.get("reftarget") == "type":
            # The domain searches by suffix whenever the attribute exists, even
            # when it is False, so it is removed rather than cleared.
            node.attributes.pop("refspecific", None)
            node["py:module"] = None
            node["py:class"] = None


def _two_column_table_widths(app: Sphinx, doctree: nodes.document, docname: str) -> None:
    """Give two-column tables a fixed 1:3 column split in the PDFs.

    LaTeX sizes table columns from their content. In the Control and Action
    tables of the user guide, this makes the first column too narrow for
    names such as ``clear('workspace')``. A table whose widths are already
    given is left as it is.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.
    doctree : `docutils.nodes.document`
        The resolved document.
    docname : str
        The name of the document.
    """
    if app.builder.format != "latex":
        return
    for table in doctree.findall(nodes.table):
        if "colwidths-given" in table["classes"]:
            continue
        colspecs = list(table.findall(nodes.colspec))
        if len(colspecs) != 2:
            continue
        colspecs[0]["colwidth"] = 1
        colspecs[1]["colwidth"] = 3
        table["classes"].append("colwidths-given")


class _OtherSectionLinksToWebsite(SphinxPostTransform):
    """Make a PDF's links to other sections point to the website.

    Each section PDF holds only its own pages, and the LaTeX builder prints a
    link to a page outside the PDF as plain text. This step runs before the
    links are resolved and turns such a link into a web link to that page on
    the documentation site (``html_baseurl``), so it can still be followed
    from the PDF. Links inside the PDF are left alone.
    """

    default_priority = 5
    builders = ("latex",)

    def run(self, **kwargs: object) -> None:
        """Replace each link to a page outside this PDF with a web link.

        Parameters
        ----------
        **kwargs : `object`
            Unused; part of the post-transform interface.
        """
        in_this_pdf = self.app.builder.docnames
        python_objects = self.env.get_domain("py").objects
        base = html_baseurl.rstrip("/") + "/"
        for node in list(self.document.findall(addnodes.pending_xref)):
            domain, kind, target = node.get("refdomain"), node.get("reftype"), node.get("reftarget", "")
            anchor = ""
            if (domain, kind) in (("doc", "myst"), ("std", "doc")):
                docname = target.lstrip("/")
                anchor = node.get("reftargetid") or ""
            elif domain == "py" and target in python_objects:
                docname, anchor = python_objects[target].docname, python_objects[target].node_id
            else:
                continue
            if docname in in_this_pdf or docname not in self.env.all_docs:
                continue
            uri = f"{base}{docname}.html" + (f"#{anchor}" if anchor else "")
            node.replace_self(nodes.reference("", "", *node.children, refuri=uri, internal=False))


class _AstrometricsLaTeXTranslator(LaTeXTranslator):
    """LaTeX writer with a color for "In Python" boxes and equation numbers."""

    def visit_math_block(self, node: nodes.Element) -> None:
        r"""Write a displayed equation, keeping a number given with ``\tag``.

        Sphinx puts each equation inside ``split``, where LaTeX allows no
        ``\tag``. An equation that brings its own number is written without
        it.

        Parameters
        ----------
        node : `docutils.nodes.Element`
            The equation being written.

        Raises
        ------
        docutils.nodes.SkipNode
            Raised always, because the equation has no children to write.
        """
        if r"\tag{" not in node.astext():
            super().visit_math_block(node)
        self.body.append(f"\\begin{{equation*}}\n{node.astext().strip()}\n\\end{{equation*}}")
        raise nodes.SkipNode

    def visit_admonition(self, node: nodes.Element) -> None:
        """Open a box, using the hint style for an "In Python" box.

        Parameters
        ----------
        node : `docutils.nodes.Element`
            The admonition being written.
        """
        if "python-call" in node.get("classes", []):
            self.body.append("\n\\begin{sphinxadmonition}{hint}")
            self.no_latex_floats += 1
        else:
            super().visit_admonition(node)


def setup(app: Sphinx) -> None:
    """Register the project's Sphinx event handlers.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.
    """
    app.connect("doctree-read", _builtin_type_xrefs)
    app.connect("doctree-resolved", _two_column_table_widths)
    app.set_translator("latex", _AstrometricsLaTeXTranslator, override=True)
    app.add_post_transform(_OtherSectionLinksToWebsite)
