r"""Fit the temperature that turns reference scores into the class probability.

The spectral classifier compares a star's spectrum with the reference
spectra. `type_range_and_class_probability` turns the scores into a
probability for each reference with one number, `TYPE_PROBABILITY_TEMPERATURE`
(T). A reference that fits worse than the best one by a fraction ``c`` of the
best score gets the weight ``exp(-c / T)``. The 68% type range ("Range") and
the class probability ("Confidence") both come from these weights. This
script fits T on the spectra already stored in the library and reports how
well the result holds.

Check first, then read the numbers into the parameter by hand::

    python -m astrometricslib.scripts.calibrate_type_probability_temperature

The script only reports. It writes nothing and never changes a parameter:
copy the fitted value, its coverage and the spectrum count into the comment
and the ``measured_on`` entry of `TYPE_PROBABILITY_TEMPERATURE`. To see how
the old comparison range (4200 to 8000 A) did, run it with
``--maximum-wavelength 8000``; that changes the classifier only inside this
run.

Method
------
1. Every stored response-corrected spectrum is classified again with the
   current classifier, set up as the pipeline sets it up (the line spread of
   the camera, the flux errors, windows left out for emission lines and for
   neighboring stars). Reading the stored scores is not enough, because the
   stored result keeps no score for the references it did not choose, and the
   classifier changes between runs.
2. A spectrum is used when it is *typed* (the classifier names a type, so it
   passed its own match limits) and its star has a *well-graded SIMBAD type*
   (see `is_well_graded_type`).
3. For a trial T, each spectrum gets its 68% range. The range *covers* the
   spectrum when it holds the reference nearest to the SIMBAD type on the
   O-to-M ladder. The fitted T is the one whose coverage is nearest 68%, the
   share a 68% range should hold.
4. Each target is held out in turn: T is fitted on the other targets and the
   range of the held-out target is made with that T. The held-out coverage
   pools these ranges. This is the honest figure, because the fit never saw
   those spectra. Spectra of one target share the night and the instrument
   state, so they are not independent.
5. The class probability is checked by sorting the spectra into four equal
   groups by predicted probability and comparing each group's mean prediction
   with how often the best reference had the SIMBAD class letter. The Brier
   score (mean squared difference between probability and outcome) is given
   next to the Brier score of a constant prediction, the overall rate.

Coverage comes with a Wilson 95% interval, a range for a rate that stays
sensible for small samples.

The script reads the library's catalog and writes nothing there.
"""

import argparse
import math
import re
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

import numpy as np

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.local_catalogs.skiff_types import SkiffCatalog, get_skiff_catalog
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import ladder_position
from astrometricslib.pipelines.spectroscopy.classification_tuning import trial_context
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FALLBACK_RESOLUTION_ELEMENT_ANGSTROM,
    load_line_spread_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.skiff_comparison_type import skiff_type_for_star
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    _CLASS_AND_SUBTYPE,
    MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM,
    REFERENCE_SPECTRAL_TYPES,
    TYPE_PROBABILITY_TEMPERATURE,
    TYPE_RANGE_PROBABILITY,
    classify_spectral_type,
    type_range_and_class_probability,
)
from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import (
    EMISSION_EXCLUSION_HALF_WIDTH_RESOLUTION_ELEMENTS,
    _neighbor_contamination_windows,
)

# The temperatures tried: 0.02 to 3.00 in steps of 0.01. A temperature of 3
# gives every reference with a score within a factor of 4 of the best a
# weight above a third, so a range wider than the whole ladder is already
# reached well below it.
TEMPERATURE_GRID = tuple(round(0.02 + 0.01 * step, 2) for step in range(299))

# The share a 68% range should hold: the same number the range is built for
# (`TYPE_RANGE_PROBABILITY`).
TARGET_COVERAGE = 0.68

# The z value of a 95% interval.
_Z_95 = 1.96

# The number of equal groups the spectra are sorted into to check the class
# probability. Four keeps at least 30 spectra in a group at 120 spectra.
CALIBRATION_BIN_COUNT = 4

# What follows the class letter and subtype of a well-graded type: nothing but
# a luminosity class (roman numerals I to V with a, ab or b), written once.
_LUMINOSITY = r"(?:0|I{1,3}|IV|V)(?:ab|a|b)?"
_WELL_GRADED = re.compile(rf"^[OBAFGKM]\d(?:\.\d)?(?:{_LUMINOSITY})?(?:n|nn|e|p)?$")


@dataclass(frozen=True)
class ScoredSpectrum:
    """One stored spectrum with its scores against the references.

    Parameters
    ----------
    target_id : `str`
        The target the spectrum came from (the unit held out).
    star_id : `str`
        The star's id.
    catalog_type : `str`
        The star's SIMBAD spectral type.
    ranked_types : `list` [`dict`]
        The classifier's ``"ranked_types"``: ``{"spectral_type", "rms"}`` for
        each reference compared.
    """

    target_id: str
    star_id: str
    catalog_type: str
    ranked_types: list[dict[str, object]]


@dataclass(frozen=True)
class CoverageResult:
    """How often the 68% range held the nearest reference, with its interval.

    Parameters
    ----------
    held : `int`
        The spectra whose range held the nearest reference.
    count : `int`
        The spectra tested.
    low, high : `float`
        The Wilson 95% interval of the rate.
    """

    held: int
    count: int
    low: float
    high: float

    @property
    def share(self) -> float:
        """The share of spectra held, from 0 to 1 (NaN for no spectra)."""
        return self.held / self.count if self.count else math.nan


def is_well_graded_type(spectral_type: str | None) -> bool:
    """Say whether a SIMBAD type is exact enough to test a subtype range.

    A well-graded type is a class letter (O, B, A, F, G, K or M), a numeric
    subtype and, optionally, a luminosity class and a one-letter note. So
    ``"A0V"``, ``"K3II"``, ``"B0.5IVe"`` and ``"F7"`` pass. Left out are a
    type with no subtype (``"A"``), an uncertain one (any ``":"`` or
    ``"?"``), a range or blend of types (``"K2I/II"``, ``"A5III-IV"``,
    ``"B1V-B2V"``, ``"M0+IIIvar"``), a metallic-line or other composite
    entry (``"AmF5"``, ``"kA2hA6mF0"``) and a type off the O-to-M ladder.
    The notes kept are ``n`` (broad lines), ``e`` (emission) and ``p``
    (peculiar): the classifier handles an emission star on its own path, so it
    is part of what the probability must cover.

    Parameters
    ----------
    spectral_type : `str`, optional
        A SIMBAD spectral type.

    Returns
    -------
    well_graded : `bool`
        `True` when the type has a class letter and subtype and nothing
        uncertain or mixed.
    """
    return bool(spectral_type) and _WELL_GRADED.match(spectral_type.strip()) is not None


def nearest_reference_index(spectral_type: str) -> int | None:
    """Find the reference nearest to a type on the O-to-M ladder.

    Parameters
    ----------
    spectral_type : `str`
        A type such as ``"K3II"``.

    Returns
    -------
    index : `int` or `None`
        The index into `REFERENCE_SPECTRAL_TYPES` of the reference whose
        ladder position is nearest (the earlier one on a tie), or `None`
        when the type is off the ladder.
    """
    position = ladder_position(spectral_type)
    if position is None:
        return None
    distances = [abs(ladder_position(label) - position) for label in REFERENCE_SPECTRAL_TYPES]
    return int(np.argmin(distances))


def _range_indices(type_range: tuple[str, str]) -> tuple[int, int]:
    """Turn a type range into the first and last reference index it spans.

    Parameters
    ----------
    type_range : `tuple` [`str`, `str`]
        The range from `type_range_and_class_probability`, such as
        ``("A0", "A5")``.

    Returns
    -------
    first, last : `tuple` [`int`, `int`]
        The indices into `REFERENCE_SPECTRAL_TYPES` of the first and last
        reference the range names.
    """
    names = [_CLASS_AND_SUBTYPE.match(label).group(0) for label in REFERENCE_SPECTRAL_TYPES]  # type: ignore[union-attr]
    return names.index(type_range[0]), names.index(type_range[1])


def wilson_interval(held: int, count: int, z: float = _Z_95) -> tuple[float, float]:
    """Give the Wilson score interval of a rate.

    Parameters
    ----------
    held : `int`
        The number of successes.
    count : `int`
        The number of trials.
    z : `float`, optional
        The number of standard deviations (1.96 for 95%).

    Returns
    -------
    low, high : `tuple` [`float`, `float`]
        The ends of the interval, from 0 to 1. NaN for no trials.
    """
    if count == 0:
        return math.nan, math.nan
    rate = held / count
    denominator = 1.0 + z * z / count
    centre = (rate + z * z / (2.0 * count)) / denominator
    half = z * math.sqrt(rate * (1.0 - rate) / count + z * z / (4.0 * count * count)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def _evaluate(spectra: Sequence[ScoredSpectrum], temperature: float) -> list[tuple[bool, float | None, bool]]:
    """Make the range and class probability of each spectrum at one T.

    Parameters
    ----------
    spectra : `Sequence` [`ScoredSpectrum`]
        The spectra, with well-graded SIMBAD types.
    temperature : `float`
        The trial value of `TYPE_PROBABILITY_TEMPERATURE`.

    Returns
    -------
    outcomes : `list` [`tuple` [`bool`, `float` or `None`, `bool`]]
        For each spectrum: whether the 68% range holds the reference nearest
        the SIMBAD type, the class probability, and whether the best
        reference has the SIMBAD class letter.
    """
    outcomes: list[tuple[bool, float | None, bool]] = []
    with trial_context({TYPE_PROBABILITY_TEMPERATURE.name: temperature}):
        for spectrum in spectra:
            type_range, probability = type_range_and_class_probability(spectrum.ranked_types)
            nearest = nearest_reference_index(spectrum.catalog_type)
            if type_range is None or nearest is None:
                outcomes.append((False, None, False))
                continue
            first, last = _range_indices(type_range)
            scored = [
                (float(entry["rms"]), str(entry["spectral_type"]))
                for entry in spectrum.ranked_types
                if isinstance(entry.get("rms"), int | float) and math.isfinite(float(entry["rms"]))
            ]
            best_label = min(scored)[1]
            letter_right = best_label[0] == spectrum.catalog_type.strip().upper()[0]
            outcomes.append((first <= nearest <= last, probability, letter_right))
    return outcomes


def coverage(spectra: Sequence[ScoredSpectrum], temperature: float) -> CoverageResult:
    """Count how often the 68% range holds the nearest reference at one T.

    Parameters
    ----------
    spectra : `Sequence` [`ScoredSpectrum`]
        The spectra, with well-graded SIMBAD types.
    temperature : `float`
        The trial value of `TYPE_PROBABILITY_TEMPERATURE`.

    Returns
    -------
    result : `CoverageResult`
        The count, the number held and the Wilson 95% interval.
    """
    held = sum(1 for outcome in _evaluate(spectra, temperature) if outcome[0])
    low, high = wilson_interval(held, len(spectra))
    return CoverageResult(held=held, count=len(spectra), low=low, high=high)


def fit_temperature(
    spectra: Sequence[ScoredSpectrum],
    grid: Sequence[float] = TEMPERATURE_GRID,
    target: float = TARGET_COVERAGE,
) -> float:
    """Find the T whose 68% range holds the nearest reference 68% of the time.

    A larger T never narrows a range, so the coverage grows with T. The
    chosen T is the grid value with the coverage nearest the target; when
    several grid values tie, the middle one is taken.

    Parameters
    ----------
    spectra : `Sequence` [`ScoredSpectrum`]
        The spectra to fit on.
    grid : `Sequence` [`float`], optional
        The temperatures to try.
    target : `float`, optional
        The coverage to reach.

    Returns
    -------
    temperature : `float`
        The fitted T, a value of `grid`.
    """
    shares = [coverage(spectra, value).share for value in grid]
    errors = [abs(share - target) for share in shares]
    best = min(errors)
    tied = [value for value, error in zip(grid, errors, strict=True) if error <= best + 1e-12]
    return float(tied[len(tied) // 2])


def held_out_fit(
    spectra: Sequence[ScoredSpectrum],
    fitter: Callable[[Sequence[ScoredSpectrum]], float] = fit_temperature,
) -> tuple[dict[str, float], CoverageResult]:
    """Fit T with each target held out and pool the held-out coverage.

    Parameters
    ----------
    spectra : `Sequence` [`ScoredSpectrum`]
        The spectra, with well-graded SIMBAD types.
    fitter : `Callable`, optional
        Gives the T for a list of spectra. Defaults to `fit_temperature`.

    Returns
    -------
    temperature_by_target : `dict` [`str`, `float`]
        The T fitted without each target.
    result : `CoverageResult`
        The coverage of every spectrum's range, made with the T fitted
        without its own target.
    """
    targets = sorted({spectrum.target_id for spectrum in spectra})
    temperature_by_target: dict[str, float] = {}
    held = 0
    count = 0
    for target in targets:
        training = [spectrum for spectrum in spectra if spectrum.target_id != target]
        testing = [spectrum for spectrum in spectra if spectrum.target_id == target]
        if not training:
            continue
        temperature = fitter(training)
        temperature_by_target[target] = temperature
        pooled = coverage(testing, temperature)
        held += pooled.held
        count += pooled.count
    low, high = wilson_interval(held, count)
    return temperature_by_target, CoverageResult(held=held, count=count, low=low, high=high)


def calibration(
    spectra: Sequence[ScoredSpectrum], temperature: float, bin_count: int = CALIBRATION_BIN_COUNT
) -> dict[str, Any]:
    """Check the class probability against how often the class letter is right.

    Parameters
    ----------
    spectra : `Sequence` [`ScoredSpectrum`]
        The spectra, with well-graded SIMBAD types.
    temperature : `float`
        The value of `TYPE_PROBABILITY_TEMPERATURE` to test.
    bin_count : `int`, optional
        How many equal groups to sort the spectra into.

    Returns
    -------
    result : `dict`
        ``bins``: for each group (lowest probability first) the count, the
        mean predicted probability and the observed share with the right
        class letter. ``brier``: the Brier score of the probability.
        ``brier_constant``: the Brier score of predicting the overall rate.
        ``rate``: the overall rate. Empty when no spectrum has a probability.
    """
    rows = [
        (probability, right)
        for _, probability, right in _evaluate(spectra, temperature)
        if probability is not None
    ]
    if not rows:
        return {"bins": [], "brier": math.nan, "brier_constant": math.nan, "rate": math.nan}
    rows.sort(key=lambda row: row[0])
    probabilities = np.array([row[0] for row in rows])
    outcomes = np.array([float(row[1]) for row in rows])
    rate = float(outcomes.mean())
    bins = [
        {
            "count": len(group),
            "predicted": float(probabilities[group].mean()),
            "observed": float(outcomes[group].mean()),
        }
        for group in np.array_split(np.arange(len(rows)), bin_count)
        if len(group)
    ]
    return {
        "bins": bins,
        "brier": float(np.mean((probabilities - outcomes) ** 2)),
        "brier_constant": float(np.mean((rate - outcomes) ** 2)),
        "rate": rate,
    }


def score_stored_spectra(
    catalog_access: Any, camera: str, skiff: SkiffCatalog | None = None
) -> tuple[list[ScoredSpectrum], dict[str, int]]:
    """Classify every stored spectrum again and keep its scores.

    The classifier is set up as the pipeline sets it up (see
    `analyze_spectrum`): the camera's line spread, the flux errors, and
    windows left out for detected emission lines and for flagged neighbor
    contamination.

    Parameters
    ----------
    catalog_access : `CatalogAccess`
        Lists and loads the library's stars.
    camera : `str`
        The camera name, for its line spread.
    skiff : `SkiffCatalog`, optional
        When given, a star with no catalog type takes Skiff's type for the
        star at its position (see `skiff_type_for_star`).

    Returns
    -------
    spectra : `list` [`ScoredSpectrum`]
        One for each response-corrected spectrum that the classifier typed
        and whose star has a well-graded catalog type.
    counts : `dict` [`str`, `int`]
        How many spectra were seen, response-corrected, typed, well graded
        and, of those, taken from Skiff.
    """
    profile = load_line_spread_profile(camera)
    fallback = resolve(FALLBACK_RESOLUTION_ELEMENT_ANGSTROM).value
    half_elements = resolve(EMISSION_EXCLUSION_HALF_WIDTH_RESOLUTION_ELEMENTS).value
    counts = {"stored": 0, "response_corrected": 0, "typed": 0, "well_graded": 0, "from_skiff": 0}
    spectra: list[ScoredSpectrum] = []
    star_ids = [summary.id for summary in catalog_access.list_star_summaries() if summary.has_spectra]
    for start in range(0, len(star_ids), 200):
        for star in catalog_access.get_by_ids("stellar_catalog", star_ids[start : start + 200]):
            catalog_type = (star.catalog.spectral_type if star.catalog is not None else None) or ""
            from_skiff = False
            if not catalog_type and skiff is not None:
                catalog_type = skiff_type_for_star(star, skiff)
                from_skiff = bool(catalog_type)
            for spectrum in star.spectra:
                counts["stored"] += 1
                data = spectrum.data
                if not data.meta.get("is_response_corrected", False):
                    continue
                counts["response_corrected"] += 1
                wavelength = np.asarray(data.spectral_axis.value, dtype=float)
                flux = np.asarray(data.flux.value, dtype=float)
                errors = None if data.uncertainty is None else np.asarray(data.uncertainty.array, dtype=float)
                keep = np.isfinite(wavelength) & np.isfinite(flux)
                if data.mask is not None:
                    keep &= ~np.asarray(data.mask, dtype=bool)
                resolution = spectrum.extraction.resolution_element_angstrom or fallback
                windows: list[tuple[float, float]] = []
                for feature in spectrum.features:
                    centre = feature["measured_wavelength"]
                    centre = float(getattr(centre, "value", centre))
                    if (
                        str(feature["line_type"]) == "emission"
                        and str(feature["verdict"]) in ("detected", "possible")
                        and math.isfinite(centre)
                    ):
                        windows.append((
                            centre - half_elements * resolution,
                            centre + half_elements * resolution,
                        ))
                windows += _neighbor_contamination_windows(
                    spectrum.extraction.possible_neighbor_contamination
                )
                result = classify_spectral_type(
                    wavelength[keep],
                    flux[keep],
                    resolution_element_angstrom=resolution,
                    excluded_windows_angstrom=windows,
                    resolution_profile=profile,
                    intensity_errors=None if errors is None else errors[keep],
                )
                if result["spectral_type"] == "Unknown" or not result["ranked_types"]:
                    continue
                counts["typed"] += 1
                if not is_well_graded_type(catalog_type):
                    continue
                counts["well_graded"] += 1
                counts["from_skiff"] += int(from_skiff)
                spectra.append(
                    ScoredSpectrum(
                        target_id=str(spectrum.target_id),
                        star_id=str(star.id),
                        catalog_type=catalog_type,
                        ranked_types=[
                            {"spectral_type": entry["spectral_type"], "rms": entry["rms"]}
                            for entry in result["ranked_types"]
                        ],
                    )
                )
    return spectra, counts


def format_report(
    spectra: Sequence[ScoredSpectrum],
    counts: dict[str, int],
    maximum_wavelength: float,
    grid: Sequence[float] = TEMPERATURE_GRID,
) -> str:
    """Fit T and write the report.

    Parameters
    ----------
    spectra : `Sequence` [`ScoredSpectrum`]
        The typed spectra with a well-graded SIMBAD type.
    counts : `dict` [`str`, `int`]
        The spectrum counts from `score_stored_spectra`.
    maximum_wavelength : `float`
        The comparison limit in force, in Angstroms, for the heading.
    grid : `Sequence` [`float`], optional
        The temperatures to try.

    Returns
    -------
    text : `str`
        The report.
    """
    current = resolve(TYPE_PROBABILITY_TEMPERATURE).value
    lines = [
        f"Comparison range upper limit: {maximum_wavelength:g} A",
        f"Spectra: {counts['stored']} stored, {counts['response_corrected']} response-corrected, "
        f"{counts['typed']} typed, {counts['well_graded']} with a well-graded catalog type "
        f"({counts['from_skiff']} of them from Skiff)",
    ]
    by_target: dict[str, int] = defaultdict(int)
    for spectrum in spectra:
        by_target[spectrum.target_id] += 1
    lines.append("By target: " + ", ".join(f"{name} {number}" for name, number in sorted(by_target.items())))
    if len(by_target) < 2 or not spectra:
        lines.append("Too few spectra or targets to fit T.")
        return "\n".join(lines)
    fitted = fit_temperature(spectra, grid)
    temperature_by_target, held_out = held_out_fit(spectra, lambda training: fit_temperature(training, grid))
    lines.append(f"Range probability {resolve(TYPE_RANGE_PROBABILITY).value:.2f}; T in force {current:g}")
    lines.append(f"Fitted T on all spectra: {fitted:.2f}")
    values = sorted(temperature_by_target.values())
    lines.append(
        f"Fitted T with each target held out: {values[0]:.2f} to {values[-1]:.2f}, median "
        f"{values[len(values) // 2]:.2f} ("
        + ", ".join(f"{name} out {value:.2f}" for name, value in sorted(temperature_by_target.items()))
        + ")"
    )
    for label, value in (("in force", current), ("fitted", fitted)):
        result = coverage(spectra, value)
        lines.append(
            f"Coverage at T = {value:g} ({label}): {result.share:.0%} ({result.low:.0%}-{result.high:.0%}), "
            f"{result.held} of {result.count}"
        )
        check = calibration(spectra, value)
        lines.append(
            "  class probability, predicted vs observed: "
            + ", ".join(
                f"{group['predicted']:.2f} vs {group['observed']:.2f} (n={group['count']})"
                for group in check["bins"]
            )
            + f"; Brier {check['brier']:.3f} against {check['brier_constant']:.3f} for a constant rate"
        )
    lines.append(
        f"Held-out coverage: {held_out.share:.0%} ({held_out.low:.0%}-{held_out.high:.0%}), "
        f"{held_out.held} of {held_out.count}"
    )
    return "\n".join(lines)


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        Parser with the optional comparison limit.
    """
    parser = argparse.ArgumentParser(
        prog="calibrate_type_probability_temperature",
        description="Fit the type-probability temperature on the stored spectra and report it.",
    )
    parser.add_argument(
        "--skiff",
        action="store_true",
        help="Give a star with no catalog type the type Skiff lists for it (the offline catalog).",
    )
    parser.add_argument(
        "--maximum-wavelength",
        type=float,
        default=None,
        help="Compare spectra only up to this wavelength (A) in this run. Default: the declared value.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the fit from the command line.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success, ``1`` when no spectrum could be used.
    """
    arguments = _build_argument_parser().parse_args(argv)
    astrometrics = Astrometrics()
    camera = astrometrics.config.get_primary_camera_name()
    context = (
        nullcontext()
        if arguments.maximum_wavelength is None
        else trial_context({MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM.name: arguments.maximum_wavelength})
    )
    with context:
        limit = resolve(MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM).value
        skiff = get_skiff_catalog() if arguments.skiff else None
        if arguments.skiff and skiff is None:
            print("The Skiff catalog is not on the disk.")
            return 1
        spectra, counts = score_stored_spectra(astrometrics._catalog_access, camera, skiff)
        print(format_report(spectra, counts, limit))
    return 0 if spectra else 1


if __name__ == "__main__":
    sys.exit(main())
