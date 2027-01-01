"""Purpose: Draw a star's story, from its starlight to the pipeline's answer.

Description: Four plots that share one wavelength axis: the light the star
sends out, what the air and the camera add to it, what the camera records, and
what the pipeline gives back. The first plot plus every line of the second
gives the third, point by point. Each color keeps one meaning in all plots,
and the colors can be told apart by color-blind readers (the Okabe-Ito set,
with gray for the neighbor stars).
"""

from typing import Any

import matplotlib.pyplot as plt
import numpy as np

IDEAL, RECORDED, GIVEN, RANDOM = "#000000", "#009E73", "#CC79A7", "#E69F00"
SENSITIVITY, SCALE, BLUR, NEIGHBOR = "#0072B2", "#56B4E9", "#D55E00", "#666666"
LINE_WAVELENGTHS = {"H-gamma": 4340.5, "H-beta": 4861.3, "H-alpha": 6562.8}
_AIR_LABELS = (("O₂", 6880.0), ("water", 7240.0), ("O₂", 7620.0))
_SPAN = (4000.0, 8000.0)
_LABEL_BOX = {"facecolor": "white", "edgecolor": "none", "pad": 1.5}
_STYLE = {"figure.dpi": 72, "font.size": 14, "axes.titlesize": 17, "axes.titleweight": "bold"}


def _visible(wavelength: np.ndarray) -> np.ndarray:
    """Mark the samples inside the plotted wavelengths.

    Returns
    -------
    visible : `numpy.ndarray`
        One `bool` per sample.
    """
    return (wavelength >= _SPAN[0]) & (wavelength <= _SPAN[1])


def _mark_lines(axis: Any, labels: dict[str, str], top: float, color: str) -> None:
    """Draw a dotted line at each hydrogen line with a label above it."""
    for name, text in labels.items():
        axis.axvline(LINE_WAVELENGTHS[name], color="0.75", lw=1.0, ls=":", zorder=0)
        axis.text(
            LINE_WAVELENGTHS[name],
            0.97 * top,
            f"{name}\n{text}",
            ha="center",
            va="top",
            fontsize=13,
            color=color,
            bbox=_LABEL_BOX,
        )


def _starlight(axis: Any, pieces: dict, put: dict[str, float]) -> None:
    """Draw plot 1, the light the star sends out."""
    fine, ideal = pieces["fine"], pieces["ideal"]
    axis.plot(fine, ideal, color=IDEAL, lw=1.6)
    top = 1.6 * float(np.max(ideal[_visible(fine)]))
    axis.set_ylim(0.0, top)
    labels = {
        name: f"{abs(width):.1f} Å\n{'bright' if width < 0 else 'dark'}"
        for name, width in put.items()
        if width
    }
    _mark_lines(axis, labels, top, IDEAL)
    if not labels:
        axis.text(6000.0, 0.92 * top, "no hydrogen lines were put in", ha="center", va="top")
    axis.set_title("1. The star sends out this light")
    axis.set_ylabel("counts per pixel")


def _smooth_additions(axis: Any, pieces: dict) -> None:
    """Draw the smooth parts of plot 2: sensitivity, air and stack scale."""
    wavelength = pieces["wavelength"]
    axis.axhline(0.0, color="0.6", lw=0.8)
    axis.plot(wavelength, pieces["sensitivity_air"], color=SENSITIVITY, lw=1.6)
    axis.plot(wavelength, pieces["stack_scale"], color=SCALE, lw=1.6)
    shown = _visible(wavelength)
    low = float(np.min(pieces["sensitivity_air"][shown]))
    high = float(np.max(pieces["stack_scale"][shown]))
    span = high - low
    axis.set_ylim(low - 0.08 * span, high + 0.45 * span)
    for text, band in _AIR_LABELS:
        value = float(np.interp(band, wavelength, pieces["sensitivity_air"]))
        axis.annotate(
            text,
            (band, value),
            (band, value - 0.2 * span),
            ha="center",
            va="top",
            fontsize=12,
            color=SENSITIVITY,
            arrowprops={"arrowstyle": "-", "color": SENSITIVITY, "lw": 0.8},
        )
    factor = 1.0 + float(np.sum(pieces["stack_scale"][shown])) / float(
        np.sum((pieces["recorded"] - pieces["random"] - pieces["stack_scale"])[shown])
    )
    axis.text(
        4050,
        high + 0.38 * span,
        f"the stacking multiplies all starlight by {factor:.2f}",
        color="#1F6F9E",
        ha="left",
        va="top",
        bbox=_LABEL_BOX,
    )
    axis.text(
        5500, low, "camera sensitivity and air", color=SENSITIVITY, ha="center", va="bottom", bbox=_LABEL_BOX
    )
    axis.set_title("2. The air and the camera add this (plot 1 + every line of plot 2 = plot 3)")
    axis.set_ylabel("counts per pixel")


_BLUR_MARKS = (
    ("H-gamma", 4340.5),
    ("H-beta", 4861.3),
    ("H-alpha", 6562.8),
    ("O₂ band", 6880.0),
    ("O₂ band", 7615.0),
)


def _mark_blur(axis: Any, wavelength: np.ndarray, blur: np.ndarray, reach: float) -> None:
    """Say at each feature what the blur did there."""
    for name, place in _BLUR_MARKS:
        near = np.abs(wavelength - place) < 60
        value = float(blur[near][np.argmax(np.abs(blur[near]))])
        if abs(value) < 0.08 * reach:
            continue
        words = f"{name}\n{'dip filled in' if value > 0 else 'peak lowered'}"
        # The H-alpha note stands to the left, clear of the oxygen band.
        x = place - 430.0 if name == "H-alpha" else place
        y = 1.3 * reach if value > 0 else -0.9 * reach
        axis.annotate(
            words,
            (place, value),
            (x, y),
            color="#8F3E00",
            ha="center",
            va="center",
            fontsize=12,
            arrowprops={"arrowstyle": "->", "color": BLUR, "lw": 0.9},
        )


def _local_additions(axis: Any, pieces: dict) -> None:
    """Draw the parts of plot 2 that sit at places: blur and neighbors."""
    wavelength, blur, neighbors = pieces["wavelength"], pieces["blur"], pieces["neighbors"]
    axis.axhline(0.0, color="0.6", lw=0.8)
    axis.plot(wavelength, blur, color=BLUR, lw=1.6)
    shown = _visible(wavelength)
    reach = max(float(np.max(np.abs(blur[shown]))), 1.0)
    biggest = int(np.argmax(np.where(shown, neighbors, -np.inf)))
    if neighbors[biggest] > 0.1 * reach:
        axis.plot(wavelength, neighbors, color=NEIGHBOR, lw=1.6)
        reach = max(reach, float(neighbors[biggest]))
        axis.annotate(
            "a neighbor star's light,\nnot from the blur",
            (wavelength[biggest], neighbors[biggest]),
            (wavelength[biggest] - 620.0, 1.15 * reach),
            color=NEIGHBOR,
            ha="center",
            va="center",
            fontsize=12,
            arrowprops={"arrowstyle": "->", "color": NEIGHBOR},
        )
    axis.set_ylim(-1.35 * reach, 1.75 * reach)
    _mark_blur(axis, wavelength, blur, reach)
    axis.set_title("What the blur changes: light after the blur minus light before it", fontsize=15)
    axis.text(
        0.005,
        0.03,
        "above 0: light gained      below 0: light lost",
        ha="left",
        va="bottom",
        transform=axis.transAxes,
        fontsize=13,
        bbox=_LABEL_BOX,
    )
    axis.set_ylabel("counts per pixel")


def _noise(axis: Any, pieces: dict) -> None:
    """Draw the random part of plot 2."""
    wavelength, random = pieces["wavelength"], pieces["random"]
    reach = 1.15 * float(np.percentile(np.abs(random[_visible(wavelength)]), 99.5))
    axis.axhline(0.0, color="0.6", lw=0.8)
    axis.plot(wavelength, random, color=RANDOM, lw=1.3)
    axis.set_ylim(-reach, 1.7 * reach)
    axis.set_ylabel("counts per pixel")
    axis.text(
        0.005,
        0.95,
        "random part, its own scale: the noise left after 8 frames are averaged",
        color="#9C6B00",
        ha="left",
        va="top",
        transform=axis.transAxes,
        fontsize=13,
        bbox=_LABEL_BOX,
    )


def _record(axis: Any, pieces: dict) -> None:
    """Draw plot 3, what the camera records."""
    wavelength, recorded = pieces["wavelength"], pieces["recorded"]
    axis.plot(wavelength, recorded, color=RECORDED, lw=1.6)
    axis.set_ylim(0.0, 1.15 * float(np.max(recorded[_visible(wavelength)])))
    axis.set_title("3. The camera records this")
    axis.set_ylabel("counts per pixel")
    axis.text(
        0.99,
        0.95,
        "8 frames stacked, trail summed across, sky removed",
        color="#006B4F",
        ha="right",
        va="top",
        transform=axis.transAxes,
        fontsize=13,
        bbox=_LABEL_BOX,
    )


def _answer(axis: Any, answer: dict, title: str) -> None:
    """Draw plot 4, what the pipeline gives back."""
    pieces, (wavelength, flux, error) = answer["pieces"], answer["output"]
    fine = pieces["fine"]
    level = float(np.mean(pieces["blurred"][(fine > 5450) & (fine < 5550)]))
    axis.fill_between(wavelength, flux - error, flux + error, color=GIVEN, alpha=0.3, lw=0)
    axis.plot(wavelength, flux, color=GIVEN, lw=1.6)
    axis.plot(fine, pieces["blurred"] / level, color=IDEAL, lw=1.0, ls="--")
    shown = (wavelength >= 4200) & (wavelength <= _SPAN[1]) & np.isfinite(flux)
    top = 2.4 * float(np.percentile(flux[shown], 99.0))
    axis.set_ylim(0.0, top)
    labels = {}
    for name, width, seen in answer["given"]:
        put = answer["put"][name]
        if put or seen:
            back = f"found {width:+.1f}" if seen else "not found"
            labels[name] = f"put {put:+.1f}\nperfect {answer['perfect'][name]:+.1f}\n{back}"
    _mark_lines(axis, labels, top, "#8A3D6B")
    axis.text(
        0.99,
        0.6,
        f"class found: {answer['found_class']}",
        ha="right",
        va="top",
        transform=axis.transAxes,
        color="#8A3D6B",
        bbox=_LABEL_BOX,
    )
    axis.text(
        0.01,
        0.05,
        "pipeline, with its error band",
        ha="left",
        va="bottom",
        transform=axis.transAxes,
        fontsize=13,
        color="#8A3D6B",
        bbox=_LABEL_BOX,
    )
    axis.text(
        0.42,
        0.05,
        "dashed: plot 1, blurred as the camera blurs",
        ha="left",
        va="bottom",
        transform=axis.transAxes,
        fontsize=13,
        bbox=_LABEL_BOX,
    )
    axis.set_title(title)
    axis.set_ylabel("flux, 1 near 5500 Å")


def _finish(figure: Any, axes: list, heading: str) -> None:
    """Give every axis its span and labels, and the figure its heading."""
    for axis in axes:
        axis.set_xlim(*_SPAN)
        axis.tick_params(labelbottom=True)
    axes[-1].set_xlabel("wavelength (Å, in air); widths in Å, + dark and − bright")
    figure.suptitle(heading, fontsize=20, fontweight="bold", y=0.996)
    figure.tight_layout(rect=(0.0, 0.0, 1.0, 0.99))


def story_of(arrays: dict, role: str, star: Any, saved: dict, lines: Any) -> dict:
    """Collect one judged star's story from a run's files.

    Parameters
    ----------
    arrays : `dict`
        The story arrays of the run, named ``<role>_<piece>``.
    role : `str`
        The star's role in the truth table.
    star : `astropy.table.Row`
        The star's row of the truth table.
    saved : `dict`
        The star as the pipelines saved it.
    lines : `astropy.table.Table`
        The run's line table.

    Returns
    -------
    story : `dict`
        ``pieces``, ``put``, ``perfect`` (the pipeline's width on a picture
        without noise), ``output`` (wavelength, flux 1 near 5500 A,
        error), ``given`` (name, width, found) and ``found_class``.
    """
    spectrum = saved["spectrum"]
    wavelength = np.asarray(spectrum["wavelength"], float)
    flux, error = (np.asarray(spectrum[name], float) for name in ("flux", "error"))
    if spectrum["mask"] is not None:
        flux = np.where(np.asarray(spectrum["mask"]), np.nan, flux)
    level = np.nanmean(flux[(wavelength > 5450) & (wavelength < 5550)])  # 1 near 5500 A
    put, perfect, given = {}, {}, []
    for name, column in (("H-gamma", "hgamma_ew"), ("H-beta", "hbeta_ew"), ("H-alpha", "halpha_ew")):
        put[name] = float(star[column])
        row = lines[(lines["source_id"] == star["source_id"]) & (lines["line"] == name)]
        width = float(row[0]["app_w"]) if len(row) else np.nan
        perfect[name] = float(row[0]["exact_w"]) if len(row) else np.nan
        given.append((name, width, bool(len(row)) and str(row[0]["app_verdict"]) == "detected"))
    start = len(role) + 1
    pieces = {name[start:]: value for name, value in arrays.items() if name.startswith(role + "_")}
    return {
        "pieces": pieces,
        "put": put,
        "perfect": perfect,
        "output": (wavelength, flux / level, error / level),
        "given": given,
        "found_class": spectrum["classification"].get("spectral_type") or "none",
    }


def draw_record(story: dict, heading: str) -> None:
    """Draw plots 1 to 3 of one star on a new figure.

    Parameters
    ----------
    story : `dict`
        As `story_of` gives it.
    heading : `str`
        What the star is.
    """
    with plt.rc_context(_STYLE):
        figure, axes = plt.subplots(
            5, 1, figsize=(14, 17), sharex=True, gridspec_kw={"height_ratios": [3, 2.4, 2.6, 1.7, 3]}
        )
        _starlight(axes[0], story["pieces"], story["put"])
        _smooth_additions(axes[1], story["pieces"])
        _local_additions(axes[2], story["pieces"])
        _noise(axes[3], story["pieces"])
        _record(axes[4], story["pieces"])
        _finish(figure, list(axes), heading)


def draw_answers(stories: list, headings: list[str]) -> None:
    """Draw plot 4 for several stars on a new figure.

    Parameters
    ----------
    stories : `list` [`dict`]
        As `story_of` gives them.
    headings : `list` [`str`]
        What each star is.
    """
    with plt.rc_context(_STYLE):
        figure, axes = plt.subplots(len(stories), 1, figsize=(14, 4.4 * len(stories)), sharex=True)
        for axis, story, heading in zip(np.atleast_1d(axes), stories, headings, strict=True):
            _answer(axis, story, heading)
        _finish(figure, list(np.atleast_1d(axes)), "4. The pipeline gives back this")
