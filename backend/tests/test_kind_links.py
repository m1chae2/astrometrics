"""Purpose: Test the link from a kind of object to its textbook section.

Description: Every kind in the table must be a name the library gives, every
section must be a real one of the book, and the Glossary's Sky objects table
must use the same links.
"""

import re
from pathlib import Path

import pytest

from astrometricslib.utilities.target_kind import KIND_NAMES
from backend.services.data.kind_links import BOOK_ADDRESS, KINDS_BY_SECTION, link_for_kind

ROOT = Path(__file__).resolve().parents[2]


def test_the_table_names_real_kinds_and_real_sections() -> None:
    """No kind is misspelled or listed twice, and each title is the book's."""
    kinds = [kind for group in KINDS_BY_SECTION.values() for kind in group]
    assert sorted(set(kinds) - set(KIND_NAMES.values())) == []
    assert len(kinds) == len(set(kinds))
    lines = (ROOT / "build/documentation/astronomy2e_sections.tsv").read_text(encoding="utf-8").splitlines()
    sections = {tuple(line.split("\t")) for line in lines if line and not line.startswith("#")}
    assert set(KINDS_BY_SECTION) <= sections


def test_the_glossary_uses_the_same_links() -> None:
    """Each sky object of the Glossary links to the section of its kind."""
    text = (ROOT / "documentation/Glossary.md").read_text(encoding="utf-8")
    table = text.split("## Sky objects", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| ([^|]+) \| .*\[\*Astronomy 2e\*, ([^\]]+)\]\(([^)]+)\)", table, re.MULTILINE)
    assert len(rows) >= 6
    for kind, title, url in rows:
        link = link_for_kind(kind)
        assert link is not None, kind
        assert (link.title, link.url) == (title, url), kind


@pytest.mark.parametrize("kind", [None, "", "Peculiar star", "Something else"])
def test_a_kind_the_book_does_not_explain_has_no_link(kind: str | None) -> None:
    """An unknown kind has no link, not a wrong one."""
    assert link_for_kind(kind) is None


def test_a_possible_kind_gets_the_link_of_the_confirmed_one() -> None:
    """A candidate planetary nebula links to planetary nebulae."""
    link = link_for_kind("Possible planetary nebula")
    assert link == link_for_kind("Planetary nebula")
    assert link is not None and link.url == BOOK_ADDRESS + "22-4-further-evolution-of-stars"
