"""Purpose: Tell a target's image stacks from its spectral stacks.

Description: A target keeps every stack, images and spectra, in
``target.stacks``. A stack is a spectrum when its filter is a grating. This
module reads that from the stack's filter: the library's spectroscopy filter
(``Star Analyzer 200``) is a grating, and so is any filter a configuration's
``filters`` mark as one. Screens that show only the target's images use it to
leave the spectra out.
"""

import os
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from astrometricslib import FilterType, ObservatoryConfiguration
from astrometricslib.exceptions import AstrometricsError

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


def known_configurations(astrometrics: Any) -> list[ObservatoryConfiguration]:
    """List the stored observatory configurations, which mark the gratings.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.

    Returns
    -------
    configurations : `list` [`ObservatoryConfiguration`]
        Every stored configuration, or an empty list when they cannot be read.
    """
    try:
        return list(astrometrics.observatories.configurations.query())
    except AstrometricsError, sqlite3.Error, OSError:
        return []


def default_configuration_id(astrometrics: Any) -> str | None:
    """Give the id of the default observatory configuration.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.

    Returns
    -------
    configuration_id : `str` or `None`
        The default configuration's id, or `None` when there is none or it
        cannot be read.
    """
    try:
        default = astrometrics.observatories.configurations.get_default()
    except AstrometricsError, sqlite3.Error, OSError:
        return None
    return default.id if default is not None else None


def stack_created_at(stack: Any) -> datetime | None:
    """Give when a stack was made: its stacking summary's ``created_at``.

    Parameters
    ----------
    stack : `StackConfigurationResult`
        The stack entry.

    Returns
    -------
    created_at : `datetime` or `None`
        The time, with a time zone, or `None` for a stack with no stacking
        summary.
    """
    summary = stack.quality.stacking
    if summary is None:
        return None
    made_at = summary.created_at
    return made_at if made_at.tzinfo is not None else made_at.replace(tzinfo=UTC)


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
    target: Any,
    *,
    spectral: bool,
    configurations: Iterable[ObservatoryConfiguration] = (),
    default_configuration_id: str | None = None,
) -> str | None:
    """Give the file of the target's newest stack of one kind.

    The library's analysis runs name their stack. Until the screens let the
    person choose one, a run the app starts without a choice takes the newest
    stack of the right kind: the one whose stacking summary has the latest
    ``created_at``. A stack with no stacking summary counts as older than any
    with one, and of two equally old stacks the one recorded later wins.
    When the default observatory configuration has a stack of the right kind,
    the newest of those is taken instead of the newest overall. The library
    never uses the default to choose a run's stack; this is the screens' and
    the app's own choice of what to open on.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that mark which filters are gratings.
    default_configuration_id : `str`, optional
        The id of the default observatory configuration.

    Returns
    -------
    path : `str` or `None`
        The newest matching stack's file. A target whose record has no
        matching entry gives its old recorded stack of that kind, or `None`
        when it has none.
    """
    known = list(configurations)
    floor = datetime.min.replace(tzinfo=UTC)
    candidates = [
        stack for stack in target.stacks if stack.stacked_image and is_spectrum(stack, known) == spectral
    ]
    of_default = [stack for stack in candidates if stack.configuration_id == default_configuration_id]
    if default_configuration_id and of_default:
        candidates = of_default
    newest: Any = None
    newest_time = floor
    for stack in candidates:
        made_at = stack_created_at(stack) or floor
        if newest is None or made_at >= newest_time:
            newest, newest_time = stack, made_at
    if newest is not None:
        return str(newest.stacked_image)
    recorded = target.spectral_stacking if spectral else target.stacking
    return recorded.stacked_image or None


def _same_path(first: str | None, second: str | None) -> bool:
    """Say whether two recorded paths name the same file.

    Parameters
    ----------
    first, second : `str` or `None`
        The paths.

    Returns
    -------
    same : `bool`
        `True` when both are set and resolve to the same path.
    """
    return bool(first) and bool(second) and os.path.realpath(str(first)) == os.path.realpath(str(second))


def find_stack(target: Any, stack_path: str) -> Any | None:
    """Find the entry of ``target.stacks`` whose stacked file is a path.

    Parameters
    ----------
    target : `Target`
        The target.
    stack_path : `str`
        The stack's file.

    Returns
    -------
    stack : `StackConfigurationResult` or `None`
        The entry, or `None` when no stack of the target has that file.
    """
    return next((stack for stack in target.stacks if _same_path(stack.stacked_image, stack_path)), None)


def stack_listing(target: Any) -> list[str]:
    """List a target's stacks as short text, to name them in a message.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    listing : `list` [`str`]
        One line per stack: its configuration, filter and file.
    """
    return [
        f"{stack.configuration_key} {stack.filter}: {stack.stacked_image}"
        for stack in target.stacks
        if stack.stacked_image
    ]
