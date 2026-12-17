r"""Measure how the variable-star cutoff behaves against what the catalogs say.

The photometry pipeline flags a star as a variable candidate when its
coefficient of variation (CV: scatter divided by mean brightness) is above
``max(0.02, median + k * MAD)`` of the field's stars, with ``k`` = 7.4. That
multiplier was chosen so that "roughly the top 3%" are flagged, and nothing
checked it. This script checks it against the catalogs.

For each star field (a target, one setup and one filter) it takes the stored CV
of every star with a variability result, builds
the cutoff for each multiplier, and counts how many stars of each catalog
status land above it:

- known variables (SIMBAD, Gaia DR3 or VSX lists them): the share flagged is
  the recall of the cutoff on stars that really vary;
- stars the catalogs do not list: the share flagged is an upper bound on the
  false-alarm rate, because some of those flags are real variables nobody has
  catalogued (the point of the search);
- stars not looked up: reported for completeness.

It reads the catalog database and writes nothing.

    python -m astrometricslib.scripts.measure_variability_cutoff

Limits: the catalog status is the verdict stored with the star's catalog
values (SIMBAD, Gaia DR3 and VSX, whichever were asked); fields with fewer
than ``--minimum-stars`` stars are left out because a median and MAD of a
handful of stars mean little; and a star is counted in the field of its
targets, setup and filter.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.library_tables import StarStore, open_library_database
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.photometry.post_processing.variability_skill import area_under_curve
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    DEFAULT_VARIABILITY_SIGMA_THRESHOLD,
    adaptive_cv_cutoff,
)

# The multipliers to try. 7.4 is the pipeline's own.
MULTIPLIERS = (3.0, 4.0, 5.0, 6.0, resolve(DEFAULT_VARIABILITY_SIGMA_THRESHOLD).value, 9.0, 12.0, 16.0)

DEFAULT_MINIMUM_STARS = 100

# Light curves with fewer points than this are left out: with so few, a CV
# says little about variability.
DEFAULT_MINIMUM_POINTS = 8

# The stars are read this many at a time, so the whole library is never held
# in memory at once.
_READ_CHUNK = 500


@dataclass(frozen=True)
class LightCurveStar:
    """What the check needs to know about one star.

    Attributes
    ----------
    field_id : `str`
        The star field the CV is compared within: the star's targets with
        the setup and filter of the light curve. The cutoff is made on the
        stars of one such field, as in the pipeline.
    coefficient_of_variation : `float`
        The CV stored with the star's variability result for that setup.
    points : `int`
        The number of points in its light curve.
    mean_flux : `float` or `None`
        Its mean brightness in detector counts, used to compare stars of
        similar brightness (fainter stars are noisier).
    status : `KnownVariability`
        What the catalogs say.
    """

    field_id: str
    coefficient_of_variation: float
    points: int
    mean_flux: float | None
    status: KnownVariability


@dataclass
class MultiplierResult:
    """How one multiplier did across all the targets used.

    Attributes
    ----------
    multiplier : `float`
        The ``k`` in ``median + k * MAD``.
    flagged : `collections.Counter`
        Stars above the cutoff, by catalog status.
    total : `collections.Counter`
        All stars used, by catalog status.
    """

    multiplier: float
    flagged: Counter = field(default_factory=Counter)
    total: Counter = field(default_factory=Counter)

    def share(self, status: KnownVariability) -> float | None:
        """Give the share of a status that was flagged.

        Parameters
        ----------
        status : `KnownVariability`
            The catalog status.

        Returns
        -------
        share : `float` or `None`
            Flagged stars divided by all stars of that status, or `None` if
            there are none.
        """
        count = self.total[status]
        return self.flagged[status] / count if count else None

    @property
    def share_of_all(self) -> float:
        """Give the share of all stars used that was flagged.

        Returns
        -------
        share : `float`
            Flagged divided by total, over every status.
        """
        total = sum(self.total.values())
        return sum(self.flagged.values()) / total if total else 0.0

    @property
    def known_share_of_labelled_flags(self) -> float | None:
        """Give the share of catalog-checked flags that are known variables.

        Returns
        -------
        share : `float` or `None`
            Known variables among the flagged stars the catalogs have an
            answer for (known or not listed), or `None` if none are flagged.
        """
        known = self.flagged[KnownVariability.KNOWN_VARIABLE]
        listed_not = self.flagged[KnownVariability.NOT_LISTED]
        return known / (known + listed_not) if known + listed_not else None


def evaluate(
    stars: Iterable[LightCurveStar],
    multipliers: Sequence[float] = MULTIPLIERS,
    minimum_stars: int = DEFAULT_MINIMUM_STARS,
    minimum_points: int = DEFAULT_MINIMUM_POINTS,
) -> tuple[list[MultiplierResult], int, int]:
    """Count how many stars of each status each multiplier flags.

    Parameters
    ----------
    stars : `Iterable` [`LightCurveStar`]
        Every star with a light curve.
    multipliers : `Sequence` [`float`], optional
        The ``k`` values to try.
    minimum_stars : `int`, optional
        Targets with fewer stars (after the point filter) are left out.
    minimum_points : `int`, optional
        Stars with shorter light curves are left out.

    Returns
    -------
    results, targets_used, stars_used : `tuple`
        One `MultiplierResult` per multiplier, and how many targets and stars
        were used.
    """
    by_target: dict[str, list[LightCurveStar]] = defaultdict(list)
    for star in stars:
        if star.points >= minimum_points:
            by_target[star.field_id].append(star)
    usable = {target: members for target, members in by_target.items() if len(members) >= minimum_stars}
    results = [MultiplierResult(multiplier) for multiplier in multipliers]
    for members in usable.values():
        cvs = [member.coefficient_of_variation for member in members]
        for result in results:
            cutoff = adaptive_cv_cutoff(cvs, result.multiplier).cutoff
            for member in members:
                result.total[member.status] += 1
                if member.coefficient_of_variation > cutoff:
                    result.flagged[member.status] += 1
    return results, len(usable), sum(len(members) for members in usable.values())


# How many brightness bins each target is split into for the comparison.
BRIGHTNESS_BINS = 5

# A brightness bin needs at least this many known variables and not-listed
# stars to give an AUC that means anything.
MINIMUM_PER_GROUP_IN_BIN = 10


@dataclass(frozen=True)
class SeparationResult:
    """How well CV separates known variables from unlisted stars.

    Attributes
    ----------
    overall_auc : `float` or `None`
        The probability that a random known variable has a higher CV than a
        random unlisted star, over all stars of all targets together. 0.5
        means no separation. Brightness is not controlled.
    matched_auc : `float` or `None`
        The same, but compared only between stars of similar brightness in
        the same target, averaged over those groups weighted by the number of
        known variables. This is the fair comparison.
    groups_used : `int`
        How many target-and-brightness groups had enough stars.
    """

    overall_auc: float | None
    matched_auc: float | None
    groups_used: int


def measure_separation(
    stars: Iterable[LightCurveStar],
    minimum_stars: int = DEFAULT_MINIMUM_STARS,
    minimum_points: int = DEFAULT_MINIMUM_POINTS,
) -> SeparationResult:
    """Measure how well CV separates known variables from unlisted stars.

    Parameters
    ----------
    stars : `Iterable` [`LightCurveStar`]
        Every star with a light curve.
    minimum_stars : `int`, optional
        Targets with fewer usable stars are left out.
    minimum_points : `int`, optional
        Stars with shorter light curves are left out.

    Returns
    -------
    result : `SeparationResult`
        The overall and brightness-matched AUC.
    """
    by_target: dict[str, list[LightCurveStar]] = defaultdict(list)
    for star in stars:
        if star.points >= minimum_points and star.mean_flux:
            by_target[star.field_id].append(star)
    all_known: list[float] = []
    all_unlisted: list[float] = []
    weighted_sum = 0.0
    weight = 0
    groups = 0
    for members in by_target.values():
        if len(members) < minimum_stars:
            continue
        for member in members:
            if member.status is KnownVariability.KNOWN_VARIABLE:
                all_known.append(member.coefficient_of_variation)
            elif member.status is KnownVariability.NOT_LISTED:
                all_unlisted.append(member.coefficient_of_variation)
        fluxes = np.array([member.mean_flux for member in members])
        edges = np.quantile(fluxes, np.linspace(0.0, 1.0, BRIGHTNESS_BINS + 1)[1:-1])
        bins = np.searchsorted(edges, fluxes)
        for bin_index in range(BRIGHTNESS_BINS):
            in_bin = [member for member, label in zip(members, bins, strict=True) if label == bin_index]
            known = [
                m.coefficient_of_variation for m in in_bin if m.status is KnownVariability.KNOWN_VARIABLE
            ]
            unlisted = [m.coefficient_of_variation for m in in_bin if m.status is KnownVariability.NOT_LISTED]
            if len(known) < MINIMUM_PER_GROUP_IN_BIN or len(unlisted) < MINIMUM_PER_GROUP_IN_BIN:
                continue
            auc = area_under_curve(known, unlisted)
            if auc is not None:
                weighted_sum += auc * len(known)
                weight += len(known)
                groups += 1
    return SeparationResult(
        overall_auc=area_under_curve(all_known, all_unlisted),
        matched_auc=weighted_sum / weight if weight else None,
        groups_used=groups,
    )


def _percent(value: float | None) -> str:
    """Write a share as a percentage.

    Returns
    -------
    text : `str`
        ``"--"`` for `None`.
    """
    return "--" if value is None else f"{value:6.1%}"


def _auc_text(value: float | None) -> str:
    """Write an AUC.

    Returns
    -------
    text : `str`
        Three decimals, or ``--`` for `None`.
    """
    return "--" if value is None else f"{value:.3f}"


def format_report(
    results: Sequence[MultiplierResult],
    targets_used: int,
    stars_used: int,
    separation: SeparationResult | None = None,
) -> str:
    """Write the comparison as a table.

    Parameters
    ----------
    results : `Sequence` [`MultiplierResult`]
        From `evaluate`.
    targets_used : `int`
        How many targets were used.
    stars_used : `int`
        How many stars were used.
    separation : `SeparationResult`, optional
        How well CV separates known variables from unlisted stars.

    Returns
    -------
    text : `str`
        The report.
    """
    totals = results[0].total if results else Counter()
    lines = [
        f"{stars_used} stars with light curves in {targets_used} targets.",
        "Catalog status of those stars: "
        + ", ".join(f"{status.value} {totals[status]}" for status in KnownVariability),
        "",
        "  k      all flagged   known variables   not listed   not looked up   known share of flagged",
        "                       (recall)          (flagged)    (flagged)       (known vs. not listed)",
    ]
    for result in results:
        marker = (
            "  <- pipeline" if result.multiplier == resolve(DEFAULT_VARIABILITY_SIGMA_THRESHOLD).value else ""
        )
        lines.append(
            f"{result.multiplier:5.1f}  {_percent(result.share_of_all):>11}   "
            f"{_percent(result.share(KnownVariability.KNOWN_VARIABLE)):>15}   "
            f"{_percent(result.share(KnownVariability.NOT_LISTED)):>10}   "
            f"{_percent(result.share(KnownVariability.UNKNOWN)):>13}   "
            f"{_percent(result.known_share_of_labelled_flags):>22}{marker}"
        )
    lines += [
        "",
        "Known variables flagged is the cutoff's recall on stars that really vary.",
        "Not listed flagged is an upper bound on the false-alarm rate: some of those",
        "are variables nobody has catalogued yet.",
    ]
    if separation is not None:
        lines += [
            "",
            "How well CV tells a known variable from an unlisted star (AUC; 0.5 is no better than chance):",
            f"  all stars together:                 {_auc_text(separation.overall_auc)}",
            f"  stars of similar brightness only:   {_auc_text(separation.matched_auc)}"
            f"   ({separation.groups_used} target and brightness groups)",
        ]
    return "\n".join(lines)


def stars_of(star: StellarObject) -> list[LightCurveStar]:
    """Turn one stored star into one `LightCurveStar` for each setup.

    Parameters
    ----------
    star : `StellarObject`
        A star read from the library, with its catalog values, photometry
        summary and variability results.

    Returns
    -------
    stars : `list` [`LightCurveStar`]
        One for each variability result that has a CV. The catalog status is
        the verdict stored with the star's catalog values, or "unknown" when
        no catalog was asked.
    """
    verdict = KnownVariability.UNKNOWN
    if star.catalog is not None and star.catalog.variability is not None:
        verdict = star.catalog.variability.verdict
    mean_flux = star.photometry.mean_flux if star.photometry is not None else None
    targets = ",".join(sorted(star.target_ids))
    return [
        LightCurveStar(
            field_id=f"{targets}|{result.configuration_id}|{result.filter}",
            coefficient_of_variation=float(result.coefficient_of_variation),
            points=int(result.point_count or 0),
            mean_flux=float(mean_flux.value) if mean_flux is not None else None,
            status=verdict,
        )
        for result in star.variability
        if result.coefficient_of_variation is not None
    ]


def load_stars(database_path: str, stacks_path: str | None = None) -> list[LightCurveStar]:
    """Read every star with a stored variability result from the library.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    stacks_path : `str`, optional
        The stacks folder, where spectrum files live. The light curves are
        not loaded, so it is not needed here.

    Returns
    -------
    stars : `list` [`LightCurveStar`]
        The stars, with their catalog status.
    """
    connection = open_library_database(database_path, read_only=True)
    try:
        ids = [
            row[0] for row in connection.execute("SELECT id FROM stellar_objects WHERE has_photometry = 1")
        ]
        store = StarStore(database_path, stacks_path)
        loaded: list[LightCurveStar] = []
        for start in range(0, len(ids), _READ_CHUNK):
            for star in store.read_with(connection, ids[start : start + _READ_CHUNK]):
                loaded.extend(stars_of(star))
        return loaded
    finally:
        connection.close()


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        Parser covering the filters and an optional JSON output.
    """
    parser = argparse.ArgumentParser(
        prog="measure_variability_cutoff",
        description="Measure the variable-star cutoff against what the catalogs say.",
    )
    parser.add_argument("--minimum-stars", type=int, default=DEFAULT_MINIMUM_STARS)
    parser.add_argument("--minimum-points", type=int, default=DEFAULT_MINIMUM_POINTS)
    parser.add_argument("--output", default=None, help="Also write the numbers to this JSON file.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the measurement from the command line.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success, ``1`` if the catalog database cannot be found.
    """
    import os

    arguments = _build_argument_parser().parse_args(argv)
    database = os.path.join(str(Astrometrics().config.get_library_path()), "astrometrics.db")
    if not os.path.exists(database):
        print(f"No catalog database at {database}.")
        return 1
    stars = load_stars(database)
    results, targets_used, stars_used = evaluate(
        stars, minimum_stars=arguments.minimum_stars, minimum_points=arguments.minimum_points
    )
    separation = measure_separation(stars, arguments.minimum_stars, arguments.minimum_points)
    print(format_report(results, targets_used, stars_used, separation))
    if arguments.output:
        payload = {
            "targets_used": targets_used,
            "stars_used": stars_used,
            "overall_auc": separation.overall_auc,
            "matched_auc": separation.matched_auc,
            "multipliers": [
                {
                    "multiplier": result.multiplier,
                    "flagged": {status.value: result.flagged[status] for status in KnownVariability},
                    "total": {status.value: result.total[status] for status in KnownVariability},
                }
                for result in results
            ],
        }
        with open(arguments.output, "w", encoding="utf-8") as output_file:
            json.dump(payload, output_file, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
