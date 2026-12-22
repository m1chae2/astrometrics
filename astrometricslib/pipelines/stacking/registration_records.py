"""Purpose: Record how the stacking program registered each frame.

Description: Registration lines every frame up with one reference frame. The
stacking program reports facts about each frame while it does so: star width,
roundness, shift and more. This module copies those facts onto each frame's
record, finds the reference frame, and checks how well the zero-order star
of spectral frames was tracked. It sets fields on the frames and on the
stack's quality summary.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astrometricslib.models.quality.quality_summary import StackQualitySummary

__all__ = ["check_spectral_registration_quality", "update_frame_registration_results"]


def update_frame_registration_results(
    summary: StackQualitySummary,
    stacked_path: str,
    target_frames: list[Any],
    diagnostics: dict,
) -> None:
    """Record Siril's per-frame registration facts, find the reference frame.

    Per-frame registration facts (Siril's own findstar pass, computed
    for free during registration) are recorded onto each `FrameRecord`
    for later pipelines/runs to read, not used for any verdict here.
    Frame order in the .seq file follows Siril's own symlink submission
    order, which can differ from `target_frames`' order (corrupt/wrong-
    camera frames get filtered during symlinking) --
    `symlinked_light_paths` is the authoritative alignment reference,
    same discipline the spectral registration check uses.

    Also identifies the registration reference frame -- the one Siril
    aligned every other frame to, i.e. the frame whose transform is the
    identity (no shift of its own) -- and records it onto
    `summary.stacking_metrics`.
    """
    from astrometricslib.pipelines.stacking.post_processing.stack_membership import (
        registration_reference_from_diagnostics,
    )

    registration_frames = diagnostics.get("registration_frames", [])
    registration_frame_paths = diagnostics.get("symlinked_light_paths", [])

    # Siril aligns every frame to one reference, so a poor reference fails the
    # whole stack -- M 42 aborted with "Found 0 stars in reference" and
    # nothing recorded which frame that was. The reference is the frame whose
    # transform is the identity; `registration_reference_from_diagnostics`
    # names it only when it is certain.
    reference = registration_reference_from_diagnostics(diagnostics)
    if reference is not None:
        summary.stacking_metrics.registration_reference_frame = reference[0]
        summary.stacking_metrics.registration_reference_star_count = reference[1]

    if len(registration_frame_paths) == len(registration_frames):
        frame_by_path = {frame.path: frame for frame in target_frames}
        for frame_path, registration_facts in zip(
            registration_frame_paths, registration_frames, strict=False
        ):
            frame = frame_by_path.get(frame_path)
            if frame is None:
                continue
            # Normally the first run's measurements win, so a
            # target stacked twice (standard then spectral) does
            # not have its facts clobbered by the second pass.
            # The exception is a frame carrying shifts that are
            # known to be degenerate: runs before the
            # registration-sequence fix preserved the *registered*
            # sequence, whose frames are already aligned and so
            # recorded dx=dy=0 for every frame. A non-zero shift
            # now available for that same frame is real data
            # replacing a known-bad zero, so it is allowed
            # through. A genuine reference frame also has
            # dx=dy=0, but this run offers 0 for it too, so it is
            # never rewritten.
            has_existing_facts = frame.quality.star_width_px is not None
            stored_shift_is_degenerate = (
                not frame.quality._registration_dx_px and not frame.quality._registration_dy_px
            )
            run_offers_real_shift = bool(registration_facts["dx"] or registration_facts["dy"])
            if has_existing_facts and not (stored_shift_is_degenerate and run_offers_real_shift):
                # A frame stacked before the roundness was kept gets it now:
                # only a restack measures it again.
                if frame.quality.star_roundness is None:
                    frame.quality.star_roundness = registration_facts.get("roundness")
                continue
            frame.quality.star_width_px = registration_facts["fwhm_px"]
            frame.quality.star_roundness = registration_facts["roundness"]
            frame.quality._registration_dx_px = registration_facts["dx"]
            frame.quality._registration_dy_px = registration_facts["dy"]


def check_spectral_registration_quality(
    summary: StackQualitySummary, stacked_path: str, diagnostics: dict
) -> None:
    """Flag frames with spectral zero-order-star tracking concerns.

    Checks matched star count, fit RMSE, and position/brightness
    stability for the zero-order star -- not a whole-field FWHM
    comparison -- see `registration_quality.py`'s module docstring for
    why. Requires `frame_paths`, `seq_frames`, and `zero_order_stars`
    to be index-aligned; all three are populated by the Siril
    driver's stacking package during the same registration pass the real
    stack already ran (`parse_seq_file` reads the preserved .seq file,
    mirroring the standard-imaging FWHM check; `zero_order_stars` comes
    from `diagnostics` since spectral .lst files aren't preserved as
    files, only parsed in place before the scratch directory is
    cleaned up).

    Sets `summary.stacking_metrics.spectral_registration_flags` in place.
    """
    from astrometricslib.models.quality.quality_summary import ExcludedFrame
    from astrometricslib.pipelines.spectroscopy.utilities.registration_quality import (
        evaluate_spectral_registration_quality,
    )

    seq_frames = diagnostics.get("registration_frames", [])
    zero_order_stars = diagnostics.get("zero_order_stars", [])
    frame_paths = diagnostics.get("symlinked_light_paths", [])

    if len(frame_paths) == len(seq_frames) == len(zero_order_stars) and frame_paths:
        flagged = evaluate_spectral_registration_quality(frame_paths, seq_frames, zero_order_stars)
        summary.stacking_metrics.spectral_registration_flags = [ExcludedFrame(**entry) for entry in flagged]
        summary.stacking_metrics.spectral_registration_checked = True
