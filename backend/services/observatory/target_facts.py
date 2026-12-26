"""Purpose: Say what kind of object a target is, and which finds it holds.

Description: The search of the observations list filters by these. They come
from the library's catalogs and measurements, not from the plan, so they are
worked out once for each target and kept until the targets or the stars are
written.
"""

import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from astropy import units as u

from astrometricslib.drivers import read_data_versions
from astrometricslib.exceptions import AstrometricsError

logger = logging.getLogger(__name__)

TARGET_KINDS = ("galaxy", "nebula", "cluster", "star")
"""The kinds the list can be filtered by, in the order they are given."""

_NEBULA_WORDS = ("nebula", "supernova remnant", "shell")
"""Words in a target's kind that make it a nebula, whatever SIMBAD's main type
says it is."""

VARIABLE_TYPE_CODES = frozenset({
    "V*", "Pu*", "RR*", "Ce*", "cC*", "dS*", "RV*", "WV*", "bC*", "gD*", "SX*", "LP*", "Mi*", "SR*", "Al*",
    "EB*", "El*", "CV*", "DQ*", "AM*", "NL*", "No*", "DN*", "Ro*", "a2*", "BY*", "RS*", "Er*", "Ev*", "RC*",
    "Or*", "Irr*", "FU*",
})  # fmt: skip
"""SIMBAD codes of variable stars. A candidate ends in "?" and is not one."""

OWN_STAR_RADIUS = 60.0 * u.arcsec
"""How far from a star target its own star is looked for. It is wide enough for
a fast moving star."""


def target_kinds(target: Any) -> list[str]:
    """Sort a target into the kinds the list is filtered by.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    kinds : `list` [`str`]
        From `TARGET_KINDS`; two for a cluster with a nebula, none for a planet
        or an unknown object.
    """
    category = target._category
    words = (target.kind or "").lower()
    found = {category} if category in TARGET_KINDS else set()
    if any(word in words for word in _NEBULA_WORDS):
        # The star SIMBAD names lights a nebula that is what people take.
        found = (found | {"nebula"}) - {"star"}
    return [kind for kind in TARGET_KINDS if kind in found]


class TargetFacts:
    """Give each target's kinds and variability, worked out once."""

    def __init__(self, astrometrics: Any) -> None:
        """Keep the library.

        Parameters
        ----------
        astrometrics : `astrometricslib.Astrometrics`
            The science library.
        """
        self._astrometrics = astrometrics
        self._stars_version: int | None = None
        self._targets_version: int | None = None
        # The text of each target that its facts were read at.
        self._records: dict[str, str] = {}
        self._kept: dict[str, tuple[list[str], bool, bool]] = {}
        # The targets with a variable star, and with an emission-line star.
        self._fields: tuple[frozenset[str], frozenset[str]] | None = None

    def mark(self, observations: Iterable[Any]) -> None:
        """Set `target_kinds`, `is_variable` and `has_emission_star`.

        Parameters
        ----------
        observations : `~collections.abc.Iterable` [`Observation`]
            As the apps read them; changed in place.
        """
        self._forget_if_written()
        for item in observations:
            facts = self._kept.get(item.target_id)
            if facts is None:
                try:
                    facts = self._work_out(item.target_id)
                except (AttributeError, AstrometricsError, OSError) as error:
                    # The list is shown without them, and they are read again.
                    logger.debug("Could not describe %s: %s", item.target_id, error)
                    continue
                self._kept[item.target_id] = facts
            item.target_kinds = list(facts[0])
            item.is_variable, item.has_emission_star = facts[1], facts[2]

    def _forget_if_written(self) -> None:
        """Forget the facts of the targets that were written.

        A write of the stars drops everything, because a star may be listed
        under any target.
        """
        config = getattr(self._astrometrics, "config", None)
        versions = None
        if config is not None:
            versions = read_data_versions(str(Path(config.get_library_path()) / "astrometrics.db"))
        if versions is None or versions.get("stars", 0) != self._stars_version:
            self._kept, self._fields, self._records = {}, None, {}
            self._targets_version = None
            self._stars_version = None if versions is None else versions.get("stars", 0)
        if versions is None or versions.get("targets", 0) == self._targets_version:
            return
        self._targets_version = versions.get("targets", 0)
        try:
            records = dict(self._astrometrics.targets.get_record_versions().versions)
        except (AttributeError, AstrometricsError, OSError) as error:
            logger.debug("Could not read which targets changed: %s", error)
            records = {}
        self._kept = {
            name: facts
            for name, facts in self._kept.items()
            if name in records and records[name] == self._records.get(name)
        }
        self._records = records

    def _found_in(self, **finding: bool) -> frozenset[str]:
        """List the targets whose field holds a star with a finding.

        Returns
        -------
        target_ids : `frozenset` [`str`]
            The targets.
        """
        found = self._astrometrics.stars.query(**finding)
        return frozenset(name for star in found.items for name in star.target_ids)

    def _work_out(self, target_id: str) -> tuple[list[str], bool, bool]:
        """Read one target's facts from the library.

        Returns
        -------
        kinds : `list` [`str`]
            As `target_kinds`.
        is_variable : `bool`
            Whether it is a known variable star, or a variable star was found
            in its field.
        has_emission_star : `bool`
            Whether your spectra found an emission-line star in its field, or
            it is one.
        """
        if self._fields is None:
            self._fields = (self._found_in(variable=True), self._found_in(emission=True))
        variable_fields, emission_fields = self._fields
        is_variable, has_emission = target_id in variable_fields, target_id in emission_fields
        target = self._astrometrics.targets.get(target_id)
        if target is None:
            return [], is_variable, has_emission
        kinds = target_kinds(target)
        own = self._own_star(target, kinds)
        return (
            kinds,
            is_variable or self._is_known_variable(target, kinds, own),
            # Its spectrum may have been taken as part of another field.
            has_emission or bool(own is not None and own.emission),
        )

    def _own_star(self, target: Any, kinds: list[str]) -> Any:
        """Find the stored star of a star target.

        Returns
        -------
        star : `StarSummary` or `None`
            `None` for a target that is not a star, or whose star is not
            stored.
        """
        if ("star" not in kinds and target._category is not None) or target.sky is None:
            return None
        near = self._astrometrics.stars.query(near=target.sky, radius=OWN_STAR_RADIUS)
        # By name: the target's star may not be stored, and a faint neighbor
        # says nothing about it.
        names = {target.id.casefold(), target.name.casefold()} - {""}
        return next((star for star in near.items if str(star.name).casefold() in names), None)

    def _is_known_variable(self, target: Any, kinds: list[str], listed: Any) -> bool:
        """Say whether a star target is a variable star the catalogs know.

        Parameters
        ----------
        target : `Target`
            The target.
        kinds : `list` [`str`]
            As `target_kinds`.
        listed : `StarSummary` or `None`
            The target's own stored star.

        Returns
        -------
        is_known : `bool`
            The answer of the variable star list (VSX) kept with the target's
            own star, else whether SIMBAD's type is a variable one. `False`
            for a target that is not a star.
        """
        if "star" not in kinds and target._category is not None:
            return False
        if listed is not None:
            own = self._astrometrics.stars.get(listed.id)
            known = own.catalog.variability if own is not None and own.catalog is not None else None
            verdict = None if known is None else str(getattr(known.verdict, "value", known.verdict))
            if verdict in ("known_variable", "not_listed_as_variable"):
                return verdict == "known_variable"
        code = target.catalog.object_type if target.catalog is not None else None
        return code in VARIABLE_TYPE_CODES
