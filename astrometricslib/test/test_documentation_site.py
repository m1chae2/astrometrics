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
  book by its exact number and title.
"""

import re
from collections import Counter
from pathlib import Path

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
