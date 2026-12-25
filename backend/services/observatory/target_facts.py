"""Purpose: Say what kind of object a target is, and whether it is variable.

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
        self._version: tuple[int, int] | None = None
        self._kept: dict[str, tuple[list[str], bool]] = {}
        self._variable_fields: frozenset[str] | None = None

    def mark(self, observations: Iterable[Any]) -> None:
        """Set `target_kinds` and `is_variable` of observations.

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
            item.target_kinds, item.is_variable = list(facts[0]), facts[1]

    def _forget_if_written(self) -> None:
        """Forget what is kept when the targets or the stars were written."""
        config = getattr(self._astrometrics, "config", None)
        versions = None
        if config is not None:
            versions = read_data_versions(str(Path(config.get_library_path()) / "astrometrics.db"))
        version = None if versions is None else (versions.get("targets", 0), versions.get("stars", 0))
        if version is None or version != self._version:
            self._version, self._kept, self._variable_fields = version, {}, None

    def _work_out(self, target_id: str) -> tuple[list[str], bool]:
        """Read one target's facts from the library.

        Returns
        -------
        kinds : `list` [`str`]
            As `target_kinds`.
        is_variable : `bool`
            Whether it is a known variable star, or a variable star was found
            in its field.
        """
        if self._variable_fields is None:
            found = self._astrometrics.stars.query(variable=True)
            self._variable_fields = frozenset(name for star in found.items for name in star.target_ids)
        target = self._astrometrics.targets.get(target_id)
        if target is None:
            return [], target_id in self._variable_fields
        kinds = target_kinds(target)
        return kinds, target_id in self._variable_fields or self._is_known_variable(target, kinds)

    def _is_known_variable(self, target: Any, kinds: list[str]) -> bool:
        """Say whether a star target is a variable star the catalogs know.

        Returns
        -------
        is_known : `bool`
            The answer of the variable star list (VSX) kept with the target's
            own star, else whether SIMBAD's type is a variable one. `False`
            for a target that is not a star.
        """
        category = target._category
        if "star" not in kinds and category is not None:
            return False
        if target.sky is not None:
            near = self._astrometrics.stars.query(near=target.sky, radius=OWN_STAR_RADIUS)
            # By name: the target's star may not be stored, and a faint
            # neighbor says nothing about it.
            names = {target.id.casefold(), target.name.casefold()} - {""}
            listed = next((star for star in near.items if str(star.name).casefold() in names), None)
            if listed is not None:
                own = self._astrometrics.stars.get(listed.id)
                known = own.catalog.variability if own is not None and own.catalog is not None else None
                verdict = None if known is None else str(getattr(known.verdict, "value", known.verdict))
                if verdict in ("known_variable", "not_listed_as_variable"):
                    return verdict == "known_variable"
        code = target.catalog.object_type if target.catalog is not None else None
        return code in VARIABLE_TYPE_CODES
