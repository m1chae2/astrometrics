"""Gives a star the wavelength zero point of the other stars in its stack.

Each star's wavelength scale is counted from its zero-order image (the
undispersed image of the star), so a misplaced zero-order centre moves every
wavelength of that star by the same amount (see `wavelength_zero_point`). The
pipeline measures that shift on each spectrum by matching its absorption lines
to reference spectra. Sometimes the star's own shift is refused:

* The hydrogen lines are in emission (a Be star such as gamma Cassiopeiae, or
  glowing gas), which the absorption-line references do not model.
* The template fit and the lines disagree (the cause is not known).
* No template fit could be made and the lines are too few, or disagree with
  each other.
* Nothing could be measured: the spectrum is too short or too faint.

Without a shift such a spectrum sits wrong by the zero-order error. This
module then borrows the shift of the other stars of the same stack.

Why that works. The shift of a star has two parts. One is shared by every star
of the stack (the dispersion setup and the zero-point model). The other is the
star's own zero-order position error (`ZERO_ORDER_POSITION_ERROR_PX`, about
1.5 px, 17 A). Measured on the real library copy on 2026-12-17, over the 11
stacks that had at least 6 stars with an applied template shift, the applied
shifts of one stack scatter by 8 to 15 A (standard deviation), so the shared
part is 10 to 15 A on this camera and the star's own part is of the order of
the 17 A. Borrowing the shared part removes most of the error even though the
star's own part stays.

Why not the star's own emission line. The shift could also be taken from the
star's own emission lines, but that is circular: those lines are where a real
shift or an asymmetry of the gas disc would show, and forcing them to rest
would hide it. The neighbors are measured on different stars, so they are
independent.

What the shift depends on. The offset of the trusted stars of a stack changes
with the star's y pixel: a straight line fitted to it has a slope of 0.006 to
0.017 A per pixel in all 11 stacks, and removes much of the scatter (see
`MINIMUM_STARS_FOR_GRADIENT`). The cause is not known; the dependence on x
adds nothing. So with enough neighbors a straight line in y is used, and with
fewer, their median.

Which neighbors count. A neighbor must have had its own shift applied (the
pipeline's own acceptance rules: well measured, and the two methods agree).
Stars that show emission lines, and extended sources (glowing gas, galaxies),
are left out. A star that borrows a shift never becomes a neighbor, so the
borrowed value is never used again.

With fewer than `MINIMUM_NEIGHBOR_STARS` trusted neighbors the star gets no
shift (as before), and its record says why.

The record. The star's `WavelengthZeroPointRecord` says `method="neighbors"`,
gives the number of stars, how they were combined, their scatter and the
star's own zero-order error, and the offset's error is those two combined in
quadrature. The star's own refused measurement stays in the record's template
and line fields.

Case with gamma Cassiopeiae (HD 5394) in the Navi stack, measured on
2026-12-17 before this rule: the offset of the template fit was -22 A but was
refused because the hydrogen lines are in emission. Its H-alpha emission then
measured 6549 A (14 A below rest), and the H-beta and H-gamma searches wandered
to 4903 and 4293 A. A normal B star of the same stack (HD 5408) got its shift
and its Balmer lines landed at rest. The six trusted stars of that stack had
a median shift of -11.6 A, scatter 8.1 A.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.stats import theilslopes

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.models.wavelength_scale import WavelengthZeroPointRecord

# The method name a record carries when its offset came from other stars.
NEIGHBOR_METHOD = "neighbors"

# The fewest trusted neighbors that give a star a borrowed shift. Measured on
# 2026-12-17 on the real library copy: the standard deviation of the applied
# shifts in a stack is 8.1 A (Navi, 6 stars) to 15.2 A (Schedar, 9 stars),
# typically 12 A. The median of n stars then has an error of about
# 1.25 * 12 / sqrt(n) A: 8.7 A at 3 stars, 6 A at 5, which is below the 17 A
# of the star's own zero-order error that the borrowed value replaces. With
# 2 stars the scatter has one degree of freedom and is not a measure. Two
# stacks had exactly 3 or 4 trusted stars (Alcor 3, Deneb 4).
MINIMUM_NEIGHBOR_STARS = TunedParameter(
    name="spectroscopy.minimum_neighbor_stars",
    default=3,
    unit="count",
    description="The fewest trusted neighbor stars that give a star a borrowed wavelength zero point.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Navi", "Alcor", "Deneb", "Albireo", "M 27", "M 57", "Schedar", "Mirfak"),
)

# The fewest trusted neighbors for which a straight line in y replaces the
# median. Measured on 2026-12-17 on the real library copy, by leaving each
# neighbor out in turn and predicting it from the rest (root mean square of
# the miss, A; median / Theil-Sen line in y):
#   with 8 or more stars: Albireo 14 stars 12.0 / 7.5, Alhena 13 12.9 / 7.1,
#   Mirach 9 12.8 / 6.8, Schedar 9 17.2 / 9.2, Mirfak 12 10.9 / 5.6,
#   M 57 18 12.8 / 8.9, M 27 13 13.5 / 12.1: the line wins in all 7;
#   with 6 or 7 stars: Vega 7 16.7 / 5.2 and Aldebaran 7 12.2 / 8.7 win with
#   the line, but Navi 6 11.9 / 17.7 and M 13 7 8.4 / 9.2 lose. A line has
#   two free numbers, so below 8 stars it is not trusted. The slope was 0.006
#   to 0.017 A per pixel of y in the 11 stacks.
MINIMUM_STARS_FOR_GRADIENT = TunedParameter(
    name="spectroscopy.minimum_stars_for_neighbor_gradient",
    default=8,
    unit="count",
    description="The fewest trusted neighbor stars for which a straight line in y replaces their median.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Albireo", "Alhena", "Mirach", "Schedar", "Mirfak", "M 57", "M 27", "Vega", "Navi", "M 13"),
)


@dataclass(frozen=True)
class NeighborShift:
    """The shared part of the wavelength zero point at one star's position.

    Attributes
    ----------
    offset_angstrom : `float`
        The offset the neighbors give at the star, in Angstroms (positive
        means the wavelengths read too high, as in the star's own record).
    stack_error_angstrom : `float`
        The error of that value at the star, in Angstroms.
    scatter_angstrom : `float`
        The scatter of the neighbors' offsets about the value, in Angstroms.
    star_count : `int`
        How many neighbors were used.
    model : `str`
        ``"median"`` or ``"linear in y"``.
    """

    offset_angstrom: float
    stack_error_angstrom: float
    scatter_angstrom: float
    star_count: int
    model: str


@dataclass(frozen=True)
class NeighborStar:
    """One star of a stack, as the neighbor rule sees it.

    Attributes
    ----------
    y_pixel : `float`
        The y pixel of the star's zero-order image.
    record : `WavelengthZeroPointRecord`
        The star's own zero-point record.
    is_extended_source : `bool`
        `True` for glowing gas or another extended source.
    zero_order_error_angstrom : `float`
        The star's own zero-order position error, in Angstroms.
    """

    y_pixel: float
    record: WavelengthZeroPointRecord
    is_extended_source: bool
    zero_order_error_angstrom: float


def is_trusted_neighbor(record: WavelengthZeroPointRecord, is_extended_source: bool) -> bool:
    """Say whether a star's own shift may be used for other stars.

    Parameters
    ----------
    record : `WavelengthZeroPointRecord`
        The star's own zero-point record.
    is_extended_source : `bool`
        `True` for glowing gas or another extended source.

    Returns
    -------
    is_trusted : `bool`
        `True` when the shift was applied by the pipeline's own rules, from
        the star's own measurement, and the star shows no emission lines.
    """
    return bool(
        record.is_applied
        and record.offset_angstrom is not None
        and record.method != NEIGHBOR_METHOD
        and not is_extended_source
        and not any("emission" in line.name for line in record.lines)
    )


def own_refusal_reason(record: WavelengthZeroPointRecord) -> str:
    """Say in words why a star's own shift was not used.

    Parameters
    ----------
    record : `WavelengthZeroPointRecord`
        The star's own zero-point record, not applied.

    Returns
    -------
    reason : `str`
        The record's own reason when it has one, else a reason read from its
        numbers.
    """
    if record.reason:
        return record.reason
    if record.offset_angstrom is None:
        return "no offset could be measured from the template or the lines"
    if record.methods_agree is False:
        return "the template fit and the lines disagree"
    return "the lines were too few or disagreed, and the template fit was not well measured"


def measure_neighbor_shift(
    offsets_angstrom: Sequence[float], y_pixels: Sequence[float], target_y_pixel: float
) -> NeighborShift | None:
    """Combine the neighbors' offsets into the shared offset at one star.

    With `MINIMUM_STARS_FOR_GRADIENT` or more neighbors, and neighbors that
    do not all lie at one y, a robust straight line in y (the Theil-Sen
    median of pair slopes) is evaluated at the star. Otherwise the median is
    used.

    Parameters
    ----------
    offsets_angstrom : `Sequence` [`float`]
        The neighbors' applied offsets, in Angstroms.
    y_pixels : `Sequence` [`float`]
        Their y pixels, in the same order.
    target_y_pixel : `float`
        The y pixel of the star that borrows the shift.

    Returns
    -------
    shift : `NeighborShift` or `None`
        The shared offset, or `None` when there are fewer than
        `MINIMUM_NEIGHBOR_STARS` neighbors.
    """
    offsets = np.asarray(offsets_angstrom, dtype=float)
    y_values = np.asarray(y_pixels, dtype=float)
    count = int(offsets.size)
    if count < resolve(MINIMUM_NEIGHBOR_STARS).value:
        return None
    y_spread = float(np.sum((y_values - y_values.mean()) ** 2))
    if count >= resolve(MINIMUM_STARS_FOR_GRADIENT).value and y_spread > 0.0:
        slope, intercept, _low, _high = theilslopes(offsets, y_values)
        residuals = offsets - (intercept + slope * y_values)
        scatter = float(np.sqrt(np.sum(residuals**2) / (count - 2)))
        leverage = 1.0 / count + (target_y_pixel - y_values.mean()) ** 2 / y_spread
        return NeighborShift(
            offset_angstrom=float(intercept + slope * target_y_pixel),
            stack_error_angstrom=float(scatter * math.sqrt(leverage)),
            scatter_angstrom=scatter,
            star_count=count,
            model="linear in y",
        )
    scatter = float(np.std(offsets, ddof=1))
    return NeighborShift(
        offset_angstrom=float(np.median(offsets)),
        # The error of a median is about 1.25 times that of a mean.
        stack_error_angstrom=float(1.2533 * scatter / math.sqrt(count)),
        scatter_angstrom=scatter,
        star_count=count,
        model="median",
    )


def with_neighbor_shift(
    record: WavelengthZeroPointRecord, shift: NeighborShift, zero_order_error_angstrom: float
) -> WavelengthZeroPointRecord:
    """Give a star's record the neighbors' offset, applied.

    Parameters
    ----------
    record : `WavelengthZeroPointRecord`
        The star's own record, not applied.
    shift : `NeighborShift`
        The shared offset at the star.
    zero_order_error_angstrom : `float`
        The star's own zero-order position error, in Angstroms.

    Returns
    -------
    borrowed : `WavelengthZeroPointRecord`
        A copy with the neighbors' offset, its error (the stack-wide error and
        the star's own zero-order error, added in quadrature), ``method``
        ``"neighbors"`` and ``is_applied`` true. The own template and line
        fields stay as measured.
    """
    return record.model_copy(
        update={
            "offset_angstrom": shift.offset_angstrom,
            "uncertainty_angstrom": math.hypot(shift.stack_error_angstrom, zero_order_error_angstrom),
            "method": NEIGHBOR_METHOD,
            "is_applied": True,
            "reason": (
                f"own shift not used ({own_refusal_reason(record)}); the shift of "
                f"{shift.star_count} other stars of the stack was used"
            ),
            "neighbor_star_count": shift.star_count,
            "neighbor_model": shift.model,
            "neighbor_scatter_angstrom": shift.scatter_angstrom,
            "neighbor_stack_err_angstrom": shift.stack_error_angstrom,
            "zero_order_position_err_angstrom": zero_order_error_angstrom,
        }
    )


def borrow_neighbor_shifts(stars: Sequence[NeighborStar]) -> list[WavelengthZeroPointRecord | None]:
    """Find the records of the stars whose own shift was refused.

    Parameters
    ----------
    stars : `Sequence` [`NeighborStar`]
        Every star of one stack.

    Returns
    -------
    records : `list` [`WavelengthZeroPointRecord` or `None`]
        One entry per star, in order. `None` for a star whose own shift was
        applied (nothing changes). For a star whose own shift was refused:
        the record with the neighbors' shift, or, with too few trusted
        neighbors, the record unchanged but for a reason that says so.
    """
    trusted = [star for star in stars if is_trusted_neighbor(star.record, star.is_extended_source)]
    offsets = [
        float(star.record.offset_angstrom) for star in trusted if star.record.offset_angstrom is not None
    ]
    y_pixels = [star.y_pixel for star in trusted]
    records: list[WavelengthZeroPointRecord | None] = []
    for star in stars:
        if star.record.is_applied:
            records.append(None)
            continue
        shift = measure_neighbor_shift(offsets, y_pixels, star.y_pixel)
        if shift is None:
            records.append(
                star.record.model_copy(
                    update={
                        "reason": (
                            f"{own_refusal_reason(star.record)}; no neighbor shift: "
                            f"{len(trusted)} other stars of the stack had a trusted shift and "
                            f"{resolve(MINIMUM_NEIGHBOR_STARS).value} are needed"
                        )
                    }
                )
            )
        else:
            records.append(with_neighbor_shift(star.record, shift, star.zero_order_error_angstrom))
    return records
