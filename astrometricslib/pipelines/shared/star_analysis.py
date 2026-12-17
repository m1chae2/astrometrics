"""Purpose: Boil a star's stored analysis down to the facts a person reads.

Description: A star record can hold a whole spectrum and a light curve with
thousands of numbers. The Astronomy Manager shows only what they mean: the
star's own spectral type and how well it matched, the absorption features
and emission lines that were found, and whether the brightness repeats. This
module builds that same short summary from a `StellarObject`, so a client
that cannot draw a plot can still read the result. It also holds the
spectral-class grouping the Astronomy Manager's class browser uses.

The wording of each verdict follows the app's own tests: a feature or cycle
is "detected" or "possible" by the false-alarm probability the pipeline
recorded, and nothing is re-measured here. The summary reads the star's new
records only: its spectrum and classification, its light curve and its
variability results, and the catalog values for the catalog's type.
"""

from typing import Any

import astropy.units as u
import numpy as np

from astrometricslib.models.stellar_source import class_letter_steps_between
from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY

SPECTRAL_CLASS_LABELS: dict[str, str] = {
    "O": "Blue supergiants",
    "B": "Blue giants",
    "A": "White stars",
    "F": "Yellow-white stars",
    "G": "Yellow dwarfs",
    "K": "Orange dwarfs",
    "M": "Red dwarfs",
    "C": "Carbon stars",
    "W": "Wolf-Rayet stars",
}
"""The spectral classes the class browser shows, and short descriptions."""

SPECTRAL_CLASS_ALIASES: dict[str, str] = {"R": "C", "N": "C"}
"""R and N are older names for carbon stars, which are now class C."""

TOP_CANDIDATES = 3
"""How many closest reference types are listed."""

MAXIMUM_ROWS_PER_LIST = 12
"""Most features or lines listed for one star."""


def spectral_class_letter(spectral_type: str) -> str:
    """Reduce a catalog spectral type to its class letter.

    Parameters
    ----------
    spectral_type : `str`
        A type such as ``"G2V"``.

    Returns
    -------
    letter : `str`
        The class letter ("R" and "N" become "C"), or an empty string when
        the type is empty, "Unknown", or not a class the browser shows.
    """
    trimmed = (spectral_type or "").strip()
    if not trimmed or trimmed.lower() == "unknown":
        return ""
    letter = trimmed[0].upper()
    if not letter.isalpha():
        return ""
    letter = SPECTRAL_CLASS_ALIASES.get(letter, letter)
    return letter if letter in SPECTRAL_CLASS_LABELS else ""


def _round(value: Any, digits: int = 3) -> Any:
    """Round a number, leaving `None` and non-numbers alone.

    Returns
    -------
    value : `Any`
        The rounded number or the original.
    """
    return (
        round(float(value), digits)
        if isinstance(value, int | float) and not isinstance(value, bool)
        else value
    )


def _plain(value: Any) -> Any:
    """Turn a model into a plain dict, or give back what was passed.

    Returns
    -------
    plain : `Any`
        A dict for a model, otherwise the value unchanged.
    """
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def _entry_value(entry: Any) -> float | None:
    """Read the number of a quality entry.

    Parameters
    ----------
    entry : `QualityEntry` or `None`
        One quality metric of a spectrum.

    Returns
    -------
    value : `float` or `None`
        The entry's value, or `None` when the metric was not recorded.
    """
    return None if entry is None else entry.value


def _number(value: Any) -> float | None:
    """Turn a table value into a plain float, giving `None` for NaN or masked.

    Parameters
    ----------
    value : `Any`
        A table cell, possibly a quantity.

    Returns
    -------
    number : `float` or `None`
        The number, or `None` when it is missing.
    """
    if value is None or np.ma.is_masked(value):
        return None
    number = float(getattr(value, "value", value))
    return number if np.isfinite(number) else None


def _feature_rows(spectrum: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split a spectrum's tested lines into dips and emission lines.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The spectrum.

    Returns
    -------
    features : `list` [`dict`]
        The absorption dips and bands with a verdict other than not seen.
    lines : `list` [`dict`]
        The emission lines that are detected or unclear.
    """
    features: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    for row in spectrum.features:
        verdict = str(row["verdict"])
        kind = str(row["line_type"])
        if kind == "emission":
            if verdict in ("detected", "unclear", "possible"):
                lines.append({
                    "line": str(row["name"]),
                    "verdict": verdict,
                    "significance": _round(_number(row["significance"]), 1),
                })
        elif verdict not in ("not_detected", "not_covered", "not_seen"):
            depth = _number(row["depth"])
            features.append({
                "feature": str(row["name"]),
                "kind": kind,
                "verdict": verdict,
                # A feature with no verdict (`not_measurable`) may have no
                # depth; it is shown as missing, not as 0%.
                "depth_percent": _round(None if depth is None else 100.0 * depth, 1),
                "p_value": _round(_number(row["p_value"]), 4),
                "flags": [flag for flag in str(row["_flags"]).split(",") if flag],
            })
    return features, lines


def _spectrum_summary(star: Any) -> dict[str, Any] | None:
    """Summarize a star's best spectrum and what was found in it.

    Parameters
    ----------
    star : `StellarObject`
        The star, with its stored spectra and catalog values.

    Returns
    -------
    summary : `dict` [`str`, `Any`] or `None`
        The star's own type with its match numbers (the RMS and the two
        gaps), the steps between that type and the catalog type, features,
        lines and quality notes. It states no verdict: whether a match is
        poor or a gap too small is the quality advisory's statement. `None`
        when the star has no spectrum.
    """
    spectrum = star.spectrum
    if spectrum is None:
        return None
    wavelengths = np.asarray(spectrum.data.spectral_axis.to_value(u.AA), dtype=float)
    classification = spectrum.classification
    extraction = spectrum.extraction
    quality = spectrum.quality
    own_type = classification.spectral_type or ""
    rms = _entry_value(quality.classification_rms)
    catalog_type = star.catalog.spectral_type if star.catalog is not None else None
    steps_between = class_letter_steps_between(own_type, catalog_type or "")
    features, lines = _feature_rows(spectrum)
    widths = [width for width in _trail_widths(spectrum) if width]
    return {
        "points": int(wavelengths.size),
        "wavelength_range_angstrom": [round(float(wavelengths.min())), round(float(wavelengths.max()))]
        if wavelengths.size
        else None,
        "requested_range_angstrom": extraction.requested_wavelength_range_angstrom,
        "valid_fraction": _round(extraction.valid_fraction),
        "own_spectral_type": own_type,
        "own_type_percent_off": _round(None if rms is None else rms * 100.0, 1),
        "note": classification.reason,
        "rms_gap_to_second_best": _round(_entry_value(quality.rms_gap_to_second_best), 3),
        "rms_gap_to_next_class": _round(_entry_value(quality.rms_gap_to_next_class), 3),
        "catalog_type_steps_apart": None if steps_between is None else abs(steps_between),
        "emission_line_source": classification.is_emission_source,
        "emission_lines": lines[:MAXIMUM_ROWS_PER_LIST],
        "absorption_features": features[:MAXIMUM_ROWS_PER_LIST],
        "dispersion_angle_degrees": _round(extraction.dispersion_angle_deg, 2),
        "median_trail_width_px": _round(sorted(widths)[len(widths) // 2], 2) if widths else None,
        "neighbor_wing_status": extraction.neighbor_wing_status,
        "neighbor_share_estimate": _round(extraction.neighbor_share_estimate, 3),
        "neighbor_overlap_count": extraction.neighbor_overlap_count,
        "possible_neighbor_contamination": extraction.possible_neighbor_contamination,
        "catalog_comparison": _plain(quality.catalog_comparison),
    }


def _trail_widths(spectrum: Any) -> list[float]:
    """Read the width of the trail along a spectrum, if it was kept.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The spectrum.

    Returns
    -------
    widths : `list` [`float`]
        The widths in pixels, or an empty list when none were kept.
    """
    arrays = spectrum.data.meta.get(EXTRA_ARRAYS_KEY) or {}
    widths = arrays.get("TRAIL_WIDTH")
    if widths is None:
        return []
    return [float(width) for width in np.asarray(widths, dtype=float) if np.isfinite(width)]


def _search_note(record: Any) -> str | None:
    """Join the notes of a period or transit search into one sentence.

    Parameters
    ----------
    record : `Periodogram` or `TransitCandidate`
        The search result.

    Returns
    -------
    note : `str` or `None`
        The notes, or `None` when there are none.
    """
    return " ".join(record.notes) or None


def _photometry_summary(star: Any) -> dict[str, Any]:
    """Summarize a star's light curve and the repeating patterns found in it.

    Parameters
    ----------
    star : `StellarObject`
        The star, with its light curve and variability records.

    Returns
    -------
    summary : `dict` [`str`, `Any`]
        How many measurements, the time span, the scatter, and the cycle
        and repeating-dip verdicts with their false-alarm probabilities.
    """
    light_curve = star.light_curve
    count = 0 if light_curve is None else len(light_curve)
    summary = star.photometry
    judged = max(star.variability, key=lambda record: record.point_count, default=None)
    cycle = None if judged is None else judged.periodogram
    dips = None if judged is None else judged.transit_candidate
    coefficient = None if judged is None else judged.coefficient_of_variation
    first = last = None
    saturated = 0
    if count:
        stamps = light_curve.time.to_datetime()
        first, last = stamps[0].isoformat(), stamps[-1].isoformat()
        saturated = int(np.count_nonzero(np.asarray(light_curve["saturated"], dtype=bool)))
    return {
        "points": count,
        "first": first,
        "last": last,
        "saturated_points": saturated,
        "light_curve_withheld_reason": None if summary is None else summary.reason,
        "mean_flux": _round(None if summary is None else _number(summary.mean_flux), 1),
        "scatter_percent": _round(None if coefficient is None else coefficient * 100.0, 1),
        "smooth_cycle": {
            "verdict": cycle.verdict,
            "period_days": _round(cycle.best_period_days, 5),
            "false_alarm_probability": _round(cycle.false_alarm_probability, 4),
            "cycles_observed": _round(cycle.cycles_observed, 1),
            "note": _search_note(cycle),
        }
        if cycle is not None
        else None,
        "repeating_dips": {
            "verdict": dips.verdict,
            "period_days": _round(dips.period_days, 5),
            "depth_mag": _round(dips.transit_depth_mag, 3),
            "duration_hours": _round(dips.transit_duration_hours, 2),
            "dips_seen": dips.transit_count,
            "false_alarm_probability": _round(dips.false_alarm_probability, 4),
            "note": _search_note(dips),
        }
        if dips is not None
        else None,
        "quality": None if summary is None else _plain(summary.quality),
    }


def summarize_star(star: Any) -> dict[str, Any]:
    """Describe one star and its stored analysis in a short record.

    Parameters
    ----------
    star : `StellarObject`
        The star, with whatever light curve and spectra it holds.

    Returns
    -------
    summary : `dict` [`str`, `Any`]
        Identity, our measured position, the catalog's magnitude and type;
        then ``spectrum`` and ``photometry`` summaries (each `None` if the
        star has none). No arrays are included, so the record is about a
        kilobyte.
    """
    catalog = star.catalog
    icrs = None if star.sky is None else star.sky.icrs
    return {
        "id": star.id,
        "name": star.name,
        "ra": _round(None if icrs is None else float(icrs.ra.deg), 5),
        "dec": _round(None if icrs is None else float(icrs.dec.deg), 5),
        "magnitude": _round(None if catalog is None else catalog.mag, 2),
        "b_minus_v": _round(None if catalog is None else catalog.b_minus_v, 2),
        "catalog_spectral_type": "" if catalog is None else catalog.spectral_type or "",
        "catalog_identified": catalog is not None,
        "catalog_match_quality": None if catalog is None else _plain(catalog.quality),
        "target_ids": list(star.target_ids or []),
        "spectrum": _spectrum_summary(star),
        "photometry": _photometry_summary(star) if star._holds_part("light_curve") else None,
    }
