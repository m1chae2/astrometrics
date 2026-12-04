"""Purpose: Find a target's stack entries and list the stacks a run used.

Description: A target keeps one entry per stack in ``stacking.stacks`` (and
``spectral_stacking.stacks``). These plain functions look an entry up by its
file and build the ``stacks_used`` list a photometry or spectroscopy
summary records. They are kept here, not on the model, so the record holds
data only.
"""

import os
from typing import Any

from astrometricslib.models.quality.quality_summary import StackUsed


def stack_entry_for_path(stacking: Any, path: str | None) -> Any | None:
    """Find the stack entry whose stacked file is ``path``.

    Parameters
    ----------
    stacking : `TargetStackingResult`
        The target's imaging or spectral stacking record.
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
    for entry in stacking.stacks:
        entry_path = entry.path or entry.stacked_image
        if entry_path and os.path.realpath(entry_path) == wanted:
            return entry
    return None


def stacks_used_of(stacking: Any) -> list[StackUsed]:
    """List the stacks of a stacking record, for a summary to name as used.

    Parameters
    ----------
    stacking : `TargetStackingResult`
        The target's imaging or spectral stacking record.

    Returns
    -------
    used : `list` [`StackUsed`]
        One item per entry that has a file. With no entries but a
        ``stacked_image``, that one file.
    """
    used = [
        StackUsed(configuration_id=entry.configuration_id, path=entry.path or entry.stacked_image)
        for entry in stacking.stacks
        if entry.path or entry.stacked_image
    ]
    if not used and stacking.stacked_image:
        used = [StackUsed(path=stacking.stacked_image)]
    return used
