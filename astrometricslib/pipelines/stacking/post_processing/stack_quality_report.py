"""Purpose: Build the stack reports that the processing API returns.

Description: Two reads about a finished stack live here, so the API
methods only check their arguments:

* `stack_path_of` finds the file of a target's newest imaging or spectral
  stack.
* `stack_quality_report` measures one stack file: the star width (FWHM), the
  share of pixels rejected (from the rejection map Siril wrote beside the
  stack), and the frame registration (from the ``_Registration.seq`` file
  beside it). It can also compare the stack with the previous stack the
  last restack kept, or with any other stack file.

Nothing here writes a file.
"""

import os
from collections.abc import Collection
from typing import Literal

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.foundation.errors import NotFoundError
from astrometricslib.foundation.run_bases import StarWidthEstimator, star_width_on_scale
from astrometricslib.models.quality.quality_reports import RegistrationRow, StackQualityReport
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path

__all__ = ["STACK_QUALITY_SECTIONS", "stack_path_of", "stack_quality_report"]

SIRIL_REGISTRATION_WIDTH_ESTIMATOR = "Siril registration"
"""The name of the plain FWHM that Siril writes for each frame when it
registers a stack. It has no measured ratio to the one star-width scale of the
library."""

STACK_QUALITY_SECTIONS = ("fwhm", "rejected_fraction", "registration")
"""The sections `stack_quality_report` can measure."""

StackKind = Literal["imaging", "spectral"]


def stack_path_of(target: Target, kind: StackKind) -> str:
    """Find the file of a target's newest stack of one kind.

    Parameters
    ----------
    target : `Target`
        The target.
    kind : {"imaging", "spectral"}
        Which stack.

    Returns
    -------
    path : `str`
        The path of the stack.

    Raises
    ------
    NotFoundError
        If the target has no stack of that kind.
    """
    path = newest_stack_path(target, spectral=kind == "spectral")
    if not path:
        raise NotFoundError(
            f"Target '{target.id}' has no {'spectral ' if kind == 'spectral' else ''}stack.",
            details={"target": target.id, "kind": kind},
        )
    return str(path)


def stack_quality_report(
    stack_path: str,
    target_id: str | None,
    include: Collection[str],
    compare_to: str | None,
    is_spectral: bool = False,
    drivers: Drivers | None = None,
) -> StackQualityReport:
    """Measure a stack and, if asked, compare it with another stack.

    Parameters
    ----------
    stack_path : `str`
        The stack to measure.
    target_id : `str` or `None`
        The target the stack belongs to, if known.
    include : `Collection` [`str`]
        The sections to measure, from `STACK_QUALITY_SECTIONS`.
    compare_to : `str` or `None`
        ``"previous"`` compares with the stack the last restack kept in the
        ``_previous`` folder. Any other text is the path of a stack to
        compare with. The other stack is ``before``; this one is ``after``.
    is_spectral : `bool`, optional
        Whether the stack is a spectral stack. Its noise in empty sky is then
        reported as not measured.
    drivers : `Drivers`, optional
        The outside services the caller chose, for any plate solve of the
        stack. Any left out is the built-in one.

    Returns
    -------
    report : `StackQualityReport`
        The measurements asked for. A section that could not be measured
        is `None`, with a sentence in ``notes``.

    Raises
    ------
    NotFoundError
        If the stack file, or the stack to compare with, does not exist.
    """
    from astrometricslib._internal.drivers.siril.core.output_parsing import (
        measure_rejected_fraction,
        parse_seq_file,
    )
    from astrometricslib.pipelines.stacking.post_processing.previous_stack import previous_stack_path
    from astrometricslib.pipelines.stacking.post_processing.stack_comparison import (
        compare_stacks,
        measure_stack_fwhm,
    )

    if not os.path.isfile(stack_path):
        raise NotFoundError(f"There is no stack file at {stack_path}.", details={"path": stack_path})
    report = StackQualityReport(stack_path=stack_path, target_id=target_id, included=sorted(include))
    notes: list[str] = []
    if "fwhm" in include:
        report.fwhm_px = measure_stack_fwhm(stack_path)
        if report.fwhm_px is None:
            notes.append("The star width could not be measured: too few stars could be measured.")
        else:
            report.fwhm_estimator = StarWidthEstimator.STACK_SIRIL.value
            report.fwhm_on_scale_px = float(
                star_width_on_scale(report.fwhm_px, StarWidthEstimator.STACK_SIRIL)
            )
    if "rejected_fraction" in include:
        report.rejected_fraction = measure_rejected_fraction(stack_path)
        if report.rejected_fraction is None:
            notes.append("No rejection map was written beside this stack.")
    if "registration" in include:
        seq_path = os.path.splitext(stack_path)[0] + "_Registration.seq"
        if os.path.isfile(seq_path):
            report.registration = [RegistrationRow(**row) for row in parse_seq_file(seq_path)]
            report.registration_fwhm_estimator = SIRIL_REGISTRATION_WIDTH_ESTIMATOR
        else:
            notes.append("No _Registration.seq file was kept beside this stack.")
    if compare_to == "previous":
        previous = previous_stack_path(stack_path)
        if previous is None:
            notes.append("No previous stack is kept, so there is nothing to compare with.")
        else:
            report.comparison = compare_stacks(previous, stack_path, is_spectral=is_spectral, drivers=drivers)
    elif compare_to:
        if not os.path.isfile(compare_to):
            raise NotFoundError(f"There is no stack file at {compare_to}.", details={"path": compare_to})
        report.comparison = compare_stacks(compare_to, stack_path, is_spectral=is_spectral, drivers=drivers)
    report.notes = notes
    return report
