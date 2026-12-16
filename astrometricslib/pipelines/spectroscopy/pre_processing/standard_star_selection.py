"""Choosing which detected source is the standard star in a spectral frame.

The scripts that measure one bright star in a frame (the instrument-response
derivation and the focus sweep) need to know which detected source is the
star. The telescope is pointed at the star, so the rule is: take the source
nearest the frame centre, unless the caller gives the position. The rule
lives here so two scripts share it without importing each other.
"""

import numpy as np

from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import (
    TARGET_SOURCE,
    SpectralPlacement,
)

# How far, in pixels, the standard star's zero order may sit from the frame
# centre before the script refuses to guess. The telescope is pointed at the
# standard star, so it lands near the centre. Validated only on Vega: the
# original stack put the star 10 px from the centre, and in the rebuilt stack
# (where the star was not detected) the nearest wrong source was 33 px away.
# 25 px falls between those two cases; it has not been tested on other stars.
MAXIMUM_STAR_OFFSET_FROM_CENTER_PX = TunedParameter(
    name="spectroscopy.maximum_star_offset_from_center_px",
    default=25.0,
    unit="px",
    description=(
        "How far the standard star's zero order may sit from the frame centre before the script refuses."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT, EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D52",
    allowed_range=(5.0, 100.0),
    minimum_sample=5,  # a sample is a target whose own star has a stored zero-order position
)


def select_standard_star(
    placements: list[SpectralPlacement],
    image_shape: tuple[int, int],
    star_position: tuple[float, float] | None = None,
    maximum_offset_px: float | None = None,
) -> SpectralPlacement:
    """Choose which detected source is the standard star.

    The brightest source is not always the standard star: a bright star
    near the frame edge can outshine it. The standard star is the one the
    telescope was pointed at, so it is the source closest to the frame
    centre, unless the caller says where it is.

    Parameters
    ----------
    placements : `list` [`SpectralPlacement`]
        The dots of the spectral image.
    image_shape : `tuple` [`int`, `int`]
        The image's ``(height, width)`` in pixels.
    star_position : `tuple` [`float`, `float`], optional
        The star's ``(x, y)`` pixel position. When given, it is used as it
        is, even if the detector did not list a source there (a saturated,
        flat-topped zero order is sometimes rejected as a source).
    maximum_offset_px : `float`, optional
        The farthest a detected source may be from the frame centre and
        still be taken as the star.

    Returns
    -------
    star : `SpectralPlacement`
        The chosen dot.

    Raises
    ------
    ProcessingError
        If no source lies within ``maximum_offset_px`` of the frame centre
        and no position was given.
    """
    if maximum_offset_px is None:
        maximum_offset_px = resolve(MAXIMUM_STAR_OFFSET_FROM_CENTER_PX).value
    if star_position is not None:
        x_position, y_position = float(star_position[0]), float(star_position[1])
        return SpectralPlacement(
            star_id="manual_standard_star", x=x_position, y=y_position, position_source=TARGET_SOURCE
        )

    height, width = image_shape
    best_star, best_offset = None, float("inf")
    for star in placements:
        offset = float(np.hypot(star.x - width / 2, star.y - height / 2))
        if offset < best_offset:
            best_star, best_offset = star, offset

    if best_star is None or best_offset > maximum_offset_px:
        raise ProcessingError(
            f"No detected source lies within {maximum_offset_px:.0f} px of the frame centre "
            f"(nearest: {best_offset:.0f} px). Pass the star's pixel position with --star-position X Y."
        )
    return best_star
