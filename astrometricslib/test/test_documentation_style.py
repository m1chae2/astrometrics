"""Purpose: Enforce the layout and linking rules of the library documentation.

Description: ``.claude/skills/documentation-style/CONVENTIONS.md`` sets how the
library's documents are laid out and linked. These tests check the rules a
script can check exactly:

- every README under ``astrometricslib/`` carries the glossary line and ends
  with the pointer to the code;
- pipeline and stage READMEs have their required sections, in order;
- no document uses a status word other than the three defined labels;
- every relative link and anchor in the documentation resolves;
- each shared agent skill has the same files under ``.claude`` and ``.agent``.

Prose style (spelling, terms, units, sentence length) is checked by Vale and
Markdown mechanics by markdownlint; see ``build/documentation/lint_docs.sh``.
"""

import re
import unicodedata
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
LIBRARY = REPO_ROOT / "astrometricslib"
# Written by the Sphinx build (build/documentation/parameter_tables.py), so a
# link to it is valid before the build has run.
GENERATED_PAGES = (REPO_ROOT / "documentation" / "developers" / "parameters.md",)

GLOSSARY_SENTENCE = "This document also defines each term the first time it appears."
CODE_POINTER = "For exact behavior, read the code."
PIPELINES = ("stacking", "astrometry", "photometry", "spectroscopy", "asteroid_detection")
STAGES = ("pre_processing", "processing", "post_processing")
PIPELINE_SECTIONS = (
    "Terms used here",
    "What the pipeline does, in order",
    "Settings",
    "Quality outputs",
    "Where each piece lives",
    "Limits",
    "Scope",
)
STAGE_SECTIONS = ("What this stage does, in order", "Settings", "Quality metrics", "Files")
NON_STANDARD_LABELS = re.compile(
    r"\b(?:designed value|design value|designed limit|designed, not measured)\b",
    re.IGNORECASE,
)
MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")


def _readmes() -> list[Path]:
    """List every README under the library package.

    Returns
    -------
    paths : `list` [`pathlib.Path`]
        The README files, sorted.
    """
    return sorted(LIBRARY.rglob("README.md"))


def _headings(text: str, level: int) -> list[str]:
    """Return the headings of one level, in document order.

    Parameters
    ----------
    text : `str`
        A Markdown document.
    level : `int`
        The number of ``#`` characters (2 for ``##``).

    Returns
    -------
    headings : `list` [`str`]
        The heading texts, stripped.
    """
    outside_code = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    return [
        match.group(1).strip() for match in re.finditer(rf"^{'#' * level} (.+)$", outside_code, re.MULTILINE)
    ]


def _slug(heading: str) -> str:
    """Turn a heading into its anchor, as GitHub and MyST do.

    Parameters
    ----------
    heading : `str`
        Heading text.

    Returns
    -------
    anchor : `str`
        Lowercase, with punctuation removed and spaces turned into hyphens.
    """
    text = re.sub(r"`([^`]*)`", r"\1", heading).strip().lower()
    kept = []
    for char in text:
        category = unicodedata.category(char)
        if char in " -_" or category[0] in "LN":
            kept.append(char)
    return "".join(kept).replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    """Collect the anchors a Markdown file offers.

    Parameters
    ----------
    path : `pathlib.Path`
        A Markdown file.

    Returns
    -------
    anchors : `set` [`str`]
        Heading slugs and explicit ``<a id="...">`` anchors.
    """
    text = path.read_text(encoding="utf-8")
    outside_code = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    anchors = {_slug(match.group(1)) for match in re.finditer(r"^#{1,6} (.+)$", outside_code, re.MULTILINE)}
    anchors.update(re.findall(r'<a id="([^"]+)"', text))
    return anchors


def _documentation_files() -> list[Path]:
    """List the Markdown documents whose links are checked.

    Returns
    -------
    paths : `list` [`pathlib.Path`]
        The library READMEs and every Markdown page under ``documentation/``
        except build output and generated API pages.
    """
    docs = REPO_ROOT / "documentation"
    files = set(_readmes())
    files.update(
        path for path in docs.rglob("*.md") if "_build" not in path.parts and "generated" not in path.parts
    )
    return sorted(files)


@pytest.mark.parametrize("path", _readmes(), ids=lambda path: str(path.relative_to(LIBRARY)))
def test_readme_has_glossary_line_and_code_pointer(path: Path) -> None:
    """Every library README links the glossary and points back to the code."""
    text = path.read_text(encoding="utf-8")
    assert "Glossary.md" in text and GLOSSARY_SENTENCE in text, (
        f"{path.relative_to(REPO_ROOT)} lacks the glossary line (documentation conventions §6.5)"
    )
    last_line = text.rstrip().splitlines()[-1].strip()
    assert last_line == CODE_POINTER, (
        f"{path.relative_to(REPO_ROOT)} must end with {CODE_POINTER!r}, not {last_line!r}"
    )


@pytest.mark.parametrize("pipeline", PIPELINES)
def test_pipeline_readme_has_required_sections_in_order(pipeline: str) -> None:
    """A pipeline README follows the layout in the conventions, §3.1."""
    path = LIBRARY / "pipelines" / pipeline / "README.md"
    headings = _headings(path.read_text(encoding="utf-8"), 2)
    positions = [headings.index(section) if section in headings else -1 for section in PIPELINE_SECTIONS]
    missing = [
        section for section, position in zip(PIPELINE_SECTIONS, positions, strict=True) if position < 0
    ]
    assert not missing, f"{path.relative_to(REPO_ROOT)} lacks the sections {missing}"
    assert positions == sorted(positions), f"{path.relative_to(REPO_ROOT)} has its sections out of order"


@pytest.mark.parametrize(
    "path",
    [
        LIBRARY / "pipelines" / p / s / "README.md"
        for p in PIPELINES
        for s in STAGES
        if (LIBRARY / "pipelines" / p / s).is_dir()
    ],
    ids=lambda path: str(path.relative_to(LIBRARY / "pipelines").parent),
)
def test_stage_readme_has_required_sections_in_order(path: Path) -> None:
    """A stage README follows the layout in the conventions, §3.2."""
    headings = _headings(path.read_text(encoding="utf-8"), 2)
    positions = [headings.index(section) if section in headings else -1 for section in STAGE_SECTIONS]
    missing = [section for section, position in zip(STAGE_SECTIONS, positions, strict=True) if position < 0]
    assert not missing, f"{path.relative_to(REPO_ROOT)} lacks the sections {missing}"
    assert positions == sorted(positions), f"{path.relative_to(REPO_ROOT)} has its sections out of order"


def test_only_the_three_status_labels_are_used() -> None:
    """No document uses a status word other than the three defined labels."""
    problems = []
    for path in _documentation_files():
        text = re.sub(r"`[^`]*`", "", path.read_text(encoding="utf-8"))
        for match in NON_STANDARD_LABELS.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            problems.append(f"{path.relative_to(REPO_ROOT)}:{line}: {match.group(0)!r}")
    assert not problems, f"Use measured, partly measured or design estimate instead: {problems}"


def test_relative_links_and_anchors_resolve() -> None:
    """Every relative documentation link resolves, anchor included."""
    problems = []
    anchor_cache: dict[Path, set[str]] = {}
    for path in _documentation_files():
        text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
        # Examples written as inline code are not links.
        text = re.sub(r"`[^`\n]*`", lambda code: " " * len(code.group(0)), text)
        for match in MARKDOWN_LINK.finditer(text):
            target = match.group(1)
            if re.match(r"[a-z][a-z0-9+.-]*:", target) or target.startswith("<"):
                continue
            file_part, _, anchor = target.partition("#")
            destination = (path.parent / file_part).resolve() if file_part else path
            line = text.count("\n", 0, match.start()) + 1
            where = f"{path.relative_to(REPO_ROOT)}:{line}"
            if destination in GENERATED_PAGES:
                continue
            if not destination.exists():
                problems.append(f"{where}: missing file {file_part}")
                continue
            if anchor and destination.suffix == ".md":
                if destination not in anchor_cache:
                    anchor_cache[destination] = _anchors(destination)
                if anchor not in anchor_cache[destination]:
                    problems.append(f"{where}: no anchor #{anchor} in {destination.name}")
    assert not problems, f"Broken documentation links: {problems}"


@pytest.mark.parametrize("skill", ["documentation-style", "code-documentation-style", "answer-from-docs"])
def test_agent_skill_copies_match(skill: str) -> None:
    """Each shared skill's ``.agent`` files equal its ``.claude`` files."""
    original_dir = REPO_ROOT / ".claude" / "skills" / skill
    copy_dir = REPO_ROOT / ".agent" / "skills" / skill
    names = sorted(path.name for path in original_dir.glob("*.md"))
    assert names == sorted(path.name for path in copy_dir.glob("*.md")), (
        f"{copy_dir.relative_to(REPO_ROOT)} and {original_dir.relative_to(REPO_ROOT)} hold different files"
    )
    for name in names:
        original, copy = original_dir / name, copy_dir / name
        assert copy.read_bytes() == original.read_bytes(), (
            f"{copy.relative_to(REPO_ROOT)} differs from {original.relative_to(REPO_ROOT)}; copy it over"
        )
