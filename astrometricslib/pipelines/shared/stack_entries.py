"""Purpose: Find a target's stack entries and list the stacks a run used.

Description: A target keeps one entry per stack in ``target.stacks``, images
and spectra together. A stack is a spectrum when its filter is a grating of
its observatory configuration (``ObservatoryConfiguration.filters``). These
plain functions tell the two apart, look an entry up by its file and build
the ``stacks_used`` list a photometry or spectroscopy summary records. They
are kept here, not on the model, so the record holds data only.
"""

import os
from collections.abc import Iterable
from typing import Any

from astrometricslib.models.quality.quality_summary import StackUsed
from astrometricslib.utilities.frame_identity import frame_is_spectral


def stack_is_spectrum(stack: Any, configuration: Any | None = None) -> bool:
    """Say whether a stack is a spectrum.

    A stack is a spectrum when its filter is a grating of its observatory
    configuration. When the configuration is not given, or does not list the
    filter yet, the filter's name decides: the library's spectroscopy filter
    (``Star Analyzer 200``) is a grating.

    Parameters
    ----------
    stack : `StackConfigurationResult`
        The stack entry.
    configuration : `ObservatoryConfiguration`, optional
        The stack's configuration, with its ``filters``.

    Returns
    -------
    is_spectrum : `bool`
        `True` for a spectrum, `False` for an image.
    """
    filter_name = getattr(stack, "filter", "")
    if configuration is not None:
        for known in getattr(configuration, "filters", ()):
            if known.name == filter_name:
                return bool(known.grating)
    return frame_is_spectral({"filter": filter_name})


def imaging_stacks_of(target: Any, configurations: Iterable[Any] = ()) -> list[Any]:
    """List a target's image stacks, in their recorded order.

    Parameters
    ----------
    target : `Target`
        The target. A stand-in without ``stacks`` has none.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that say which filters are gratings. Left out, the
        filter's name decides (see `stack_is_spectrum`).

    Returns
    -------
    stacks : `list` [`StackConfigurationResult`]
        The entries that are not spectra.
    """
    return _stacks_of_kind(target, configurations, spectral=False)


def spectral_stacks_of(target: Any, configurations: Iterable[Any] = ()) -> list[Any]:
    """List a target's spectral stacks, in their recorded order.

    Parameters
    ----------
    target : `Target`
        The target. A stand-in without ``stacks`` has none.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that say which filters are gratings. Left out, the
        filter's name decides (see `stack_is_spectrum`).

    Returns
    -------
    stacks : `list` [`StackConfigurationResult`]
        The entries that are spectra.
    """
    return _stacks_of_kind(target, configurations, spectral=True)


def _stacks_of_kind(target: Any, configurations: Iterable[Any], *, spectral: bool) -> list[Any]:
    """List the image or the spectral stacks of a target.

    Parameters
    ----------
    target : `Target`
        The target.
    configurations : `iterable` [`ObservatoryConfiguration`]
        The configurations that say which filters are gratings.
    spectral : `bool`
        `True` for the spectra, `False` for the images.

    Returns
    -------
    stacks : `list` [`StackConfigurationResult`]
        The matching entries, in their recorded order.
    """
    by_id = {configuration.id: configuration for configuration in configurations}
    return [
        stack
        for stack in getattr(target, "stacks", None) or []
        if stack_is_spectrum(stack, by_id.get(getattr(stack, "configuration_id", None))) == spectral
    ]


def stack_entry_for_path(target: Any, path: str | None) -> Any | None:
    """Find the stack entry whose stacked file is ``path``.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str` or `None`
        A stacked image path.

    Returns
    -------
    entry : `StackConfigurationResult` or `None`
        The entry naming the same file, or `None` when there is none.
    """
    if not path:
        return None
    wanted = os.path.realpath(path)
    for entry in target.stacks:
        if entry.stacked_image and os.path.realpath(entry.stacked_image) == wanted:
            return entry
    return None


def stacks_used_of(target: Any, *, spectral: bool) -> list[StackUsed]:
    """List the stacks of one kind, for a summary to name as used.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.

    Returns
    -------
    used : `list` [`StackUsed`]
        One item per entry that has a file. With no entries but a recorded
        ``stacked_image``, that one file.
    """
    used = [
        StackUsed(configuration_id=entry.configuration_id, path=entry.stacked_image)
        for entry in _stacks_of_kind(target, (), spectral=spectral)
        if entry.stacked_image
    ]
    recorded = target.spectral_stacking if spectral else target.stacking
    if not used and recorded.stacked_image:
        used = [StackUsed(path=recorded.stacked_image)]
    return used
