"""The sentences of the stacking notices that are not gates.

The stacking stage stores these sentences as the reasons of its notice rows
(see `astrometricslib.pipelines.shared.quality.notices`). The functions here
are the one place that writes them.
"""

from astrometricslib.foundation.unsaved_run import in_unsaved_run

__all__ = [
    "exposure_group_flux_warning_reason",
    "exposure_group_left_out_reason",
    "exposure_group_not_judged_reason",
    "exposure_group_zero_order_reason",
    "flat_calibration_issue_reason",
    "frames_moved_to_excluded_reason",
    "nights_left_out_reason",
    "put_back_frames_kept_reason",
    "quality_assumed_reason",
    "single_frame_stack_reason",
    "stack_cropped_reason",
    "stack_turned_reason",
    "uncovered_flat_calibration_issues",
]


def frames_moved_to_excluded_reason(frame_count: int) -> str:
    """Write the sentence for frames the set-aside step moved.

    Parameters
    ----------
    frame_count : `int`
        How many frames were moved to the excluded folder.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    if in_unsaved_run():
        return f"{frame_count} frame(s) with clouds or trailed stars left out; their files were not moved"
    return f"{frame_count} frame(s) with clouds or trailed stars moved to the _excluded folder"


def nights_left_out_reason(nights: list[tuple[str, int, list[tuple[str, int]]]]) -> str:
    """Write the sentence for nights with no frame in the stack.

    Parameters
    ----------
    nights : `list` [`tuple`]
        For each night, its date (``YYYY-MM-DD``), how many of its frames
        were chosen for the stack, and each cause that left frames out with
        the number of frames it left out.

    Returns
    -------
    reason : `str`
        One part for each night.
    """
    return "; ".join(
        f"no frame of the night of {night} is in this stack ({frame_count} frame(s) chosen): "
        + ", ".join(f"{cause} ({count})" for cause, count in causes)
        for night, frame_count, causes in nights
    )


def put_back_frames_kept_reason(notes: list[str]) -> str:
    """Write the sentence for put-back frames that failed a check.

    Parameters
    ----------
    notes : `list` [`str`]
        What each check found, one entry for each frame or exposure group.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return "used because they were put back by hand, although a quality check fails: " + "; ".join(notes)


def quality_assumed_reason(depth: str, effective_exposure: str) -> str:
    """Write the sentence for stack numbers that rest on an assumption.

    Parameters
    ----------
    depth : `str`
        What the faintest star reached assumes. Empty when it assumes nothing.
    effective_exposure : `str`
        The same for the effective exposure.

    Returns
    -------
    reason : `str`
        The sentences, one for each number that assumes something.
    """
    named = (("faintest star reached", depth), ("effective exposure", effective_exposure))
    return " ".join(f"The {name} rests on an assumption: {why}" for name, why in named if why)


def single_frame_stack_reason() -> str:
    """Write the sentence for a stack made from one frame.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return "single-frame stack: no rejection/registration quality processing applied"


def exposure_group_left_out_reason(exposure_s: float, left_out_reason: str) -> str:
    """Write the sentence for an exposure group left out of the stack.

    Parameters
    ----------
    exposure_s : `float`
        The exposure length of the group.
    left_out_reason : `str`
        Why the group was left out, as the stacker wrote it.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"the {exposure_s:g} s exposure group {left_out_reason}"


def exposure_group_zero_order_reason(exposure_s: float, siril_reason: str) -> str:
    """Write the sentence for a group shifted onto its zero-order star.

    Parameters
    ----------
    exposure_s : `float`
        The exposure length of the group.
    siril_reason : `str`
        Why Siril did not line the group up, in Siril's own words.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return (
        f"the {exposure_s:g} s exposure group was lined up by its zero-order star, "
        f"not by Siril: {siril_reason}"
    )


def exposure_group_flux_warning_reason(exposure_s: float, flux_warning: str) -> str:
    """Write the sentence for a kept group whose stack drifted in flux.

    Parameters
    ----------
    exposure_s : `float`
        The exposure length of the group.
    flux_warning : `str`
        The sentence the flux check wrote, which continues "the N s exposure
        group ...".

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"the {exposure_s:g} s exposure group {flux_warning}"


def exposure_group_not_judged_reason(exposure_s: float, not_judged_reason: str) -> str:
    """Write the sentence for a group the brightness check did not judge.

    Parameters
    ----------
    exposure_s : `float`
        The exposure length of the group.
    not_judged_reason : `str`
        Why it was not judged, as the gain measurement wrote it.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"the {exposure_s:g} s exposure group {not_judged_reason}"


def flat_calibration_issue_reason(issue: str) -> str:
    """Write the sentence for one flat calibration issue.

    Parameters
    ----------
    issue : `str`
        An issue sentence from the flat assessment.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"flat calibration: {issue}"


def uncovered_flat_calibration_issues(issues: list[str]) -> list[str]:
    """List the flat issues that no flat gate reports.

    The ``flat_level`` gate reports the first faint or bright issue and the
    ``flat_noise`` gate the first noisy one; an unreadable set fails the level
    gate. Any other issue, such as "not smoothed" for a color sensor, or a
    second level issue, is reported by no gate, so it needs a notice row.

    Parameters
    ----------
    issues : `list` [`str`]
        The issue sentences of the flat assessment.

    Returns
    -------
    uncovered : `list` [`str`]
        The issues no gate reports, in order.
    """
    from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import (
        BRIGHT_FLAT_ISSUE_PREFIX,
        FAINT_FLAT_ISSUE_PREFIX,
        NOISY_FLAT_ISSUE_PREFIX,
        UNREADABLE_FLATS_ISSUE,
    )

    level_issues = [
        issue for issue in issues if issue.startswith((FAINT_FLAT_ISSUE_PREFIX, BRIGHT_FLAT_ISSUE_PREFIX))
    ]
    noise_issues = [issue for issue in issues if issue.startswith(NOISY_FLAT_ISSUE_PREFIX)]
    covered = {UNREADABLE_FLATS_ISSUE, *level_issues[:1], *noise_issues[:1]}
    return [issue for issue in issues if issue not in covered]


def stack_cropped_reason(crop_reason: str) -> str:
    """Write the sentence for a stack whose edges were cropped.

    Parameters
    ----------
    crop_reason : `str`
        The crop's own reason, with the sides, pixels, frame counts and the
        rule's numbers.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"stack cropped at the edges: {crop_reason}"


def stack_turned_reason(turn_reason: str) -> str:
    """Write the sentence for a stack that was turned by a quarter turn.

    Parameters
    ----------
    turn_reason : `str`
        The turn's own reason, with the degrees turned and where the top of
        the picture pointed before and after.

    Returns
    -------
    reason : `str`
        The sentence.
    """
    return f"stack turned so that north is near the top: {turn_reason}"
