"""Purpose: Tell a target's image stacks from its spectral stacks.

Description: A target keeps every stack, images and spectra, in
``target.stacks``. A stack is a spectrum when its filter is a grating. This
module reads that from the stack's filter: the library's spectroscopy filter
(``Star Analyzer 200``) is a grating, and so is any filter a configuration's
``filters`` mark as one. Screens that show only the target's images use it to
leave the spectra out.
"""

from collections.abc import Iterable
from typing import Any

from astrometricslib import FilterType, ObservatoryConfiguration

_GRATING_NAMES = frozenset({FilterType.SPEC.value, FilterType.SPEC.name, "SPECTROSCOPY"})


def is_spectrum(stack: Any, configurations: Iterable[ObservatoryConfiguration] = ()) -> bool:
    """Say whether a stack is a spectrum.

    Parameters
    ----------
    stack : `StackConfigurationResult`
        The stack entry.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that mark which filters are gratings. A filter no
        configuration lists is a grating when its name is the library's
        spectroscopy filter.

    Returns
    -------
    is_spectrum : `bool`
        `True` for a spectrum, `False` for an image.
    """
    for configuration in configurations:
        if configuration.id == stack.configuration_id:
            for known in configuration.filters:
                if known.name == stack.filter:
                    return known.grating
    return stack.filter.upper() in {name.upper() for name in _GRATING_NAMES}


def imaging_stacks(target: Any, configurations: Iterable[ObservatoryConfiguration] = ()) -> list[Any]:
    """List a target's image stacks, in their recorded order.

    Parameters
    ----------
    target : `Target`
        The target.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that mark which filters are gratings.

    Returns
    -------
    stacks : `list` [`StackConfigurationResult`]
        The stack entries that are not spectra.
    """
    known = list(configurations)
    return [stack for stack in target.stacks if not is_spectrum(stack, known)]
