"""Purpose: Find a target's stack entries and list the stacks a run used.

Description: A target keeps one entry per stack in ``target.stacks``, images
and spectra together. A stack is a spectrum when its filter is a grating of
its observatory configuration (``ObservatoryConfiguration.filters``). These
plain functions tell the two apart, look an entry up by its file and build
the ``stacks_used`` list a photometry or spectroscopy summary records, and
pick the newest stack of a kind. They are kept here, not on the model, so
the record holds data only.
"""

import os
from collections.abc import Iterable
from datetime import UTC, datetime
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


def stacking_summary_for_path(target: Any, path: str | None) -> Any | None:
    """Give the stacking summary of the target's stack whose file is ``path``.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str` or `None`
        A stacked image path.

    Returns
    -------
    summary : `StackQualitySummary` or `None`
        ``quality.stacking`` of the entry naming the same file, or `None` when
        there is no such entry or it has no stacking summary.
    """
    entry = stack_entry_for_path(target, path)
    return None if entry is None else entry.quality.stacking


def stack_made_at(stack: Any) -> datetime | None:
    """Give the time a stack was made, from its stacking summary.

    Parameters
    ----------
    stack : `StackConfigurationResult`
        The stack entry.

    Returns
    -------
    made_at : `datetime` or `None`
        ``quality.stacking.created_at`` with a time zone (a bare time is taken
        to be UTC), or `None` when the stack has no stacking summary.
    """
    summary = getattr(getattr(stack, "quality", None), "stacking", None)
    if summary is None:
        return None
    moment = summary.created_at
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def newest_stack_of(target: Any, *, spectral: bool, configurations: Iterable[Any] = ()) -> Any | None:
    """Pick the newest stack of one kind that has a file.

    The newest is the one with the latest ``quality.stacking.created_at``. A
    stack with no stacking summary counts as older than any with one, and of
    two equally old stacks the one recorded later wins.

    Parameters
    ----------
    target : `Target`
        The target. A stand-in without ``stacks`` has none.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.
    configurations : `iterable` [`ObservatoryConfiguration`], optional
        The configurations that say which filters are gratings.

    Returns
    -------
    stack : `StackConfigurationResult` or `None`
        The newest stack with a ``stacked_image``, or `None` when there is
        none.
    """
    candidates = [
        stack for stack in _stacks_of_kind(target, configurations, spectral=spectral) if stack.stacked_image
    ]
    if not candidates:
        return None
    floor = datetime.min.replace(tzinfo=UTC)
    newest = candidates[0]
    for stack in candidates[1:]:
        if (stack_made_at(stack) or floor) >= (stack_made_at(newest) or floor):
            newest = stack
    return newest


def newest_stack_path(target: Any, *, spectral: bool) -> str | None:
    """Give the file of the newest stack of one kind, for a run naming none.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.

    Returns
    -------
    path : `str` or `None`
        The newest entry's ``stacked_image`` (see `newest_stack_of`), or
        `None` when there is none.
    """
    entry = newest_stack_of(target, spectral=spectral)
    return str(entry.stacked_image) if entry is not None else None


def stacks_used_of(target: Any, *, spectral: bool, stack_path: str | None = None) -> list[StackUsed]:
    """List the stack a summary on the target names as used.

    Parameters
    ----------
    target : `Target`
        The target.
    spectral : `bool`
        `True` for the spectral stacks, `False` for the image stacks.
    stack_path : `str`, optional
        The stack the run was named for. Left out, the newest stack of the
        kind (see `newest_stack_of`).

    Returns
    -------
    used : `list` [`StackUsed`]
        The one stack the run used. A named file that is no entry of the
        target is listed by its path alone. With no named stack and no entry,
        the list is empty.
    """
    if stack_path:
        entry = stack_entry_for_path(target, stack_path)
        if entry is None:
            return [StackUsed(path=str(stack_path))]
        return [StackUsed(configuration_id=entry.configuration_id, path=entry.stacked_image)]
    entry = newest_stack_of(target, spectral=spectral)
    if entry is not None:
        return [StackUsed(configuration_id=entry.configuration_id, path=entry.stacked_image)]
    return []
