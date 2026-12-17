"""Read each tuned value once while one star's spectrum is read.

The extraction reads the same tuned values (the sky band sizes, the clipping
limits, the median-noise offsets) at every one of a trail's steps, hundreds
of thousands of times in a run. Reading a tuned value (`resolve`) looks it up
in the run's parameter context each time. The values cannot change while one
star is read, so `hold_parameter_values` keeps each value the first time it
is read and `held_value` gives the kept value after that. Outside that block
`held_value` reads the value each time, as `resolve` does.

A value is kept only once it is read, so the notices of values that used a
default (see `ParameterContext.note`) are the same as without the block.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import TunedParameter

# The values read so far in the current block, by parameter name, or `None`
# outside a block.
_HELD_VALUES: ContextVar[dict[str, Any] | None] = ContextVar("held_parameter_values", default=None)


@contextmanager
def hold_parameter_values() -> Generator[None]:
    """Keep each tuned value read inside the block for the rest of the block.

    Use it only around work during which the run's parameter context does
    not change (one star's extraction). A block inside another block uses
    the outer block's values.

    Yields
    ------
    None
        Nothing; `held_value` reads the kept values.
    """
    if _HELD_VALUES.get() is not None:
        yield
        return
    token = _HELD_VALUES.set({})
    try:
        yield
    finally:
        _HELD_VALUES.reset(token)


def held_value(parameter: TunedParameter) -> Any:
    """Give a tuned value, read once per `hold_parameter_values` block.

    Parameters
    ----------
    parameter : `TunedParameter`
        The parameter to read.

    Returns
    -------
    value : `Any`
        ``resolve(parameter).value``, kept after the first read inside a
        block.
    """
    held = _HELD_VALUES.get()
    if held is None:
        return resolve(parameter).value
    if parameter.name not in held:
        held[parameter.name] = resolve(parameter).value
    return held[parameter.name]
