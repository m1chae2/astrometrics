"""Purpose: Fit a frame's pixels to the stack's pixels by matching stars.

Description: Some frames have no registration transform in the stack's
record (the stack could not align them, or they came in later). To place
photometry apertures on such a frame, this module matches the stars detected
in the frame with the stack's star list, projected through the stack's sky
map into the stack's pixel grid, and fits an affine map (shift, rotation and
a small scale change) from the frame's pixels to the stack's pixels.

The match needs no first guess. It tries the four quarter turns, each with a
few degrees of slack, and votes on the shift that lines up the most star
pairs. It then pairs each frame star with its nearest stack star, keeps the
pairs that agree with one affine map (RANSAC, random sample consensus, from
`skimage.measure`), and refits on every pair inside a tight radius. The fit
is refused, with a reason, when it fails any of four checks: enough matches,
a small fit RMS (root mean square), a scale near one with no shear, and
matches spread over at least three quadrants of the frame.

The study that set the limits (issue #230, M 27: ZWO ASI533MM Pro on a 405 mm
refractor, 12 frames) is in register entry PHO-30. This module touches no
file; it works on arrays only.
"""

from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree
from skimage.measure import ransac
from skimage.transform import AffineTransform

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

# The fewest star pairs a fit may rest on. On the 12 study frames a right fit
# held 101 to 307 pairs (frame 092, a dithered frame with a small overlap,
# had the fewest). A wrong lock held at most 12 pairs (the ones the vote
# produced on frame 092 when it locked on noise). 40 sits between them, well
# above the 12 and under half the smallest right fit.
MINIMUM_MATCHED_STARS = TunedParameter(
    name="shared.frame_star_match_minimum_matches",
    default=40,
    unit="stars",
    description="Fewest star pairs a frame-to-stack fit may rest on.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The largest RMS of the pair distances after the fit, in pixels. Right fits
# on the 12 study frames had 0.139 to 0.306 px. The limit is 0.5 px, 1.6 times
# the largest, and a quarter of the final pairing radius below. A fit whose
# pairs scatter more than that is following noise, not a star pattern.
MAXIMUM_FIT_RMS_PX = TunedParameter(
    name="shared.frame_star_match_maximum_fit_rms_px",
    default=0.5,
    unit="px",
    description="Largest RMS distance of matched stars after the frame-to-stack fit.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# How far the fitted scale may lie from one. The frame and the stack come from
# the same optics, so the scale is one. The study fits had |scale - 1| up to
# 4.7e-4 (frames with a few arcseconds of atmospheric and optical distortion).
# 1e-3 is twice that, and is 3 px over a 3,000 px frame, which would move
# apertures off their stars at the frame's edge.
MAXIMUM_SCALE_ERROR = TunedParameter(
    name="shared.frame_star_match_maximum_scale_error",
    default=1e-3,
    unit="fraction",
    description="Largest distance of the fitted scale from one.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# How far the fitted axes may lie from square, as the cosine of the angle
# between the images of the frame's x and y axes (zero for no shear). The
# study fits had at most 5.1e-5. 1e-3 is 20 times that and equal to the scale
# limit, so shear and scale errors move an edge star by the same 3 px at most.
MAXIMUM_SHEAR = TunedParameter(
    name="shared.frame_star_match_maximum_shear",
    default=1e-3,
    unit="fraction",
    description="Largest cosine of the angle between the fitted axes.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The fewest matched stars a quadrant of the frame must hold to count as
# covered. A fit needs matches in at least three quadrants (below). A pattern
# found only in one part of the frame can fix the shift while the rotation and
# scale stay free. The study fits had 14 or more pairs in every quadrant
# (frame 092, with its 195 px dither, the fewest; most had 50 to 100). 5 stars
# is the least that accidental pairs do not reach: at the 2 px pairing radius
# and the study's star density, chance gives about 0.3 pairs per whole frame.
MINIMUM_MATCHES_PER_QUADRANT = TunedParameter(
    name="shared.frame_star_match_minimum_matches_per_quadrant",
    default=5,
    unit="stars",
    description="Fewest matched stars for a frame quadrant to count as covered.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# How many quadrants must be covered. Three of four leaves room for a dithered
# frame that overlaps the stack in only part of its area (study frame 092 is
# shifted by 195 px) and still pins the rotation and scale.
MINIMUM_COVERED_QUADRANTS = TunedParameter(
    name="shared.frame_star_match_minimum_covered_quadrants",
    default=3,
    unit="quadrants",
    description="Fewest frame quadrants that must hold matched stars.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The distance inside which a frame star and a stack star count as the same
# star in the final pairing, in pixels. The right fits had an RMS of 0.14 to
# 0.31 px, so 2 px is more than six times the RMS, and it is under the typical
# spacing of stars in the study's field, which keeps accidental pairs rare.
FINAL_PAIRING_RADIUS_PX = TunedParameter(
    name="shared.frame_star_match_final_pairing_radius_px",
    default=2.0,
    unit="px",
    description="Distance inside which a frame star and a stack star count as the same star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The distance inside which RANSAC may pair a frame star with a stack star
# after the vote, in pixels. The vote leaves a residual from its bin size and
# from any rotation between the tried angles: 24 px bins and 1 degree steps
# leave at most about 13 px (half a degree over 1,500 px), so 40 px holds
# every right pair while the wrong pairs stay a minority that RANSAC rejects.
CANDIDATE_PAIRING_RADIUS_PX = TunedParameter(
    name="shared.frame_star_match_candidate_pairing_radius_px",
    default=40.0,
    unit="px",
    description="Distance inside which RANSAC may pair a frame star with a stack star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The distance a pair may lie from the RANSAC model and still count as an
# inlier, in pixels. It is three times the largest study RMS (0.306 px,
# rounded to 0.33), so a right pair passes at 3 sigma, and it is half the
# final pairing radius, so a candidate must be a close match, not just near.
RANSAC_RESIDUAL_THRESHOLD_PX = TunedParameter(
    name="shared.frame_star_match_ransac_residual_threshold_px",
    default=1.0,
    unit="px",
    description="Distance from the RANSAC model within which a pair counts as an inlier.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# How many random three-pair samples RANSAC tries. With a right inlier share
# of 15% or more of the candidate pairs (the study's lowest was about 20%),
# a sample of three is all inliers with chance 0.15^3 = 0.34%, so 2000 samples
# miss it with chance (1 - 0.0034)^2000 = 0.1%.
RANSAC_MAXIMUM_TRIALS = TunedParameter(
    name="shared.frame_star_match_ransac_maximum_trials",
    default=2000,
    unit="samples",
    description="Number of random three-pair samples RANSAC tries.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The numbers of brightest stars the vote uses. Frame stars come from the
# frame's own detections, stack stars from the stack's list. Study frame 092
# overlaps the stack by about 90% and found its shift only with 400 and
# 1,500 stars (150 and 500 gave a wrong peak with 17 votes against 76).
VOTE_FRAME_STAR_COUNT = TunedParameter(
    name="shared.frame_star_match_vote_frame_star_count",
    default=400,
    unit="stars",
    description="Number of brightest frame stars the shift vote uses.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)
VOTE_STACK_STAR_COUNT = TunedParameter(
    name="shared.frame_star_match_vote_stack_star_count",
    default=1500,
    unit="stars",
    description="Number of brightest stack stars the shift vote uses.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# The width of one vote bin, in pixels. It must hold the shift error that a
# 1 degree angle step leaves: half a degree over a 1,500 px radius is 13 px,
# so a 24 px bin keeps the true pairs together.
VOTE_BIN_WIDTH_PX = TunedParameter(
    name="shared.frame_star_match_vote_bin_width_px",
    default=24.0,
    unit="px",
    description="Width of one bin in the vote on the shift between frame and stack.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

# How far from each quarter turn the vote tries rotations, and the step. The
# study frames lay within 1 degree of a quarter turn (field rotation over a
# night and a mount flip). 6 degrees is six times that, and 1 degree is the
# step the bin width above is sized for.
VOTE_ANGLE_RANGE_DEG = TunedParameter(
    name="shared.frame_star_match_vote_angle_range_deg",
    default=6.0,
    unit="degrees",
    description="How far from each quarter turn the vote tries rotations.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)
VOTE_ANGLE_STEP_DEG = TunedParameter(
    name="shared.frame_star_match_vote_angle_step_deg",
    default=1.0,
    unit="degrees",
    description="Step between the rotations the vote tries.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-30",
    status=EvidenceStatus.MEASURED,
    measured_on=("M 27",),
)

_QUARTER_TURN_DEGREES = 90.0
_QUADRANT_COUNT = 4


@dataclass(frozen=True)
class FrameStarMatch:
    """The result of matching one frame's stars with the stack's stars.

    Attributes
    ----------
    transform : `numpy.ndarray` or `None`
        A 2 by 3 affine map from the frame's pixel coordinates to the
        stack's pixel coordinates (both 0-based, x then y), or `None` when
        the fit was refused.
    reason : `str` or `None`
        Why the fit was refused; `None` when it was accepted.
    matched_count : `int`
        Number of star pairs the final fit used (0 when no fit was tried).
    fit_rms_px : `float` or `None`
        RMS distance of the pairs after the fit, in pixels.
    """

    transform: np.ndarray | None
    reason: str | None
    matched_count: int
    fit_rms_px: float | None


def _refused(reason: str, matched_count: int = 0, fit_rms_px: float | None = None) -> FrameStarMatch:
    """Build the result of a refused fit.

    Parameters
    ----------
    reason : `str`
        Why the fit was refused.
    matched_count : `int`, optional
        Number of pairs found before the refusal.
    fit_rms_px : `float`, optional
        RMS distance of those pairs, when a fit was made.

    Returns
    -------
    result : `FrameStarMatch`
        A result with no transform.
    """
    return FrameStarMatch(None, reason, matched_count, fit_rms_px)


def _vote_for_start_transform(
    frame_x: np.ndarray,
    frame_y: np.ndarray,
    stack_x: np.ndarray,
    stack_y: np.ndarray,
    frame_width: int,
    frame_height: int,
) -> np.ndarray:
    """Find the rotation and shift that line up the most star pairs.

    For each trial rotation about the frame's center, every offset between a
    rotated frame star and a stack star is counted in a 2-D histogram. The
    true shift makes a peak, because all true pairs share one offset.

    Parameters
    ----------
    frame_x, frame_y : `numpy.ndarray`
        Frame star positions in pixels, brightest first.
    stack_x, stack_y : `numpy.ndarray`
        Stack star positions in pixels, brightest first.
    frame_width, frame_height : `int`
        Frame size in pixels.

    Returns
    -------
    transform : `numpy.ndarray`
        A 2 by 3 affine map (rotation and shift) from frame to stack pixels.
    """
    frame_count = int(resolve(VOTE_FRAME_STAR_COUNT).value)
    stack_count = int(resolve(VOTE_STACK_STAR_COUNT).value)
    bin_width = float(resolve(VOTE_BIN_WIDTH_PX).value)
    angle_range = float(resolve(VOTE_ANGLE_RANGE_DEG).value)
    angle_step = float(resolve(VOTE_ANGLE_STEP_DEG).value)
    center_x = (frame_width - 1) / 2.0
    center_y = (frame_height - 1) / 2.0
    search = float(max(frame_width, frame_height))
    bin_count = int(np.ceil(2.0 * search / bin_width))
    target_x = stack_x[:stack_count]
    target_y = stack_y[:stack_count]
    best_votes = -1
    best_transform = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    deltas = np.arange(-angle_range, angle_range + 0.5 * angle_step, angle_step)
    for turn in range(_QUADRANT_COUNT):
        for delta in deltas:
            angle = np.deg2rad(turn * _QUARTER_TURN_DEGREES + delta)
            cosine, sine = np.cos(angle), np.sin(angle)
            rotated_x = cosine * (frame_x[:frame_count] - center_x) - sine * (
                frame_y[:frame_count] - center_y
            )
            rotated_y = sine * (frame_x[:frame_count] - center_x) + cosine * (
                frame_y[:frame_count] - center_y
            )
            offset_x = (target_x[None, :] - rotated_x[:, None]).ravel()
            offset_y = (target_y[None, :] - rotated_y[:, None]).ravel()
            inside = (np.abs(offset_x) < search) & (np.abs(offset_y) < search)
            index_x = ((offset_x[inside] + search) / bin_width).astype(np.int64)
            index_y = ((offset_y[inside] + search) / bin_width).astype(np.int64)
            index_x = np.clip(index_x, 0, bin_count - 1)
            index_y = np.clip(index_y, 0, bin_count - 1)
            histogram = np.bincount(index_x * bin_count + index_y, minlength=bin_count * bin_count)
            peak = int(np.argmax(histogram))
            votes = int(histogram[peak])
            if votes <= best_votes:
                continue
            peak_x, peak_y = divmod(peak, bin_count)
            in_peak = (index_x == peak_x) & (index_y == peak_y)
            shift_x = float(np.median(offset_x[inside][in_peak]))
            shift_y = float(np.median(offset_y[inside][in_peak]))
            best_votes = votes
            best_transform = np.array([
                [cosine, -sine, shift_x - (cosine * center_x - sine * center_y)],
                [sine, cosine, shift_y - (sine * center_x + cosine * center_y)],
            ])
    return best_transform


def _apply(transform: np.ndarray, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Apply a 2 by 3 affine map to points.

    Parameters
    ----------
    transform : `numpy.ndarray`
        The 2 by 3 affine map.
    x, y : `numpy.ndarray`
        Point coordinates in pixels.

    Returns
    -------
    mapped_x, mapped_y : `numpy.ndarray`
        The mapped coordinates.
    """
    return (
        transform[0, 0] * x + transform[0, 1] * y + transform[0, 2],
        transform[1, 0] * x + transform[1, 1] * y + transform[1, 2],
    )


def _fit_affine(
    frame_x: np.ndarray, frame_y: np.ndarray, stack_x: np.ndarray, stack_y: np.ndarray
) -> np.ndarray:
    """Fit an affine map by least squares.

    Parameters
    ----------
    frame_x, frame_y : `numpy.ndarray`
        Paired frame positions.
    stack_x, stack_y : `numpy.ndarray`
        The matching stack positions.

    Returns
    -------
    transform : `numpy.ndarray`
        A 2 by 3 affine map from frame to stack pixels.
    """
    design = np.column_stack([frame_x, frame_y, np.ones_like(frame_x)])
    row_x, *_ = np.linalg.lstsq(design, stack_x, rcond=None)
    row_y, *_ = np.linalg.lstsq(design, stack_y, rcond=None)
    return np.vstack([row_x, row_y])


def _geometry_problem(transform: np.ndarray) -> str | None:
    """Check that a fitted map keeps the scale and the right angles.

    Parameters
    ----------
    transform : `numpy.ndarray`
        The fitted 2 by 3 affine map.

    Returns
    -------
    reason : `str` or `None`
        Why the map is not a plain shift and rotation, or `None` if it is.
    """
    linear = transform[:, :2]
    if np.linalg.det(linear) <= 0.0:
        return "the fitted map mirrors the frame"
    x_scale = float(np.hypot(linear[0, 0], linear[1, 0]))
    y_scale = float(np.hypot(linear[0, 1], linear[1, 1]))
    limit = float(resolve(MAXIMUM_SCALE_ERROR).value)
    if abs(x_scale - 1.0) > limit or abs(y_scale - 1.0) > limit:
        return f"the fitted scale is {x_scale:.5f} by {y_scale:.5f}, not 1"
    shear = float(np.dot(linear[:, 0], linear[:, 1]) / (x_scale * y_scale))
    if abs(shear) > float(resolve(MAXIMUM_SHEAR).value):
        return f"the fitted axes are sheared ({shear:.5f})"
    return None


def fit_frame_to_stack(
    frame_x: np.ndarray,
    frame_y: np.ndarray,
    stack_x: np.ndarray,
    stack_y: np.ndarray,
    frame_width: int,
    frame_height: int,
) -> FrameStarMatch:
    """Fit an affine map from a frame's pixels to the stack's pixels.

    Parameters
    ----------
    frame_x, frame_y : `numpy.ndarray`
        Positions of the stars detected in the frame, 0-based pixels,
        brightest first.
    stack_x, stack_y : `numpy.ndarray`
        Positions of the stack's identified stars in the stack's pixel grid
        (the stack's sky map applied to each star's coordinates), 0-based
        pixels, brightest first.
    frame_width, frame_height : `int`
        The frame's size in pixels.

    Returns
    -------
    result : `FrameStarMatch`
        The map with its pair count and RMS, or no map and the reason the
        fit was refused.
    """
    frame_x = np.asarray(frame_x, dtype=np.float64)
    frame_y = np.asarray(frame_y, dtype=np.float64)
    stack_x = np.asarray(stack_x, dtype=np.float64)
    stack_y = np.asarray(stack_y, dtype=np.float64)
    minimum_matches = int(resolve(MINIMUM_MATCHED_STARS).value)
    if frame_x.size < minimum_matches or stack_x.size < minimum_matches:
        return _refused(
            f"too few stars to match ({frame_x.size} in the frame, {stack_x.size} in the stack; "
            f"need {minimum_matches})"
        )

    start = _vote_for_start_transform(frame_x, frame_y, stack_x, stack_y, frame_width, frame_height)
    tree = cKDTree(np.column_stack([stack_x, stack_y]))
    start_x, start_y = _apply(start, frame_x, frame_y)
    distance, nearest = tree.query(
        np.column_stack([start_x, start_y]),
        distance_upper_bound=float(resolve(CANDIDATE_PAIRING_RADIUS_PX).value),
    )
    paired = np.isfinite(distance)
    if int(paired.sum()) < 3:
        return _refused("no stack stars near the frame's stars", int(paired.sum()))
    model, _ = ransac(
        (
            np.column_stack([frame_x[paired], frame_y[paired]]),
            np.column_stack([stack_x[nearest[paired]], stack_y[nearest[paired]]]),
        ),
        AffineTransform,
        min_samples=3,
        residual_threshold=float(resolve(RANSAC_RESIDUAL_THRESHOLD_PX).value),
        max_trials=int(resolve(RANSAC_MAXIMUM_TRIALS).value),
        rng=0,
    )
    if model is None:
        return _refused("no consistent set of star pairs", int(paired.sum()))

    transform = np.asarray(model.params[:2], dtype=np.float64)
    mapped_x, mapped_y = _apply(transform, frame_x, frame_y)
    distance, nearest = tree.query(
        np.column_stack([mapped_x, mapped_y]),
        distance_upper_bound=float(resolve(FINAL_PAIRING_RADIUS_PX).value),
    )
    final = np.isfinite(distance)
    matched_count = int(final.sum())
    if matched_count < minimum_matches:
        return _refused(f"only {matched_count} stars match the stack (need {minimum_matches})", matched_count)
    transform = _fit_affine(frame_x[final], frame_y[final], stack_x[nearest[final]], stack_y[nearest[final]])
    fitted_x, fitted_y = _apply(transform, frame_x[final], frame_y[final])
    rms = float(
        np.sqrt(
            np.mean((fitted_x - stack_x[nearest[final]]) ** 2 + (fitted_y - stack_y[nearest[final]]) ** 2)
        )
    )
    if rms > float(resolve(MAXIMUM_FIT_RMS_PX).value):
        return _refused(f"the fit RMS is {rms:.2f} px", matched_count, rms)

    problem = _geometry_problem(transform)
    if problem is not None:
        return _refused(problem, matched_count, rms)

    right = frame_x[final] > (frame_width - 1) / 2.0
    upper = frame_y[final] > (frame_height - 1) / 2.0
    quadrant_counts = np.bincount(right.astype(int) * 2 + upper.astype(int), minlength=_QUADRANT_COUNT)
    covered = int(np.sum(quadrant_counts >= int(resolve(MINIMUM_MATCHES_PER_QUADRANT).value)))
    needed = int(resolve(MINIMUM_COVERED_QUADRANTS).value)
    if covered < needed:
        return _refused(f"matched stars cover {covered} frame quadrants (need {needed})", matched_count, rms)
    return FrameStarMatch(transform, None, matched_count, rms)
