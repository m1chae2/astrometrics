"""Purpose: Unit tests for the normalization mode of a stack's Siril command.

Description: Siril's ``addscale`` normalization takes a scale from each
frame's spread, which is wrong for frames that are mostly clipped at zero. A
group's stack can ask for ``add`` (shift only) instead. This checks that the
light-frame script of an imaging stack carries the asked mode and uses
``addscale`` when none is asked, and that an unknown mode is refused.
"""

import pytest

from astrometricslib._internal.drivers.siril.stacking.script_builders import (
    LightScriptSettings,
    StagedFrameCounts,
    build_light_script,
    stack_normalization_option,
)


def _stack_command(normalization: str | None) -> str:
    """Build an imaging light script and pick out its ``stack`` command.

    Returns
    -------
    command : `str`
        The ``stack`` command of the script.
    """
    script = build_light_script(
        "/nonexistent",
        LightScriptSettings(
            counts=StagedFrameCounts(biases=0, darks=0, flats=0, lights=5),
            uses_color_filter_array=False,
            is_spectral=False,
            spectral_star_detection="standard",
            rejection_sigma_low=3.0,
            rejection_sigma_high=3.0,
            filter_wfwhm=None,
            filter_round=None,
            stack_weight=None,
            generate_rejmap=False,
            reference_frame_path=None,
            light_paths=[],
            normalization=normalization,
        ),
    )
    return next(command for command in script.commands if command.startswith("stack "))


def test_a_stack_uses_addscale_unless_a_mode_is_asked() -> None:
    """The default stays ``addscale`` and ``add`` is used when asked."""
    assert "-norm=addscale" in _stack_command(None)
    assert "-norm=addscale" in _stack_command("addscale")
    command = _stack_command("add")
    assert "-norm=add " in command + " "
    assert "addscale" not in command


def test_an_unknown_normalization_is_refused() -> None:
    """A typo does not reach Siril."""
    with pytest.raises(ValueError, match="Unknown stack normalization"):
        stack_normalization_option("multiplicative")
