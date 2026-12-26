"""Purpose: Test the checks of a capture run and its dithering.

Description: `imaging_capture` refuses a bad argument before anything is
touched, and works out the move of a dither.
"""

from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ConfigurationError, InvalidArgumentError, PermissionDeniedError
from wayfindinglib.models.planning.observation import DitherConfig
from wayfindinglib.observatory.control import imaging_capture


def _context(plate_scale_arcsec_per_px: float | None = 2.0) -> SimpleNamespace:
    """Build the parts of a `ControlContext` the capture reads.

    Parameters
    ----------
    plate_scale_arcsec_per_px : `float`, optional
        The main camera's plate scale, or `None` for no active equipment.

    Returns
    -------
    context : `types.SimpleNamespace`
        The active telescope and camera lookups, and a policy that lets
        every capability act.
    """
    policy = SimpleNamespace(is_authoritative=lambda capability: True)
    if plate_scale_arcsec_per_px is None:
        return SimpleNamespace(
            active_telescope=lambda: None,
            active_camera=lambda: None,
            delegation_policy=lambda: policy,
        )
    return SimpleNamespace(
        active_telescope=lambda: "telescope",
        active_camera=lambda: "camera",
        delegation_policy=lambda: policy,
    )


@pytest.mark.parametrize(
    "arguments",
    [
        {"exposure_s": 0.0},
        {"exposure_s": 1.0, "count": 0},
        {"exposure_s": 1.0, "delay_s": -1},
    ],
)
def test_bad_arguments_are_refused(arguments: dict) -> None:
    """A zero exposure, zero count or negative delay is refused at once."""
    with pytest.raises(InvalidArgumentError):
        imaging_capture.check_capture(_context(), **{"exposure_s": 1.0, **arguments})


def test_dithering_needs_active_equipment() -> None:
    """Without a plate scale the move cannot be worked out."""
    with pytest.raises(ConfigurationError):
        imaging_capture.check_capture(_context(None), 1.0, count=2, dither=True)


def test_true_is_the_default_dither_and_false_none() -> None:
    """A configuration is taken as it is."""
    assert imaging_capture.resolve_dither(True).enabled
    assert not imaging_capture.resolve_dither(False).enabled
    config = DitherConfig(every_n_frames=2, pixels=4.0)
    assert imaging_capture.resolve_dither(config) == config


def test_check_capture_refuses_monitor_mode() -> None:
    """Before a job is recorded or a device touched."""
    context = _context()
    context.delegation_policy = lambda: SimpleNamespace(is_authoritative=lambda capability: False)

    with pytest.raises(PermissionDeniedError):
        imaging_capture.check_capture(context, 1.0, count=2)
