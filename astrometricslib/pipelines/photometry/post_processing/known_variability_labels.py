"""Says whether the catalogs already list a variable-star candidate.

A star the photometry flags as variable is only a lead if no catalog lists it.
The answer comes from the saved star's catalog values (SIMBAD object types,
Gaia DR3 and VSX, whichever have been asked; see
`models/known_variability.py`), or from the catalog values the run holds when
the star has no saved row yet (only measured stars are saved). A candidate
with neither, or whose catalogs were never asked, is labeled unknown, never
"not listed".
"""

import logging
from collections.abc import Iterable, Mapping
from typing import Any

from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.known_variability import (
    KnownVariability,
    classify_gaia_variable_flag,
    classify_simbad_object_types,
    classify_vsx_type,
    describe_known_variability,
)
from astrometricslib.models.stellar_source import VariableCandidate
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)


def _known_variability_of(catalog: CatalogValues | None) -> tuple[KnownVariability, list[str]]:
    """Read what the catalogs say about a star's variability.

    Parameters
    ----------
    catalog : `CatalogValues` or `None`
        The star's catalog values.

    Returns
    -------
    verdict, catalogs : `tuple` [`KnownVariability`, `list` [`str`]]
        The combined answer and the catalogs that were asked. Unknown with no
        catalog when the star has no catalog values or no catalog was asked.
    """
    variability = None if catalog is None else catalog.variability
    if variability is None:
        return KnownVariability.UNKNOWN, []
    return variability.verdict, list(variability.catalogs)


def label_known_variability(
    candidates: Iterable[VariableCandidate],
    catalog_access: Any,
    run_catalog: Mapping[str, CatalogValues | None] | None = None,
) -> None:
    """Fill in each candidate's known-variability answer, in place.

    Parameters
    ----------
    candidates : `Iterable` [`VariableCandidate`]
        The candidates to label.
    catalog_access : `CatalogAccess` or `None`
        Loads the saved stars. With `None`, or if the lookup fails, only the
        run's catalog values are used.
    run_catalog : `Mapping` [`str`, `CatalogValues` or `None`], optional
        The catalog values the run holds for its stars, by star id. A
        candidate with no saved row takes its answer from here.
    """
    candidates = list(candidates)
    unknown_note = describe_known_variability(KnownVariability.UNKNOWN, [])
    for candidate in candidates:
        candidate.known_variability = KnownVariability.UNKNOWN.value
        candidate.known_variability_note = unknown_note
    if not candidates:
        return
    answers: dict[str, tuple[KnownVariability, list[str]]] = {
        star_id: _known_variability_of(values) for star_id, values in (run_catalog or {}).items()
    }
    if catalog_access is not None:
        try:
            answers.update({
                star.id: _known_variability_of(star.catalog)
                for star in catalog_access.get_by_ids(
                    "stellar_catalog", [candidate.id for candidate in candidates]
                )
            })
        except (AstrometricsError, *DATA_ERRORS):
            logger.warning(
                "Could not look up the saved catalog rows to label known variability.", exc_info=True
            )
    for candidate in candidates:
        answer = answers.get(candidate.id)
        if answer is None:
            continue
        verdict, catalogs = answer
        candidate.known_variability = verdict.value
        candidate.known_variability_note = describe_known_variability(verdict, catalogs)


def is_listed_as_variable(catalog: CatalogValues | None) -> bool:
    """Say whether a catalog lists, or suspects, a star as variable.

    The comparison-star choice uses this to keep such stars out of the
    comparison set: a star a catalog calls variable cannot be assumed
    constant. A star no catalog was asked about is not listed, because the
    answer is unknown and the constancy check of the comparison set still
    tests it.

    Parameters
    ----------
    catalog : `CatalogValues` or `None`
        The star's catalog values.

    Returns
    -------
    is_listed : `bool`
        `True` when the combined SIMBAD, Gaia DR3 and VSX answer is known
        variable or suspected variable.
    """
    verdict, _catalogs = _known_variability_of(catalog)
    return verdict in (KnownVariability.KNOWN_VARIABLE, KnownVariability.SUSPECTED_VARIABLE)


def count_listed_by_catalog(values: Iterable[CatalogValues | None]) -> dict[str, int]:
    """Count the stars each catalog lists as variable or suspected variable.

    Parameters
    ----------
    values : `Iterable` [`CatalogValues` or `None`]
        The stars' catalog values.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        For ``"SIMBAD"``, ``"VSX"``, ``"Gaia DR3"`` and ``"any"``, the number
        of stars listed. A star listed by two catalogs counts once under
        ``"any"``. A star with no catalog values counts under none.
    """
    listed = (KnownVariability.KNOWN_VARIABLE, KnownVariability.SUSPECTED_VARIABLE)
    counts = {"SIMBAD": 0, "VSX": 0, "Gaia DR3": 0, "any": 0}
    for catalog in values:
        if catalog is None:
            continue
        variability = catalog.variability
        by_source = {
            "SIMBAD": classify_simbad_object_types("|".join(catalog.object_types)) in listed,
            "VSX": variability is not None
            and variability.vsx is not None
            and classify_vsx_type(variability.vsx.type) in listed,
            "Gaia DR3": variability is not None
            and classify_gaia_variable_flag(variability.gaia_flag or "") in listed,
        }
        for name, is_listed in by_source.items():
            counts[name] += int(is_listed)
        counts["any"] += int(any(by_source.values()))
    return counts


def split_scores_by_catalog_status(
    states: Iterable[StarRunState], catalog_access: Any, chunk_size: int = 2000
) -> tuple[list[float], list[float]]:
    """Split the variability scores of a run's stars by what the catalogs say.

    Parameters
    ----------
    states : `Iterable` [`StarRunState`]
        The run's stars.
    catalog_access : `CatalogAccess` or `None`
        Loads the saved stars, whose catalog answers are read. With `None`,
        or if the lookup fails, both lists are empty.
    chunk_size : `int`, optional
        How many stars are loaded in one request.

    Returns
    -------
    scores : `tuple` [`list` [`float`], `list` [`float`]]
        Two lists: the variability score (see `variability_indices`) of the
        stars a catalog lists as variable, and of the stars that were asked
        and are not listed. Stars with no saved row, no score (a field too
        small for a noise model), or no catalog answer are in neither.
    """
    scores = {
        state.star_id: state.variability_score for state in states if state.variability_score is not None
    }
    if catalog_access is None or not scores:
        return [], []
    known: list[float] = []
    unlisted: list[float] = []
    identifiers = list(scores)
    try:
        for start in range(0, len(identifiers), chunk_size):
            for saved in catalog_access.get_by_ids(
                "stellar_catalog", identifiers[start : start + chunk_size]
            ):
                variability = saved.catalog.variability if saved.catalog is not None else None
                status = variability.verdict if variability is not None else KnownVariability.UNKNOWN
                if status is KnownVariability.KNOWN_VARIABLE:
                    known.append(scores[saved.id])
                elif status is KnownVariability.NOT_LISTED:
                    unlisted.append(scores[saved.id])
    except (AstrometricsError, *DATA_ERRORS):
        logger.warning(
            "Could not look up the saved catalog rows to check the variability score.", exc_info=True
        )
        return [], []
    return known, unlisted
