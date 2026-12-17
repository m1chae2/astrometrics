"""Tests that variable-star candidates are labelled from the catalogs.

The label comes from the saved catalog row. A candidate with no saved row, or
whose catalogs were never asked, must read as unknown and never as "not
listed".
"""

from types import SimpleNamespace

from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.stellar_source import StellarObject, VariableCandidate
from astrometricslib.pipelines.photometry.post_processing.known_variability_labels import (
    is_listed_as_variable,
    label_known_variability,
    split_scores_by_catalog_status,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_catalog_values, make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState


def make_candidate(star_id: str) -> VariableCandidate:
    """Build a candidate with only its id mattering.

    Returns
    -------
    candidate : `VariableCandidate`
        A candidate with plausible numbers.
    """
    return VariableCandidate(id=star_id, meanFlux=100.0, coefficientOfVariation=0.1, ra=10.0, dec=20.0)


class FakeCatalog:
    """A catalog stand-in that loads stars by id."""

    def __init__(self, stars: list[StellarObject], fail: bool = False) -> None:
        self.stars = {star.id: star for star in stars}
        self.fail = fail

    def get_by_ids(self, table: str, ids: list[str]) -> list[StellarObject]:
        """Load the stars that exist.

        Returns
        -------
        stars : `list` [`StellarObject`]
            The saved stars among `ids`.

        Raises
        ------
        ExternalServiceError
            When this fake was built to fail.
        """
        if self.fail:
            raise ExternalServiceError("The catalog could not be read.")
        return [self.stars[star_id] for star_id in ids if star_id in self.stars]


def test_a_listed_variable_is_labelled_with_the_catalogs_that_said_so() -> None:
    """A saved row that SIMBAD and VSX list gives a known variable."""
    catalog = FakeCatalog([
        StellarObject(id="A", catalog=make_catalog_values("*|EB*|V*", vsx_variability_type="EA/SD"))
    ])
    candidate = make_candidate("A")

    label_known_variability([candidate], catalog)

    assert candidate.known_variability == KnownVariability.KNOWN_VARIABLE.value
    assert "SIMBAD or VSX" in candidate.known_variability_note


def test_a_star_not_listed_anywhere_names_the_catalogs_asked_and_not_asked() -> None:
    """The note says which catalogs were consulted, and which were not."""
    catalog = FakeCatalog([StellarObject(id="B", catalog=make_catalog_values("*|IR"))])
    candidate = make_candidate("B")

    label_known_variability([candidate], catalog)

    assert candidate.known_variability == KnownVariability.NOT_LISTED.value
    assert (
        candidate.known_variability_note == "Not listed as variable in SIMBAD. Gaia DR3 or VSX not checked."
    )


def test_a_candidate_with_no_saved_row_is_unknown_not_unlisted() -> None:
    """No row means no catalog was asked."""
    candidate = make_candidate("C")

    label_known_variability([candidate], FakeCatalog([]))

    assert candidate.known_variability == KnownVariability.UNKNOWN.value
    assert candidate.known_variability_note.startswith("Unverified")


def test_a_candidate_with_no_saved_row_takes_the_answer_of_the_runs_star() -> None:
    """A star not saved yet is labelled from the run's own star."""
    candidate = make_candidate("G")
    run_catalog = {"G": make_catalog_values("*|EB*|V*")}

    label_known_variability([candidate], FakeCatalog([]), run_catalog=run_catalog)

    assert candidate.known_variability == KnownVariability.KNOWN_VARIABLE.value


def test_a_saved_row_wins_over_the_runs_star() -> None:
    """The saved row, which may hold a VSX answer, is used when it exists."""
    candidate = make_candidate("H")
    saved = StellarObject(id="H", catalog=make_catalog_values("*|IR"))
    run_catalog = {"H": make_catalog_values("*|EB*|V*")}

    label_known_variability([candidate], FakeCatalog([saved]), run_catalog=run_catalog)

    assert candidate.known_variability == KnownVariability.NOT_LISTED.value


def test_a_saved_row_with_no_catalog_answers_is_unknown() -> None:
    """A star saved before any lookup reads as unknown."""
    candidate = make_candidate("D")

    label_known_variability([candidate], FakeCatalog([StellarObject(id="D")]))

    assert candidate.known_variability == KnownVariability.UNKNOWN.value


def test_no_catalog_access_or_a_failed_lookup_leaves_every_candidate_unknown() -> None:
    """The label never breaks the run, and never claims more than it knows."""
    without = make_candidate("E")
    label_known_variability([without], None)
    assert without.known_variability == KnownVariability.UNKNOWN.value

    failing = make_candidate("F")
    label_known_variability(
        [failing],
        FakeCatalog([StellarObject(id="F", catalog=make_catalog_values("*|V*"))], fail=True),
    )
    assert failing.known_variability == KnownVariability.UNKNOWN.value


def test_no_candidates_makes_no_request() -> None:
    """An empty list does not touch the catalog."""
    catalog = SimpleNamespace(get_by_ids=lambda *args: (_ for _ in ()).throw(AssertionError("asked")))

    label_known_variability([], catalog)


def test_the_scores_of_a_run_are_split_by_what_the_catalogs_say() -> None:
    """Listed and unlisted stars are split; the unasked are dropped."""

    def with_score(star_id: str, score: float) -> StarRunState:
        state = make_state(star_id)
        state.variability_score = score
        return state

    run = [
        with_score("V", 0.4),
        with_score("U", 0.1),
        with_score("Asked-nothing", 0.2),
        with_score("Missing", 0.3),
    ]
    catalog = FakeCatalog([
        StellarObject(id="V", catalog=make_catalog_values("*|V*")),
        StellarObject(id="U", catalog=make_catalog_values("*|IR")),
        StellarObject(id="Asked-nothing", catalog=make_catalog_values()),
    ])

    known, unlisted = split_scores_by_catalog_status(run, catalog)

    assert known == [0.4]
    assert unlisted == [0.1]


def test_no_catalog_or_a_failed_lookup_gives_empty_groups() -> None:
    """The check is simply not made; it never breaks the run."""
    state = make_state("V")
    state.variability_score = 0.4

    assert split_scores_by_catalog_status([state], None) == ([], [])
    assert split_scores_by_catalog_status([state], FakeCatalog([], fail=True)) == ([], [])


def test_a_star_is_listed_as_variable_only_when_a_catalog_says_so() -> None:
    """Known and suspected variables are listed; others are not.

    The comparison-star choice leaves listed stars out. A star no catalog
    was asked about is not listed, so the comparison set still tests it for
    constancy itself.
    """
    variable = make_catalog_values("*|EB*|V*")
    suspected = make_catalog_values("*|V*?")
    constant = make_catalog_values(gaia_variable_flag="CONSTANT")
    unasked = make_catalog_values()

    assert is_listed_as_variable(variable)
    assert is_listed_as_variable(suspected)
    assert not is_listed_as_variable(constant)
    assert not is_listed_as_variable(unasked)
    assert not is_listed_as_variable(None)
