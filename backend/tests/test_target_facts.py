"""Purpose: Test the kinds and variability the observations are searched by."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import Target
from astrometricslib.drivers import bump_data_version, connect_db
from backend.services.observatory.target_facts import TargetFacts, target_kinds


def _target(name: str, code: str | None, sky: bool = True) -> Target:
    """Make a target with a SIMBAD type.

    Returns
    -------
    target : `Target`
        The target.
    """
    values: dict[str, Any] = {"catalog": {"object_type": code}}
    if sky:
        values["sky"] = SkyCoord(10.0, 20.0, unit="deg")
    return Target(id=name, **values)


@pytest.mark.parametrize(
    ("name", "code", "kinds"),
    [
        ("M 81", "Sy2", ["galaxy"]),
        ("M 57", "PN", ["nebula"]),
        ("M 1", "SNR", ["nebula"]),
        ("NGC 6992", "sh", ["nebula"]),
        ("M 13", "GlC", ["cluster"]),
        ("Albireo", "**", ["star"]),
        ("Jupiter", None, []),
        ("Navi", None, []),
    ],
)
def test_the_kinds_of_a_target(name: str, code: str | None, kinds: list[str]) -> None:
    """From SIMBAD's type and the kind words."""
    assert target_kinds(_target(name, code, sky=False)) == kinds


def test_a_cluster_with_nebula_words_is_both_and_a_lit_nebula_is_no_star() -> None:
    """The words add the nebula; SIMBAD's category stays beside a cluster."""
    cluster = SimpleNamespace(_category="cluster", kind="Star cluster with nebula")
    lit = SimpleNamespace(_category="star", kind="Emission nebula")

    assert target_kinds(cluster) == ["nebula", "cluster"]
    assert target_kinds(lit) == ["nebula"]


class _Library:
    """A library with a few targets and stars, counting what is read."""

    def __init__(self, path: Path) -> None:
        """Start with nothing measured."""
        self.reads = 0
        self.found_variable: list[str] = []
        self.found_emission: list[str] = []
        self.own_emits = False
        self.verdict: str | None = None
        self.code: str | None = None
        self.star_name = "X"
        self.config = SimpleNamespace(get_library_path=lambda: str(path))
        self.targets = SimpleNamespace(get=lambda name: _target(name, self.code))
        self.stars = SimpleNamespace(query=self._query, get=self._get)

    def _query(
        self, variable: bool | None = None, emission: bool | None = None, near: Any = None, radius: Any = None
    ) -> Any:
        """List the variable fields, or the star at the target.

        Returns
        -------
        page : `SimpleNamespace`
            Its ``items``.
        """
        self.reads += 1
        if variable:
            return SimpleNamespace(items=[SimpleNamespace(target_ids=self.found_variable)])
        if emission:
            return SimpleNamespace(items=[SimpleNamespace(target_ids=self.found_emission)])
        own = SimpleNamespace(id="own", name=self.star_name, emission=self.own_emits)
        return SimpleNamespace(items=[own])

    def _get(self, star_id: str) -> Any:
        """Give the star with the catalog's verdict.

        Returns
        -------
        star : `SimpleNamespace`
            The star.
        """
        known = None if self.verdict is None else SimpleNamespace(verdict=self.verdict)
        return SimpleNamespace(catalog=SimpleNamespace(variability=known))


@pytest.mark.parametrize(
    ("code", "verdict", "found", "expected"),
    [
        ("SB*", "known_variable", False, True),
        ("dS*", "not_listed_as_variable", False, False),
        ("dS*", None, False, True),
        ("LP?", None, False, False),
        ("**", None, True, True),
        ("Sy2", "known_variable", False, False),
        ("Sy2", None, True, True),
    ],
)
def test_what_is_variable(
    tmp_path: Path, code: str, verdict: str | None, found: bool, expected: bool
) -> None:
    """The variable star list first, then SIMBAD, or your own finding."""
    library = _Library(tmp_path)
    library.code, library.verdict = code, verdict
    library.found_variable = ["X"] if found else []
    item = SimpleNamespace(target_id="X")

    TargetFacts(library).mark([item])

    assert item.is_variable is expected


def test_the_facts_are_kept_until_the_library_is_written(tmp_path: Path) -> None:
    """A second read asks nothing; new stars are read again."""
    library = _Library(tmp_path)
    library.code = "**"
    facts, item = TargetFacts(library), SimpleNamespace(target_id="X")
    facts.mark([item, SimpleNamespace(target_id="X")])
    reads = library.reads

    facts.mark([item])
    assert (library.reads, item.is_variable) == (reads, False)

    library.found_variable = ["X"]
    connection = connect_db(str(tmp_path / "astrometrics.db"))
    with connection:
        bump_data_version(connection, "stars")
    connection.close()
    facts.mark([item])

    assert item.is_variable


def test_a_neighbor_says_nothing_about_the_target(tmp_path: Path) -> None:
    """Only the star of the target's own name is asked."""
    library = _Library(tmp_path)
    library.code, library.verdict, library.star_name = "dS*", "not_listed_as_variable", "faint neighbor"
    item = SimpleNamespace(target_id="X")

    TargetFacts(library).mark([item])

    assert item.is_variable


def test_a_find_in_the_field_marks_every_target_with_that_star(tmp_path: Path) -> None:
    """Such a star belongs to each target it was seen in."""
    library = _Library(tmp_path)
    library.code = "OpC"
    library.found_variable, library.found_emission = ["A", "B"], ["B"]
    items = [SimpleNamespace(target_id=name) for name in ("A", "B", "C")]

    TargetFacts(library).mark(items)

    assert [(item.is_variable, item.has_emission_star) for item in items] == [
        (True, False),
        (True, True),
        (False, False),
    ]


@pytest.mark.parametrize(
    ("code", "emits", "expected"), [("**", True, True), ("**", False, False), ("Sy2", True, False)]
)
def test_a_star_target_has_the_emission_of_its_own_star(
    tmp_path: Path, code: str, emits: bool, expected: bool
) -> None:
    """Also when its spectrum was taken as part of another field."""
    library = _Library(tmp_path)
    library.code, library.own_emits = code, emits
    item = SimpleNamespace(target_id="X")

    TargetFacts(library).mark([item])

    assert item.has_emission_star is expected
