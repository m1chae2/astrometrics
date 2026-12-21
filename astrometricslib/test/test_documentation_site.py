"""Purpose: Keep the documentation site's navigation simple and consistent.

Description: The Sphinx site under ``documentation/`` is organized into
navigation groups: introduction, astronomy basics, pipelines, observatory,
desktop user guide, tutorials and Python libraries. The root page holds one
captioned toctree per group, so the left navigation panel lists every page
under its group heading. These tests check, from the source files alone:

- the root page's toctree captions are exactly the navigation groups;
- every page of the site is in exactly one toctree, so it has one place in the
  navigation, except pages marked ``:orphan:`` and generated API pages;
- no toctree entry carries its own label, so the navigation always shows each
  page's own title;
- every link and anchor in ``llms.txt``, the topic map for AI agents at the
  repository root, resolves, and the map covers the site's key pages;
- every link to an OpenStax textbook (*Astronomy 2e*, *Introductory
  Statistics 2e*, *Principles of Data Science*, *University Physics Volume
  3*, *Introduction to Python Programming*) names a real section of that
  book by its exact number and title;
- each diagram page shows its diagram after the opening paragraph and before
  the first section, every SVG under ``documentation/_static/diagrams/`` is
  used by a page and renders, the steps of a pipeline diagram match the page's
  ``## Process`` list, the overview's arrows between pipelines match the
  "another pipeline" boxes of the pipeline diagrams, and diagram text has no
  code names (documentation conventions §7).
"""

import re
from collections import Counter
from pathlib import Path

from lxml import etree

from astrometricslib.test.test_documentation_style import _anchors

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "documentation"
NAV_GROUPS = (
    "Introduction",
    "Astronomy basics",
    "Pipelines",
    "Observatory",
    "Desktop user guide",
    "Tutorials",
    "Python libraries",
)
TOCTREE_CAPTION = re.compile(r"^\.\. toctree::\n(?:[ \t]+:[a-z]+:.*\n)*?[ \t]+:caption: (.+)$", re.MULTILINE)
# Pages the Sphinx build writes. The site has none at present. They
# are absent from a fresh checkout, so a toctree entry for one is not an error.
GENERATED_PAGES: tuple[str, ...] = ()
# Folders Sphinx does not build into the website, plus the API pages
# sphinx-automodapi generates and links itself.
SKIPPED = ("_build/", "_pdf/", "api/generated/", ".venv/")
SUFFIXES = (".md", ".rst", ".ipynb")
RST_TOCTREE = re.compile(r"^\.\. toctree::\n((?:[ \t]+.*\n|\n)*)", re.MULTILINE)
MYST_TOCTREE = re.compile(r"^```\{toctree\}\n(.*?)^```", re.MULTILINE | re.DOTALL)
LLMS_TXT = REPO_ROOT / "llms.txt"
LLMS_LINK = re.compile(r"\]\(([^)]+)\)")
LLMS_PATH = re.compile(
    r"(?<![\w/.])((?:astrometricslib|wayfindinglib|documentation|backend|ui|electron)/[\w./-]*)"
)
LLMS_REQUIRED = (
    "documentation/Glossary.md",
    "documentation/introduction/overview.md",
    "documentation/Installation.md",
    "documentation/api/using_the_libraries.md",
)


def _docname(path: Path) -> str:
    """Return a source file's Sphinx document name.

    Parameters
    ----------
    path : `pathlib.Path`
        A source file under ``documentation/``.

    Returns
    -------
    name : `str`
        The path relative to the source folder, without its suffix.
    """
    return path.relative_to(SOURCE).with_suffix("").as_posix()


def _pages() -> list[Path]:
    """List the source files Sphinx builds into pages.

    Returns
    -------
    paths : `list` [`pathlib.Path`]
        Every Markdown, reStructuredText and notebook file, except skipped
        folders and READMEs.
    """
    pages = []
    for path in sorted(SOURCE.rglob("*")):
        relative = path.relative_to(SOURCE).as_posix()
        if path.suffix not in SUFFIXES or path.name == "README.md" or relative.startswith(SKIPPED):
            continue
        if ".ipynb_checkpoints" in path.parts:
            continue
        pages.append(path)
    return pages


def _source_of(docname: str) -> Path | None:
    """Find the source file of a document name.

    Parameters
    ----------
    docname : `str`
        A Sphinx document name, such as ``api/index``.

    Returns
    -------
    path : `pathlib.Path` or `None`
        The source file, or `None` when none exists.
    """
    for suffix in SUFFIXES:
        candidate = SOURCE / f"{docname}{suffix}"
        if candidate.exists():
            return candidate
    return None


def _toctree_entries(path: Path) -> list[tuple[str, str]]:
    """Read the toctree entries of one page.

    Parameters
    ----------
    path : `pathlib.Path`
        A ``.md`` or ``.rst`` page.

    Returns
    -------
    entries : `list` [`tuple` [`str`, `str`]]
        Each entry as written, and the document name it points to.
    """
    text = path.read_text(encoding="utf-8")
    blocks = [match.group(1) for match in RST_TOCTREE.finditer(text)]
    blocks += [match.group(1) for match in MYST_TOCTREE.finditer(text)]
    entries = []
    for block in blocks:
        for raw in block.splitlines():
            entry = raw.strip()
            if not entry or entry.startswith(":"):
                continue
            target = re.sub(r"^.*<(.+)>$", r"\1", entry)
            if target.startswith("/"):
                docname = target.lstrip("/")
            else:
                docname = (path.parent / target).resolve().relative_to(SOURCE.resolve()).as_posix()
            entries.append((entry, re.sub(r"\.(md|rst|ipynb)$", "", docname)))
    return entries


def _is_orphan(path: Path) -> bool:
    """Say whether a page is marked as outside the navigation.

    Parameters
    ----------
    path : `pathlib.Path`
        A page.

    Returns
    -------
    orphan : `bool`
        True when the page starts with the ``:orphan:`` field.
    """
    if path.suffix == ".ipynb":
        return False
    return path.read_text(encoding="utf-8").lstrip().startswith((":orphan:", "---\norphan: true"))


def test_root_groups_the_navigation() -> None:
    """The root page holds one captioned toctree per group, in order."""
    captions = TOCTREE_CAPTION.findall((SOURCE / "index.rst").read_text(encoding="utf-8"))
    assert captions == list(NAV_GROUPS), (
        f"index.rst should hold captioned toctrees {NAV_GROUPS}, found {captions}. "
        "Add a page to the toctree of its group."
    )


def test_every_page_has_one_place_in_the_navigation() -> None:
    """Each page is in exactly one toctree, unless it is an orphan."""
    counts = Counter(
        docname for page in _pages() if page.suffix != ".ipynb" for _, docname in _toctree_entries(page)
    )
    problems = []
    for page in _pages():
        name = _docname(page)
        if name == "index" or _is_orphan(page):
            continue
        if counts[name] != 1:
            problems.append(f"{name}: in {counts[name]} toctrees")
    missing = sorted(name for name in counts if _source_of(name) is None and name not in GENERATED_PAGES)
    assert not problems and not missing, (
        "Each page belongs in exactly one section's toctree (mark a page ':orphan:' only when it is "
        f"reached by links alone). Problems: {problems}. Toctree entries with no page: {missing}"
    )


def test_toctree_entries_carry_no_labels() -> None:
    """The navigation shows each page's own title, never a second name."""
    labelled = [
        f"{_docname(page)}: {entry}"
        for page in _pages()
        if page.suffix != ".ipynb"
        for entry, _ in _toctree_entries(page)
        if "<" in entry
    ]
    assert not labelled, (
        "Write toctree entries as bare paths; change the page's own title instead of labeling "
        f"the entry: {labelled}"
    )


def test_llms_txt_links_resolve() -> None:
    """Every link, anchor and code path in ``llms.txt`` exists."""
    text = LLMS_TXT.read_text(encoding="utf-8")
    problems = []
    for target in LLMS_LINK.findall(text):
        file_part, _, anchor = target.partition("#")
        destination = REPO_ROOT / file_part
        if not destination.exists():
            problems.append(f"missing file {file_part}")
        elif anchor and anchor not in _anchors(destination):
            problems.append(f"no anchor #{anchor} in {file_part}")
    for path in LLMS_PATH.findall(text):
        generated = any(path.rstrip(".,") == f"documentation/{name}.md" for name in GENERATED_PAGES)
        if not generated and not (REPO_ROOT / path.rstrip(".,")).exists():
            problems.append(f"missing path {path}")
    assert not problems, f"Fix llms.txt so it matches the repository: {problems}"


def test_llms_txt_covers_the_key_pages() -> None:
    """``llms.txt`` keeps the llmstxt.org layout and links the key pages."""
    text = LLMS_TXT.read_text(encoding="utf-8")
    assert text.startswith("# Astrometrics\n\n> "), "llms.txt starts with an H1 title, then a summary quote"
    linked = {target.partition("#")[0] for target in LLMS_LINK.findall(text)}
    missing = [path for path in LLMS_REQUIRED if path not in linked]
    assert not missing, f"llms.txt should link {missing}"


BOOK_SECTION_FOLDER = REPO_ROOT / "build" / "documentation"
# Each book: the italic name written in the link text, the slug in the web
# address, and the file that lists its sections.
TEXTBOOKS = (
    ("Astronomy 2e", "astronomy-2e", "astronomy2e_sections.tsv"),
    ("Introductory Statistics 2e", "introductory-statistics-2e", "introductory_statistics_2e_sections.tsv"),
    ("Principles of Data Science", "principles-data-science", "principles_of_data_science_sections.tsv"),
    (
        "University Physics Volume 3",
        "university-physics-volume-3",
        "university_physics_volume_3_sections.tsv",
    ),
    (
        "Introduction to Python Programming",
        "introduction-python-programming",
        "introduction_to_python_programming_sections.tsv",
    ),
)


def _read_sections(section_file: str) -> dict[str, str]:
    """Read a book's section file into a slug-to-title map.

    Parameters
    ----------
    section_file : `str`
        File name under ``build/documentation/``. Comment lines start with
        ``#``; each other line is the slug, a tab, then the number and title.

    Returns
    -------
    sections : `dict` [`str`, `str`]
        Section slug to its number and title.
    """
    sections = {}
    for line in (BOOK_SECTION_FOLDER / section_file).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            slug, title = line.split("\t")
            sections[slug] = title
    return sections


def test_textbook_section_files_parse() -> None:
    """Each section file holds comment lines and slug-tab-title lines only."""
    for name, _, section_file in TEXTBOOKS:
        lines = (BOOK_SECTION_FOLDER / section_file).read_text(encoding="utf-8").splitlines()
        rows = [line for line in lines if line and not line.startswith("#")]
        assert lines[0].startswith("#"), f"{section_file} starts with a comment line"
        assert rows, f"{section_file} lists no sections of {name}"
        for row in rows:
            fields = row.split("\t")
            assert len(fields) == 2, f"{section_file}: {row!r} is not 'slug<TAB>title'"
            assert re.fullmatch(r"[a-z0-9-]+", fields[0]), f"{section_file}: bad slug {fields[0]!r}"
            assert fields[1].strip() == fields[1] and fields[1], f"{section_file}: bad title {fields[1]!r}"
        assert len(_read_sections(section_file)) == len(rows), f"{section_file} repeats a slug"


def test_textbook_links_name_real_sections() -> None:
    """Each OpenStax textbook link names a real section by its exact title.

    The link text gives the book, then the section number and title, so a
    reader can also find the section in a printed or downloaded copy of the
    book (documentation conventions §6.5). Any link to a book's pages without
    that text fails.
    """
    problems = []
    for name, book_slug, section_file in TEXTBOOKS:
        sections = _read_sections(section_file)
        link = re.compile(
            rf"\[\*{re.escape(name)}\*, ([^\]]+)\]\(https://openstax\.org/books/{book_slug}/pages/([a-z0-9-]+)\)"
        )
        any_url = re.compile(rf"openstax\.org/books/{book_slug}/pages/([a-z0-9-]+)")
        for page in _pages():
            text = page.read_text(encoding="utf-8")
            where = page.relative_to(REPO_ROOT)
            named = {slug for _, slug in link.findall(text)}
            for title, slug in link.findall(text):
                if sections.get(slug) != title:
                    problems.append(f"{where}: {slug!r} is {sections.get(slug)!r}, not {title!r}")
            for slug in set(any_url.findall(text)) - named:
                problems.append(f"{where}: link to {slug!r} lacks the '*{name}*, <number and title>' text")
    assert not problems, f"Fix these textbook links: {problems}"


DIAGRAM_FOLDER = SOURCE / "_static" / "diagrams"
PIPELINE_PAGES = ("stacking", "astrometry", "photometry", "spectroscopy", "asteroid_detection")
# The pages that show a diagram: the overview and one for each pipeline.
DIAGRAM_PAGES = (
    "introduction/overview",
    *(f"pipelines/{name}" for name in PIPELINE_PAGES),
)
FIGURE_DIRECTIVE = re.compile(r"^:::\{figure\} (\S+)$", re.MULTILINE)
# Tool and product names spelled with an inner capital that are not code.
SPELLED_NAMES = {"GraXpert", "StellarMate", "SciPy", "PHD2", "VS", "Code", "JupyterLab"}
CODE_NAME = re.compile(r"_|\(\)|`|\.(?:py|json|yaml|toml|sqlite)\b|\b[a-z]+[A-Z]\w*|\b[A-Z][a-z]+[A-Z]\w*")


def _svg_root(path: Path) -> etree._Element:
    """Parse a diagram file.

    Parameters
    ----------
    path : `pathlib.Path`
        An SVG file.

    Returns
    -------
    root : `xml.etree.etree._Element`
        The ``svg`` element, with the namespace removed from every tag so
        callers can search by plain tag name.
    """
    root = etree.parse(path, etree.XMLParser(resolve_entities=False)).getroot()
    for element in root.iter("*"):
        element.tag = element.tag.rsplit("}", 1)[-1]
    return root


def _figure_of(docname: str) -> Path:
    """Find the diagram file a page shows.

    Parameters
    ----------
    docname : `str`
        A Sphinx document name, such as ``pipelines/stacking``.

    Returns
    -------
    path : `pathlib.Path`
        The file named by the page's first ``figure`` directive.
    """
    page = SOURCE / f"{docname}.md"
    match = FIGURE_DIRECTIVE.search(page.read_text(encoding="utf-8"))
    assert match, f"{docname} has no figure directive"
    return (page.parent / match.group(1)).resolve()


def _process_steps(docname: str) -> list[tuple[str, str]]:
    """Read the numbered steps of a pipeline page's ``## Process`` list.

    Parameters
    ----------
    docname : `str`
        A pipeline page's document name.

    Returns
    -------
    steps : `list` [`tuple` [`str`, `str`]]
        Each step's number and its bold lead-in without the final period.
    """
    text = (SOURCE / f"{docname}.md").read_text(encoding="utf-8")
    section = re.search(r"^## Process\n(.*?)(?=^## )", text, re.MULTILINE | re.DOTALL)
    assert section, f"{docname} has no ## Process section"
    return re.findall(r"^(\d+)\. \*\*(.+?)\.\*\*", section.group(1), re.MULTILINE)


def test_diagram_follows_the_opening_paragraph() -> None:
    """A diagram follows the opening and precedes the first section."""
    for docname in DIAGRAM_PAGES:
        text = (SOURCE / f"{docname}.md").read_text(encoding="utf-8")
        match = FIGURE_DIRECTIVE.search(text)
        assert match, f"{docname} shows no diagram"
        first_section = re.search(r"^## ", text, re.MULTILINE)
        assert first_section and match.start() < first_section.start(), (
            f"{docname}: diagram is not before the first section"
        )
        opening = text[: match.start()].split("\n", 1)[1].strip()
        assert opening and ":::" not in opening and not opening.startswith("#"), (
            f"{docname}: no opening paragraph before the diagram"
        )
        assert _figure_of(docname).is_file(), f"{docname}: the diagram file is missing"
        caption = text[match.end() :].split(":::", 1)[0].strip().splitlines()[-1]
        assert not caption.startswith(":"), f"{docname}: the diagram has no caption"
        assert ":alt:" in text[match.end() : match.end() + 600], f"{docname}: the diagram has no alt text"


def test_every_diagram_is_used_and_renders() -> None:
    """Each SVG is valid, sized and shown by a page."""
    pages_text = "\n".join(page.read_text(encoding="utf-8") for page in _pages())
    files = sorted(DIAGRAM_FOLDER.glob("*.svg"))
    assert len(files) == len(DIAGRAM_PAGES), (
        f"expected one SVG per diagram page, found {[f.name for f in files]}"
    )
    for path in files:
        root = _svg_root(path)
        assert root.tag == "svg" and root.get("viewBox"), f"{path.name} is not an SVG with a viewBox"
        assert f"diagrams/{path.name}" in pages_text, f"{path.name} is not used by any page"


def test_diagram_steps_match_the_page() -> None:
    """A diagram's steps and branches appear on the page in the same order."""
    for docname in DIAGRAM_PAGES:
        if not docname.startswith("pipelines/"):
            continue
        root = _svg_root(_figure_of(docname))
        steps = [(g.get("data-step"), g.get("data-name")) for g in root.iter("g") if g.get("class") == "step"]
        assert steps, f"{docname}: the diagram has no steps"
        numbered = [(number, name) for number, name in steps if number.isdigit()]
        assert numbered == _process_steps(docname), f"{docname}: diagram steps differ from the Process list"
        page = (SOURCE / f"{docname}.md").read_text(encoding="utf-8")
        for label, name in steps:
            if not label.isdigit():
                assert f"**{label}. {name}.**" in page, f"{docname}: no lead-in for branch {label}"


def test_overview_arrows_match_pipeline_diagrams() -> None:
    """The overview's pipeline arrows equal each diagram's upstream boxes."""
    overview = _svg_root(_figure_of("introduction/overview"))
    flows = [(g.get("data-from"), g.get("data-to")) for g in overview.iter("g") if g.get("class") == "flow"]
    drawn = {g.get("data-page") for g in overview.iter("g") if g.get("class") == "pipeline"}
    assert drawn == set(PIPELINE_PAGES), f"the overview draws {sorted(drawn)}"
    for source, target in flows:
        assert source in drawn and target in drawn, (
            f"overview arrow {source} -> {target} names an unknown pipeline"
        )
    for docname in DIAGRAM_PAGES:
        if not docname.startswith("pipelines/"):
            continue
        name = docname.split("/")[1]
        root = _svg_root(_figure_of(docname))
        upstream = {g.get("data-page") for g in root.iter("g") if g.get("class") == "pipeline"}
        assert upstream == {source for source, target in flows if target == name}, (
            f"{name}: upstream boxes differ from the overview arrows"
        )


def test_diagram_text_has_no_code_names() -> None:
    """Diagram text uses reader words, with no code names."""
    problems = []
    for path in sorted(DIAGRAM_FOLDER.glob("*.svg")):
        for element in _svg_root(path).iter("*"):
            if element.tag in ("text", "title") and element.text:
                for word in element.text.split():
                    if CODE_NAME.search(word) and word.strip(",.;:") not in SPELLED_NAMES:
                        problems.append(f"{path.name}: {word!r}")
    assert not problems, f"Diagram text with code names: {problems}"
