"""Purpose: The ``quality`` of a frame, a stack, a light curve and a spectrum.

Description: Each product of the library has one flat ``quality`` group of
plain numbers. A value that is not known is `None`. ``headline`` is the number
to look at first, and ``print(product.quality)`` writes the group as a short
table: the headline, then what went in, then the result.

The values carry no limit, verdict or reason. Those are the checks of the job
that made the product, which `Jobs.get_checks` lists.

`FrameQuality` is in `astrometricslib.models.target`, with the frame's other
groups, and `SpectrumQuality` in `astrometricslib.models.stellar_spectrum`,
with the catalog comparison it holds.
"""

import math
from typing import ClassVar, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

__all__ = ["LightCurveQuality", "ProductQuality", "QualityLine", "StackQuality"]

_NOT_MEASURED = "not measured"
_LABEL_WIDTH = 25
_VALUE_WIDTH = 24
_SECONDS_PER_MINUTE = 60.0
_MINUTES_PER_HOUR = 60.0


class QualityLine(NamedTuple):
    """How one field of a ``quality`` group is printed.

    Attributes
    ----------
    field : `str`
        The field's name.
    label : `str`
        What the print-out calls it.
    part : `str`
        ``"input"`` for what went into the product, ``"result"`` for what
        came out.
    digits : `int`
        How many decimals to print.
    unit : `str`
        The text after the number.
    scale : `float`
        What the number is multiplied by before it is printed (100 for a
        fraction printed as a percentage).
    """

    field: str
    label: str
    part: Literal["input", "result"]
    digits: int = 2
    unit: str = ""
    scale: float = 1.0


class ProductQuality(BaseModel):
    """The shared part of the ``quality`` groups: headline and print-out."""

    # The name of the field that `headline` returns.
    _HEADLINE: ClassVar[str]
    # The fields in the order they are printed.
    _LINES: ClassVar[tuple[QualityLine, ...]]

    @property
    def headline(self) -> float | None:
        """The number to look at first, or `None` when it was not measured."""
        return getattr(self, self._HEADLINE)

    def __str__(self) -> str:
        """Write the group as a short table.

        Returns
        -------
        text : `str`
            The headline, then what went in, then the result. A value that is
            not known reads "not measured".
        """
        headline = next(line for line in self._LINES if line.field == self._HEADLINE)
        first = f"{headline.label:<{_LABEL_WIDTH}}{self._value_text(headline):<{_VALUE_WIDTH}}"
        rows = [f"{first}(look at this first)"]
        for part, title in (("input", "What went in"), ("result", "Result")):
            lines = [line for line in self._LINES if line.part == part and line is not headline]
            if lines:
                rows += ["", title]
                rows += [f"  {line.label:<{_LABEL_WIDTH - 2}}{self._value_text(line)}" for line in lines]
        return "\n".join(rows)

    def _value_text(self, line: QualityLine) -> str:
        """Write one value with its error bar and unit.

        Parameters
        ----------
        line : `QualityLine`
            The field and how to print it.

        Returns
        -------
        text : `str`
            For example ``"17.54 ± 0.05 mag"``.
        """
        value = getattr(self, line.field)
        if value is None:
            return _NOT_MEASURED
        if isinstance(value, str):
            return value
        if line.unit == "s":
            return _duration_text(value)
        text = f"{value * line.scale:.{line.digits}f}"
        error = getattr(self, f"{line.field}_err", None)
        if error is not None:
            text += f" ± {error * line.scale:.{line.digits}f}"
        return f"{text} {line.unit}".rstrip()


def _duration_text(seconds: float) -> str:
    """Write an exposure in seconds, minutes or hours.

    Parameters
    ----------
    seconds : `float`
        The exposure, in seconds.

    Returns
    -------
    text : `str`
        Seconds below two minutes, minutes below two hours, else hours.
    """
    minutes = seconds / _SECONDS_PER_MINUTE
    if minutes < 2.0:
        return f"{seconds:.3g} s"
    if minutes < 2.0 * _MINUTES_PER_HOUR:
        return f"{minutes:.0f} min"
    return f"{minutes / _MINUTES_PER_HOUR:.1f} h"


class StackQuality(ProductQuality):
    """How good one stacked image is, as plain numbers.

    A value that was not measured is `None`. A spectral stack has no star
    width, noise or limiting magnitude: its spectra carry their own quality.
    """

    model_config = ConfigDict(
        frozen=True, use_attribute_docstrings=True, populate_by_name=True, alias_generator=to_camel
    )

    _HEADLINE: ClassVar[str] = "limiting_magnitude"
    _LINES: ClassVar[tuple[QualityLine, ...]] = (
        QualityLine("limiting_magnitude", "Faintest star reached", "result", unit="mag"),
        QualityLine("frames_set_aside", "Frames set aside", "input", digits=0),
        QualityLine("frame_star_width_px", "Star width in frames", "input", unit="px"),
        QualityLine(
            "noise_fraction", "Noise", "result", digits=3, unit="% of the reference stars", scale=100.0
        ),
        QualityLine("noise_over_predicted", "Noise over predicted", "result"),
        QualityLine("star_width_px", "Star width", "result", unit="px"),
        QualityLine("effective_exposure_s", "Effective exposure", "result", unit="s"),
        QualityLine("matched_star_count", "Stars matched", "result", digits=0),
        QualityLine("position_rms_arcsec", "Position scatter", "result", unit="arcsec"),
    )

    frames_set_aside: int | None = None
    """Input. How many frames of this setup and filter were left out for
    cloud, trailed stars, focus or pointing when the stack was made. Many
    means a poor night."""

    frame_star_width_px: float | None = None
    """Input. The usual width of the stars in the frames that went in, in
    pixels. Compare it with `star_width_px`."""

    limiting_magnitude: float | None = None
    """Headline, result. The magnitude of the faintest star the stack shows
    clearly (5 times the noise). A larger number is deeper. Add exposure to
    go fainter."""

    limiting_magnitude_err: float | None = None
    """The 1-sigma error bar of `limiting_magnitude`."""

    noise_fraction: float | None = None
    """Result. How grainy the empty sky is, as a share of the brightness of
    the reference stars. Lower is better. Compare it only between stacks of
    the same target."""

    noise_fraction_err: float | None = None
    """The 1-sigma error bar of `noise_fraction`."""

    noise_over_predicted: float | None = None
    """Result. How much noise the stack has, divided by the noise its frames
    predict. Near 1 is as predicted. Above about 1.6, more frames barely help:
    check the flats and darks."""

    star_width_px: float | None = None
    """Result. The width of the stars in the stack (full width at half
    maximum), in pixels. Much wider than in the frames means the frames did
    not line up well."""

    effective_exposure_s: float | None = None
    """Result. How much exposure the stack is really worth, in seconds, after
    poorer frames counted for less. Compare it with ``stack.exposure_s``."""

    matched_star_count: int | None = None
    """Result, from astrometry. How many stars agreed with the Gaia catalog.
    Very few means the position is less certain."""

    position_rms_arcsec: float | None = None
    """Result, from astrometry. How far the stars typically sit from their
    Gaia places, in arcseconds. It should be well below the width of a
    star."""


class LightCurveQuality(ProductQuality):
    """How good one star's light curve is, as plain numbers.

    The values describe the whole stored light curve, whichever runs measured
    its points. A value that is not known is `None`.
    """

    model_config = ConfigDict(frozen=True, use_attribute_docstrings=True)

    _HEADLINE: ClassVar[str] = "frame_coverage_fraction"
    _LINES: ClassVar[tuple[QualityLine, ...]] = (
        QualityLine(
            "frame_coverage_fraction", "Frames with the star", "input", digits=0, unit="%", scale=100.0
        ),
        QualityLine("saturated_points_removed", "Saturated points", "input", digits=0),
        QualityLine("scatter_over_predicted", "Scatter over predicted", "result"),
    )

    frame_coverage_fraction: float | None = None
    """Headline, input. The share of the frames in which the star could be
    measured, from 0 to 1, over every session the star was seen in. A low
    value means gaps, so trust a period less."""

    saturated_points_removed: int | None = None
    """Input. How many points were left out because the star was too bright.
    If there are many, use a shorter exposure."""

    scatter_over_predicted: float | None = None
    """Result. How much the brightness jumps about, divided by the noise its
    error bars predict. Near 1 is as predicted. Well above 1 means the star
    varies or the night was poor. A star seen with two setups has the value
    of the setup with the most points."""


def finite_or_none(value: float | None) -> float | None:
    """Give a number as a plain `float`, or `None` when it is no number.

    Parameters
    ----------
    value : `float` or `None`
        A measured value.

    Returns
    -------
    value : `float` or `None`
        The value. `None` for NaN and infinity, which no ``quality`` holds.
    """
    if value is None or not math.isfinite(value):
        return None
    return float(value)
