"""Purpose: Tell a target's image stacks from its spectral stacks.

Description: A target keeps every stack, images and spectra, in
``target.stacks``. A stack is a spectrum when its filter is a grating. This
module reads that from the stack's filter: the library's spectroscopy filter
(``Star Analyzer 200``) is a grating, and so is any filter a configuration's
``filters`` mark as one. Screens that show only the target's images use it to
leave the spectra out.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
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


def newest_stack_path(
    target: Any, *, spectral: bool, configurations: Iterable[ObservatoryConfiguration] = ()
) -> str | None:
    """Give the file of the target's newest stack of one kind.

    The library's analysis runs name their stack. Until the screens let the
    person choose one, a run the app starts without a choice takes the newest
    stack of the right kind: the one whose stacking summary has the latest
    ``created_at``. A stack with no stacking summary counts as older than any
    with one, and of two equally old stacks the one recorded later wins.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that mark which filters are gratings.

    Returns
    -------
    path : `str` or `None`
        The newest matching stack's file. A target whose record has no
        matching entry gives its old recorded stack of that kind, or `None`
        when it has none.
    """
    known = list(configurations)
    floor = datetime.min.replace(tzinfo=UTC)
    newest: Any = None
    newest_time = floor
    for stack in target.stacks:
        if not stack.stacked_image or is_spectrum(stack, known) != spectral:
            continue
        summary = stack.quality.stacking
        made_at = floor
        if summary is not None:
            made_at = summary.created_at
            made_at = made_at if made_at.tzinfo is not None else made_at.replace(tzinfo=UTC)
        if newest is None or made_at >= newest_time:
            newest, newest_time = stack, made_at
    if newest is not None:
        return str(newest.stacked_image)
    recorded = target.spectral_stacking if spectral else target.stacking
    return recorded.stacked_image or None
