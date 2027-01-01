"""Purpose: Write the rows of the validation notebook's plain tables.

Description: Turning numbers into table cells is only formatting, so it sits
here and the notebook's cells stay short. Nothing here computes an equation.
"""

from typing import Any

import numpy as np
from astropy.table import Table

LABELS = {
    "a_planck": "A star, blackbody",
    "a_star": "A star, model atmosphere",
    "emission": "A star, bright H-alpha",
    "g_star": "G star",
    "k_star": "K star",
    "variable": "A star that varies",
}


def _width(value: float) -> str:
    """Write a line's made-up width.

    Returns
    -------
    text : `str`
        "none" when the star has no such line.
    """
    return "none" if value == 0 else f"{value:+.1f}"


def number_rows(numbers: Table) -> list[list[str]]:
    """Write every number the frames are made with, the measured ones first.

    Parameters
    ----------
    numbers : `astropy.table.Table`
        The numbers.

    Returns
    -------
    rows : `list` [`list` [`str`]]
        One row per number.
    """
    order = {"measured": 0, "datasheet": 1, "published": 2, "assumed": 3}

    def cells(row: Any) -> list[str]:
        """Write one number's row.

        Returns
        -------
        cells : `list` [`str`]
            The row's cells.
        """
        value = np.ma.filled(row["value"], np.nan)
        words = [row[name] for name in ("unit", "kind", "source")]
        return [str(row["quantity"]), "" if not np.isfinite(value) else f"{value:.4g}"] + [
            "" if np.ma.is_masked(word) else str(word) for word in words
        ]

    return [cells(row) for row in sorted(numbers, key=lambda row: order[row["kind"]])]


def noise_rows(noise: Table) -> list[list[str]]:
    """Write what noise changes in each judged star.

    Parameters
    ----------
    noise : `astropy.table.Table`
        The stored comparison of noiseless and noisy runs.

    Returns
    -------
    rows : `list` [`list` [`str`]]
        One row per star.
    """
    return [
        [
            LABELS[row["role"]],
            str(row["class_noiseless"]),
            str(row["class_noisy"]),
            f"{row['method_rms']:.3f}",
            f"{row['pull_mean']:+.2f}",
            f"{row['pull_std']:.2f}",
        ]
        for row in noise
    ]


def four_rows(stars: list) -> list[list[str]]:
    """Write the truth of the followed stars.

    Parameters
    ----------
    stars : `list`
        The rows of the truth table.

    Returns
    -------
    rows : `list` [`list` [`str`]]
        One row per star.
    """
    return [
        [LABELS[star["role"]], f"{star['temperature_k']:.0f}"]
        + [_width(star[name]) for name in ("halpha_ew", "hbeta_ew", "hgamma_ew")]
        for star in stars
    ]


def answer_rows(chosen: dict, answers: dict) -> list[list[str]]:
    """Write each followed star's class and widths.

    Each width cell gives what was put in, what the pipeline's measuring
    gives on a perfect picture, and what it found.

    Parameters
    ----------
    chosen : `dict`
        The truth row of each star by role.
    answers : `dict`
        Each star's story by role.

    Returns
    -------
    rows : `list` [`list` [`str`]]
        One row per star.
    """
    classes = {"emission": "Ae", "a_star": "A", "a_planck": "A", "k_star": "K"}
    rows = []
    for role, star in chosen.items():
        answer = answers[role]
        row = [LABELS[star["role"]], classes[role], answer["found_class"]]
        given = {name: (width, seen) for name, width, seen in answer["given"]}
        for name in ("H-alpha", "H-beta", "H-gamma"):
            width, seen = given[name]
            back = f"{width:+.1f}" if seen else "not found"
            perfect = _width(answer["perfect"][name])
            row.append(f"{_width(answer['put'][name])} / {perfect} / {back}")
        rows.append(row)
    return rows


def error_rows(bars: Table) -> list[list[str]]:
    """Write each star's stated error over its real scatter.

    Parameters
    ----------
    bars : `astropy.table.Table`
        The stored comparison.

    Returns
    -------
    rows : `list` [`list` [`str`]]
        One row per star.
    """
    return [
        [LABELS[row["role"]], f"{row['blue']:.2f}", f"{row['middle']:.2f}", f"{row['red']:.2f}"]
        for row in bars
    ]


def width_rows(runs: Table) -> list[list[str]]:
    """Compare the widths of the A stars' dark lines over the runs.

    Parameters
    ----------
    runs : `astropy.table.Table`
        The stored lines of every run.

    Returns
    -------
    rows : `list` [`list` [`str`]]
        One row per way of measuring and line.
    """
    rows = []
    for method, label in (("app", "Pipeline"), ("fit", "Separate fit")):
        for line in ("H-gamma", "H-beta", "H-alpha"):
            use = np.isin(runs["role"], ["a_planck", "a_star", "emission"]) & (runs["line"] == line)
            use &= (runs["put_w"] > 0) & np.isfinite(runs[f"{method}_w"]) & (runs[f"{method}_w_err"] > 0)
            # The separate fit knows the made shape; the pipeline's table is
            # compared with what it gives on a perfect picture.
            reference = "put_w" if method == "fit" else "exact_w"
            off = np.asarray(runs[f"{method}_w"][use] - runs[reference][use])
            pull = off / np.asarray(runs[f"{method}_w_err"][use])
            spread = f"{pull.std(ddof=1):.2f}"
            rows.append([label, line, f"{np.median(off):+.1f}", f"{pull.mean():+.2f}", spread])
    return rows
