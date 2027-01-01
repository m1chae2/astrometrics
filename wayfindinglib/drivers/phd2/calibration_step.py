"""Purpose: Work out the step PHD2 uses while it calibrates.

Description: PHD2 calibrates by pulsing the mount in one direction, step after
step, until the guide star has moved far enough. Its new-profile wizard works
out how long each step is from the guide rate and the pixel scale. A profile
written without the wizard needs the same value, which this gives. The
simulator and the setup of a new telescope computer both use it.
"""

import math

__all__ = ["calibration_step_milliseconds"]

CALIBRATION_DISTANCE_PIXELS = 25
"""How far the guide star must travel in each calibration direction, in
pixels. PHD2's calibration distance default
(``CalstepDialog::DEFAULT_DISTANCE``)."""

CALIBRATION_TARGET_STEPS = 12
"""The number of calibration steps aimed for in each direction. PHD2's
calibration step calculator default (``CalstepDialog::DEFAULT_STEPS``). It
leaves room under PHD2's limit of 60 steps per direction."""

CALIBRATION_MIN_STEPS = 6
"""The fewest steps the calculator accepts (``MIN_STEPS``)."""

CALIBRATION_MAX_STEPS = 60
"""The most steps the calculator accepts (``MAX_STEPS``)."""

CALIBRATION_STEP_ROUNDING_MILLISECONDS = 50
"""The calculator rounds the step up to a multiple of this many
milliseconds."""

CALIBRATION_MAX_DECLINATION_DEGREES = 60.0
"""The calculator limits the declination it uses to this many degrees."""


def calibration_step_milliseconds(
    guide_rate_arcsec_per_sec: float,
    pixel_scale_arcsec_per_pixel: float,
    declination_deg: float,
    distance_pixels: float = CALIBRATION_DISTANCE_PIXELS,
    target_steps: int = CALIBRATION_TARGET_STEPS,
) -> int:
    """Compute the calibration step the way PHD2's step calculator does.

    PHD2 gives up after 60 steps ("star did not move enough"). With its
    default step of 750 ms and a slow guide rate, 60 steps are not enough, so
    the step must fit the guide rate. This is the formula of PHD2's
    ``CalstepDialog::GetCalibrationStepSize`` (``src/calstep_dialog.cpp`` in
    the PHD2 source)::

        total_seconds = distance * pixel_scale / guide_rate
        step = total_seconds / steps / cos(declination)
        step = min(step, total_seconds / 6)       # keep at least 6 steps
        step rounded up to a multiple of 50 ms

    The default aim is 12 steps (PHD2's own default; it is about the number
    PHD2 documents as working "fine for most setups"), so calibration ends
    well before the 60-step limit even when the real motion is somewhat
    slower than the guide rate says. The calculator treats the guide rate as a
    fraction of sidereal; this function takes arcseconds per second, which is
    that fraction times 15.

    Parameters
    ----------
    guide_rate_arcsec_per_sec : `float`
        The mount's guide rate in arcseconds per second.
    pixel_scale_arcsec_per_pixel : `float`
        The guide camera's pixel scale.
    declination_deg : `float`
        The declination calibration happens at. Limited to plus or minus 60
        degrees, as in PHD2's calculator.
    distance_pixels : `float`, optional
        The calibration distance. Default 25 pixels.
    target_steps : `int`, optional
        The number of steps aimed for. Limited to 6 to 60.

    Returns
    -------
    step_milliseconds : `int`
        The calibration step, a multiple of 50 ms.

    Raises
    ------
    ValueError
        If the guide rate or the pixel scale is not positive.
    """
    if guide_rate_arcsec_per_sec <= 0 or pixel_scale_arcsec_per_pixel <= 0:
        raise ValueError("The guide rate and the pixel scale must be positive.")
    steps = min(max(int(target_steps), CALIBRATION_MIN_STEPS), CALIBRATION_MAX_STEPS)
    declination = min(
        max(declination_deg, -CALIBRATION_MAX_DECLINATION_DEGREES), CALIBRATION_MAX_DECLINATION_DEGREES
    )
    total_seconds = distance_pixels * pixel_scale_arcsec_per_pixel / guide_rate_arcsec_per_sec
    pulse = total_seconds / steps * 1000.0 / math.cos(math.radians(declination))
    pulse = min(pulse, total_seconds / CALIBRATION_MIN_STEPS * 1000.0)
    rounding = CALIBRATION_STEP_ROUNDING_MILLISECONDS
    return int(math.ceil(pulse / rounding) * rounding)
