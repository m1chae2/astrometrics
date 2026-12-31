"""Checks frames for clouds and for alignment on the target.

This is a cloud and target alignment check. The cloud check looks for dimmed
starlight, few stars, an uneven sky with dimmer stars, and stars smeared into
streaks. The target alignment check looks for a pointing off the session's
field or at another field. Siril's stack filters have no uneven-sky or
off-field check, give no reason for each frame and do not move frames where the
user can see and restore them, so the project keeps this step.

A frame shot through cloud gives less light from the same stars (see
`star_light`), a frame shot while the mount drifted has stars smeared into
streaks, a frame with stars far wider than the target's other frames (out of
focus, or poor seeing) blurs the stack where it is the only frame at a pixel,
and a frame that points far from the rest of the session forces the stack to
be cut down to the area all frames share. Stacking any of them adds noise or
loses image area, and the stacker's own weighting only reduces the damage. This
step finds those frames before the stack runs and moves them into a folder
named `_excluded`, next to where they were. The stack then uses only the
sound frames.

The step is built to be undone:

- It moves frames and never deletes them.
- It writes `excluded_frames.json` in the `_excluded` folder, listing where
  each frame came from and why it was moved (the rule, the frame's value and
  the limit, in plain words).
- `restore_set_aside_frames` moves the frames back.
- A frame a person put back (``FrameRecord._kept_by_hand``) is judged like the
  others, but it is never moved again.
- `processing.stacking.check_frames` shows which frames the step would
  move, without moving any.
- It judges each frame against the other frames of its own session, camera,
  filter and exposure, so a poor night is not mistaken for a few bad frames.
  The one exception is star width: it is judged against all the target's
  frames of the same camera, optic and filter, so a blurry night is found
  when other nights are sharp (`WIDTH_OUTLIER_RATIO`).
- It sets aside every frame that fails a check, however many that is. When
  more than a quarter of a batch is set aside, it still moves them and adds a
  warning (for example "35 of 123 frames set aside: 4 trailed, 12 off field,
  19 uneven sky") to the job's gate record, the log and each frame's entry in
  `excluded_frames.json`, so a limit that does not suit the equipment is
  easy to see.

The star count, sky level, sky grid and star positions and fluxes come from
`raw_frame_check`, the same code that checks frames during an observing
session. Trailing is judged on the frame's stored star elongation
(`frame.star_elongation`) and width on its stored star width
(`frame.star_width_moffat_px`), which the frame measurement makes with Siril.
Only values of the present definition are used. A frame that has none, or has
one that was measured another way, is measured again before any frame is
judged, so all the frames of a stack are compared on one scale.
"""

import contextvars
import json
import logging
import math
import os
import sqlite3
import statistics
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, frame_uses_color_filter_array
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_abandonment import (
    RunAbandonedError,
    completed_unless_abandoned,
    raise_if_abandoned,
    stopping_on_abandonment,
)
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.unsaved_run import in_unsaved_run
from astrometricslib.models.quality.excluded_frames import SetAsideFrame
from astrometricslib.models.quality.gate_result import GateResult, failed_gate, passed_gate, unchecked_gate
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.target import STAR_WIDTH_METHOD
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.frame_grouping import is_put_back
from astrometricslib.pipelines.shared.quality import raw_frame_check
from astrometricslib.pipelines.shared.quality.kept_frame_checks import kept_raw_frame_measurement
from astrometricslib.pipelines.shared.quality.metrics import (
    FRAME_STAR_ELONGATION,
    FRAME_STAR_WIDTH_MOFFAT_PX,
    definition_version_of,
)
from astrometricslib.pipelines.shared.quality.star_shapes import StarShapes, measure_star_shapes
from astrometricslib.pipelines.shared.set_aside_path import SET_ASIDE_FOLDER_NAME
from astrometricslib.pipelines.stacking.pre_processing import star_light
from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import (
    SET_ASIDE_EXCLUSION_REASON_PREFIX,
)
from astrometricslib.pipelines.stacking.stage_progress import LoopProgress
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.frame_identity import frame_subject_id
from astrometricslib.utilities.iso_text import canonical_iso_text
from astrometricslib.utilities.robust_statistics import median_or_none, robust_sigma

logger = logging.getLogger(__name__)

__all__ = [
    "MANIFEST_FILE_NAME",
    "SetAsideDecision",
    "SetAsideReport",
    "decision_to_set_aside_frame",
    "drop_frames_already_set_aside",
    "find_frames_already_set_aside",
    "find_frames_to_set_aside",
    "find_set_aside_folders",
    "judge_batch",
    "judge_batch_in_full",
    "list_set_aside_frames",
    "read_set_aside_manifest",
    "restore_set_aside_frames",
    "set_aside_bad_frames",
    "set_aside_elongation_limit",
    "split_into_batches",
]

MANIFEST_FILE_NAME = "excluded_frames.json"

# The name the set-aside step goes by in a stack's gate record.
GATE_NAME = "frame_set_aside"
STRETCHED_STARS_GATE_NAME = "stretched_stars"
"""The record, inside each `_excluded` folder, of the frames moved there."""

MINIMUM_FRAMES_TO_JUDGE = TunedParameter(
    name="stacking.minimum_frames_to_judge",
    default=8,
    unit="frames",
    description="Fewest frames a batch needs before any frame is judged for the set-aside check.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-01",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 52", "M 27", "NGC 7331", "M 106", "NGC 2903", "NGC 2403", "NGC 6888", "M 81"),
)
"""A batch needs at least this many frames before any is judged.

The judgement compares each frame with the batch median. With fewer frames
one bad frame shifts the median enough to hide itself or to blame its
neighbours. In the clean frames of the 56-frame target of 2026-10-02, the
median star count of any eight consecutive frames stayed within 3.9% of the
median of all of them. In four older sessions of M 27 (18 to 60 frames) it
stayed within 5.8% to 18.3%. The star limit below (half the median) leaves
room for that spread.
"""

WARN_SET_ASIDE_FRACTION = 0.25
"""The share of a batch above which setting frames aside draws a warning.

This is a documented constant, not a tuned parameter, and it blocks nothing:
every frame that fails a check is moved. Run on the real library without
moving anything, the step picked 4 of 56 frames (7%) of the 2026-10-02
target, 4 of 30 (13%) and 5 of 40 (12%) of two M 27 sessions, and none in the
other six batches. A quarter is about twice the largest of those, so a larger
share is unusual. It may mean a poor night, or a limit that does not suit the
equipment, and the person reading the warning should look at it.
"""

CLOUD_STAR_FRACTION = resolve(raw_frame_check.LOW_STAR_FRACTION).value
"""A frame with fewer stars than this share of its batch median is moved.

Reuses the raw-frame check's limit (0.5). On the 2026-10-02 target the
median was 3,348 detected stars and the clean frames held 3,076 to 3,651.
The two frames shot as cloud thickened held 1,245 (0.37 of the median) and
203 (0.06). The mildest cloud frame held 2,966 (0.89) with the sky 1.17
times normal. It stays in the stack, where the stacker's weighting lowers
its influence.
"""

CLOUD_SKY_MULTIPLE = TunedParameter(
    name="stacking.cloud_sky_multiple",
    default=1.15,
    unit="× median sky",
    description="Sky level, as a multiple of the batch median, above which a low-star frame is called cloud.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-01",
)
"""A low-star frame with sky this much above the batch median is called cloud.

Only the wording of the reason depends on it. Clean frames of the
2026-10-02 target stayed within 1.09 times the median sky level while the
moon rose. The two clouded frames reached 2.25 and 3.52 times.
"""

TRAILED_ELONGATION_LIMIT = TunedParameter(
    name="stacking.trailed_elongation_limit",
    default=1.40,
    unit="ratio",
    description="Star elongation above which a frame may have trailed stars.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="STK-01",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("3,124 library frames, 519 of them measured with Siril",),
    allowed_range=(1.1, 2.0),
    # A sample is one session (target, night, capture setting).
    minimum_sample=5,
)
"""A frame whose star elongation is above this may have trailed stars.

Elongation is the long width of a star divided by its short width, 1.0 for
a circle. It is the stored `frame.star_elongation` of the frame: the middle of
the 400 brightest unsaturated stars of Siril's list, without the ones that
Siril calls exactly round, so a trail at any angle counts.

The value was set on 2026-12-22, when Siril took over from the library's own
fits (which used 1.32). Siril reads stretched stars as more stretched. Of 3,124
library frames, 1.40 with the two rises below changes the answer of the
fewest. It is the floor under the session-relative limit below, so a very
round session is not cut at a tiny rise.

A satellite or aircraft trail does not raise the median elongation, and the
stacker's pixel rejection removes it, so such a frame stays.
"""

ELONGATION_RISE_ABOVE_MEDIAN = TunedParameter(
    name="stacking.elongation_rise_above_median",
    default=0.22,
    unit="ratio",
    description="How far above the batch's median elongation a frame must be to count as trailed.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="STK-01",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("715 library frames of the ZWO ASI 533MM Pro",),
    allowed_range=(0.05, 0.6),
    # A sample is one session (target, night, capture setting).
    minimum_sample=5,
)
"""A frame must also be this far above the batch's median elongation.

Some sessions are mildly elongated throughout: the M 27 session of 2026-09-24
had many frames just above any fixed limit. The rise lets such a session keep
its ordinary frames.

It was 0.12 on the library's own star fits. On Siril's scale, 0.22 with the
fixed limit of 1.40 changes the answer of 4 of 715 frames, all of them kept
now and set aside before (2026-12-22).
"""

COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN = TunedParameter(
    name="stacking.colour_camera_elongation_rise_above_median",
    default=0.40,
    unit="ratio",
    description="Elongation rise above the median that counts as trailed for a colour camera.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-02",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("2,409 library frames of the Nikon D5300",),
    allowed_range=(0.05, 0.8),
    # A sample is one session (target, night, capture setting).
    minimum_sample=5,
)
"""The rise above the median for a colour (Bayer) camera.

A colour sensor puts one red, green or blue filter over each pixel. At
405 mm the Nikon D5300 sees stars only 2 to 2.5 pixels wide, so each star
is sampled coarsely and its measured shape scatters more, even when the star
is round.

It was 0.22 on the library's own star fits. On Siril's scale 0.40 changes the
answer of the fewest of 2,409 Nikon frames: 22 are no longer called trailed and
17 newly are (2026-12-22).
"""

WIDTH_OUTLIER_RATIO = TunedParameter(
    name="stacking.star_width_outlier_ratio",
    default=1.6,
    unit="× typical width",
    description="How many times the typical star width of the target's frames a frame's star width may be.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-65",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("3,124 library frames, 519 of them measured with Siril",),
)
"""A frame with stars this many times wider than typical is set aside.

The star width is the stored `frame.star_width_moffat_px` (the middle star of
Siril's list). The typical width is the median over
the measured frames of the target that share the frame's camera, optic and
filter, across all sessions and exposures (`width_comparison_key`), so a
night with soft stars is found when the target's other nights are sharp. On
its own, a night is compared with itself, and a uniformly soft target loses
no frame.

The factor was checked again when Siril took over the measurement (2026-12-22):
1.6 changes the answer of 13 frames of the library, near the least any factor
between 1.3 and 1.8 changes.
"""

STRETCHED_STAR_WARNING_ELONGATION = TunedParameter(
    name="stacking.stretched_star_warning_elongation",
    default=(1.25, 1.33),
    unit="ratio (one-color camera, color camera)",
    description="Star elongation from which a frame's stars count as stretched, a warning only.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D07",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("2,841 library frames in a stack",),
)
"""From this star elongation a frame's stars count as stretched.

It is a warning level and sets nothing aside. The first value is for a camera
that sees one color, the second for a color camera, whose stars read more
stretched. They were set on 2026-12-22 so that Siril's numbers flag about as
many frames as the library's own fits did at 1.2, the point where a star is
plainly oval to the eye (design estimate, WAY-D07). Two
rules read it: the wayfinder's trailed-stars rule, and the frame-status rule
(`frame_status.build_frame_statuses`), which flags a stacked frame whose
stars are at least this stretched. It sits below the set-aside threshold
(`set_aside_elongation_limit`, at least `TRAILED_ELONGATION_LIMIT`), so the
two bound a warning band.
"""

EARLIER_STRETCHED_STAR_WARNING_ELONGATION = 1.2
EARLIER_TRAILED_ELONGATION_LIMIT = 1.32
EARLIER_ELONGATION_RISE_ABOVE_MEDIAN = 0.12
EARLIER_COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN = 0.22
"""The limits that belong to an elongation of definition version 1.

Version 1 came from the library's own star fits. A frame that was never
measured again keeps that value, and it is judged by the limits it was measured
for. No stack is made on such values: stacking measures every frame anew.
"""


def stretched_star_warning(colour_camera: bool, *, earlier: bool = False) -> float:
    """Give the elongation from which a frame's stars count as stretched.

    Parameters
    ----------
    colour_camera : `bool`
        Whether a color camera took the frame.
    earlier : `bool`, optional
        Whether the frame's elongation is of definition version 1.

    Returns
    -------
    warning : `float`
        The warning level.
    """
    if earlier:
        return EARLIER_STRETCHED_STAR_WARNING_ELONGATION
    one_color, color = resolve(STRETCHED_STAR_WARNING_ELONGATION).value
    return float(color if colour_camera else one_color)


def stretched_stars_gate(
    frames: Sequence[Any],
    *,
    is_spectral: bool,
    colour_camera: Callable[[str], bool | None] = frame_uses_color_filter_array,
) -> GateResult:
    """Judge whether the stars of the stacked frames are stretched.

    The set-aside check moves a trailed frame out of the stack. This check
    looks at the frames that stayed: their stars can be stretched a little
    in every frame, which that check does not see. Each exposure length is
    judged by the median elongation of its frames.

    Parameters
    ----------
    frames : `Sequence` [`FrameRecord`]
        The frames that went into the stack. Only star shapes measured the
        present way are used (`STAR_WIDTH_METHOD`).
    is_spectral : `bool`
        Whether the stack is spectral. Its streaks are no stretched stars.
    colour_camera : `Callable`, optional
        Tells from a frame's file whether a color camera took it. The first
        frame is asked.

    Returns
    -------
    result : `GateResult`
        Failed when the stars of an exposure length are stretched more than
        the warning level (`stretched_star_warning`). The measured value is
        the largest median: how many times longer than wide the stars are.
        Not checked for a spectral stack, and when no frame has a star shape.
    """
    limit_source = "the elongation at which a star is plainly oval to the eye (design estimate)"
    if is_spectral:
        return unchecked_gate(
            STRETCHED_STARS_GATE_NAME, "the star shape does not apply to a spectral stack", limit_source
        )
    by_exposure: dict[float | None, list[float]] = defaultdict(list)
    for frame in frames:
        if frame.quality.star_roundness and frame.quality._star_width_method == STAR_WIDTH_METHOD:
            by_exposure[frame.capture.exposure_s].append(1.0 / frame.quality.star_roundness)
    if not by_exposure:
        return unchecked_gate(
            STRETCHED_STARS_GATE_NAME, "the stars of the frames were not measured", limit_source
        )
    limit = stretched_star_warning(bool(colour_camera(frames[0].path)))
    medians = {exposure_s: statistics.median(values) for exposure_s, values in by_exposure.items()}
    worst = max(medians.values())
    if worst <= limit:
        return passed_gate(STRETCHED_STARS_GATE_NAME, worst, limit, limit_source)
    found = "; ".join(
        f"{median:.2f} times longer than wide in "
        + ("these frames" if exposure_s is None else f"the {exposure_s:g} s frames")
        for exposure_s, median in medians.items()
        if median > limit
    )
    return failed_gate(
        STRETCHED_STARS_GATE_NAME,
        f"The stars look stretched: {found}. Check the guiding and tracking.",
        measured_value=worst,
        limit=limit,
        limit_source=limit_source,
    )


UNEVEN_SKY_SIGMAS = TunedParameter(
    name="stacking.uneven_sky_sigmas",
    default=5.0,
    unit="× robust standard deviation",
    description="How many robust standard deviations above a session's usual unevenness is cloud.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D72",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "NGC 6888", "M 81", "37 targets, 102 sessions"),
)
"""A frame is uneven when it lies this many robust spreads above the session.

Five is the repository's usual cut for an outlier against the spread of its
own run (see `stacking.step_jump_sigmas`). The unevenness of the 95 clear
frames of NGC 7331 (before the sky began to change at frame 99) has a
median of 0.0023 and a robust spread of 0.0009, so the cut falls at 0.0068
before the floor below applies.
"""

UNEVEN_SKY_MINIMUM = TunedParameter(
    name="stacking.uneven_sky_minimum",
    default=0.01,
    unit="fraction of the sky level",
    description="Least sky unevenness that can set a frame aside, whatever the session's spread.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D72",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "NGC 6888", "M 81", "37 targets, 102 sessions"),
)
"""The sky must differ from the session pattern by 1% to count as uneven.

Unevenness is the root-mean-square difference, over a 4 x 4 grid of boxes,
between the frame's sky pattern and the session's median pattern, as a
fraction of the frame's own sky level (bias included, so a sky-only fraction
is about twice as large). On the clear frames of NGC 7331 it is 0.0005 to
0.0027, almost all of it the noise of the box medians. A session with an
unusually steady sky would give a tiny spread and a cut inside that noise,
so the cut never goes below four times the clear frames' largest value,
rounded to 0.01.
"""

OFF_FIELD_POINTING_FRACTION = TunedParameter(
    name="stacking.off_field_pointing_fraction",
    default=0.10,
    unit="× frame width",
    description="How far from the main field a frame's centre may lie, as a share of frame width.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D73",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "M 52", "M 31", "M 45"),
)
"""A frame centred farther than this from the main field is set aside.

The offset is found by matching the brightest stars of each frame with those
of one reference frame of the session, trying the frame as it is and turned
half a revolution (a meridian flip turns the camera, and a flipped frame of
the same field is not offset). The main field is the median centre
of the matched frames.
On NGC 7331 the frames of the same field sit within 0.020 of the width (a
slow drift of up to 75 pixels), the 12 frames after the flip that missed
the field sit at 0.243, and the 0.10 limit lies between them. A frame this
far off cuts the stack's overlap, so the stack is trimmed to its common area
(a 42% crop on NGC 7331). The M 31 session (shifts of 25 pixels or less)
sets nothing aside.
"""

UNEVEN_SKY_TRANSPARENCY_FRACTION = TunedParameter(
    name="stacking.uneven_sky_transparency_fraction",
    default=0.83,
    unit="× typical",
    description="Star transparency, as a share of the typical, below which an uneven frame is called cloud.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D72",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "NGC 6888", "M 81", "37 targets, 102 sessions"),
)
"""An uneven frame is set aside as cloud only when its stars suffer too.

Cloud hides faint stars and dims bright ones; a steady gradient, a glow at
the edge or a tree in a corner does neither much. The frame's star
transparency is the geometric mean of its star count and its bright-star
flux (``bright_star_flux_adu`` of `raw_frame_check.measure_raw_frame`), each
as a share of the session median. An uneven frame below this share is set
aside as cloud; above it, the frame is kept and flagged "uneven sky
(gradient or obstruction)".

On the read-only run of 2026-11-20 (37 targets, 102 sessions), the 3,557
frames with an even sky and a normal star count have a median transparency
of 1.001 and a robust spread of 0.035. The value is five spreads below,
0.83, the repository's usual cut for an outlier. Either number
alone does not separate the cases: NGC 6888 frames 068 to 079 (a steady
tilt) have 0.94 to 1.22 of the star count but 0.80 to 1.04 of the flux.
"""

POINTING_FIELD_MINIMUM_FRAMES = TunedParameter(
    name="stacking.pointing_field_minimum_frames",
    default=2,
    unit="frames",
    description="Fewest frames at one pointing for that pointing to count as a field of its own.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D73",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "M 52", "M 31", "M 45"),
)
"""A pointing held for this many frames is a second field, not a stray.

A session may be shot at several pointings on purpose (the M 45 session of
the ASI camera: 12 frames at five pointings). A pointing chosen on purpose
is held for more than one exposure; a single frame away from every other is
a stray (a failed centring or a bump). Both are set aside, but the reason
differs: "Other field" for a second field, "Pointing off the main field" for
a stray. See `POINTING_FIELD_MINIMUM_SHARE` for the second condition.
"""

POINTING_FIELD_MINIMUM_SHARE = TunedParameter(
    name="stacking.pointing_field_minimum_share",
    default=0.15,
    unit="× matched frames",
    description="Least share of a session's matched frames at one pointing for it to count as a field.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D73",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "M 52", "M 31", "M 45"),
)
"""A pointing must also hold this share of the session to be a field.

A run of frames that missed the field is not a field of its own when the
rest of the session points elsewhere: on NGC 7331 the 12 frames after the
flip that missed the field are 0.098 of the 123, and they cost the stack 42%
of its area. The smallest pointing of the M 45 session holds 2 of 12 frames
(0.17). The value lies between them.
"""

SESSION_GAP_SECONDS = TunedParameter(
    name="stacking.session_gap_seconds",
    default=4 * 3600,
    unit="s",
    description="Gap between frames that starts a new session.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D13",
)
"""A gap this long between frames starts a new session.

Frames of one night are minutes apart; a night's exposures last seconds to
a few minutes each. Gaps between nights are many hours.
"""

MEASUREMENT_THREADS = 4
"""Frames measured at once. A frame takes about a second to measure."""


PUT_BACK_REASON_PREFIX = "Put back by hand, so it stays: "
"""Start of the reason of a frame that fails the check but is kept."""

SET_ASIDE_ACTION_PREFIX = "frame moved to _excluded/"
"""Start of the ``action_taken`` text of a set-aside frame's rows.

The folder name is `SET_ASIDE_FOLDER_NAME`. A reader finds the rows of
set-aside frames by this prefix (see `parse_set_aside_action`).
"""


def set_aside_action_text(kind: str, reason: str) -> str:
    """Write the ``action_taken`` sentence for a frame that was set aside.

    Parameters
    ----------
    kind : `str`
        ``"clouded"``, ``"trailed"``, ``"out_of_focus"`` or ``"off_field"``.
    reason : `str`
        The one sentence saying what was measured.

    Returns
    -------
    text : `str`
        ``"frame moved to _excluded/: <kind> (<reason>)"``.
    """
    return f"{SET_ASIDE_ACTION_PREFIX}: {kind} ({reason})"


def parse_set_aside_action(action_taken: str | None) -> tuple[str, str] | None:
    """Read the kind and reason back out of a stored ``action_taken`` text.

    Parameters
    ----------
    action_taken : `str` or `None`
        The stored text of a measurement row.

    Returns
    -------
    parsed : `tuple` [`str`, `str`] or `None`
        The kind and the reason, or `None` when the text is not a set-aside
        action.
    """
    if not action_taken or not action_taken.startswith(f"{SET_ASIDE_ACTION_PREFIX}: "):
        return None
    remainder = action_taken[len(SET_ASIDE_ACTION_PREFIX) + 2 :]
    kind, separator, reason_part = remainder.partition(" (")
    if not separator:
        return remainder, ""
    return kind, reason_part[:-1] if reason_part.endswith(")") else reason_part


VERDICT_WORDS = {
    "dim_stars": "clouded",
    "few_stars": "clouded",
    "uneven_sky": "clouded",
    "trailed": "trailed",
    "smeared_stars": "trailed",
    "wide_stars": "out_of_focus",
}
"""The word a frame's ``quality.verdict`` gets for each rule, worst first.
Few stars under a normal sky, with no measure of the starlight, is "clouded"
here, though the record of the move files it under "trailed". Pointing at
another field has no word."""


@dataclass(frozen=True)
class RuleFinding:
    """One rule a frame broke, and the plain words that say so.

    Attributes
    ----------
    rule : `str`
        ``"trailed"``, ``"wide_stars"``, ``"dim_stars"``, ``"few_stars"``,
        ``"smeared_stars"``, ``"uneven_sky"``, ``"off_field"``, or
        ``"uneven_sky_kept"`` for a frame kept with a warning.
    kind : `str`
        The stored kind: ``"clouded"``, ``"trailed"``, ``"out_of_focus"`` or
        ``"off_field"``, or
        ``"kept"`` for a frame kept with a warning.
    reason : `str`
        One sentence with the rule, the frame's value and the limit.
    """

    rule: str
    kind: str
    reason: str


@dataclass(frozen=True)
class SetAsideDecision:
    """One frame this step judged unfit to stack.

    Attributes
    ----------
    path : `str`
        Where the frame was before it was moved.
    kind : `str`
        ``"clouded"``, ``"trailed"``, ``"out_of_focus"`` or ``"off_field"``,
        from the first rule
        the frame broke.
    reason : `str`
        What was measured, in plain words: each rule the frame broke, its
        value and its limit, joined by semicolons.
    star_count : `int`
        Bright regions found in this frame.
    typical_star_count : `float`
        Median of the batch.
    star_elongation : `float` or `None`
        The frame's stored star elongation (long width over short width), or
        `None` when it has none.
    sky_median_adu : `float`
        Median pixel value of this frame.
    sky_unevenness : `float` or `None`
        How much the sky pattern of this frame differs from the session's.
    pointing_offset_fraction : `float` or `None`
        How far the frame's centre lies from the session's main field, as a
        share of the frame width.
    findings : `tuple` [`RuleFinding`, ...]
        Every rule the frame broke, in the order they are tried.
    """

    path: str
    kind: str
    reason: str
    star_count: int
    typical_star_count: float
    star_elongation: float | None
    sky_median_adu: float
    sky_unevenness: float | None = None
    pointing_offset_fraction: float | None = None
    findings: tuple[RuleFinding, ...] = ()


@dataclass
class SetAsideReport:
    """What the set-aside step did.

    Attributes
    ----------
    moved : `list` [`SetAsideDecision`]
        The frames moved into `_excluded`.
    notes : `list` [`str`]
        One sentence for each batch the step left alone, with the reason.
    unreadable : `list` [`str`]
        Frames that could not be measured. They stay where they are.
    batches_judged : `int`
        Batches with enough readable frames to be judged and acted on.
    batches_too_small : `int`
        Batches with too few frames, or too few readable ones, to judge.
    batches_with_many_set_aside : `int`
        Batches judged in which more than `WARN_SET_ASIDE_FRACTION` of the
        frames were set aside. The frames are moved all the same.
    warnings : `list` [`str`]
        One sentence for each such batch, for example "35 of 123 frames set
        aside: 4 trailed, 12 off field, 19 uneven sky".
    warning_by_path : `dict` [`str`, `str`]
        The sentence of a batch, for each frame set aside in that batch.
        The frame's `excluded_frames.json` entry carries it.
    measurements : `list` [`dict`]
        What `raw_frame_check.measure_raw_frame` measured for every frame
        the step could read, whether the frame was moved or kept. A batch
        too small to judge is not measured, so it adds none. The stacking
        stage stores these as quality measurements.
    flagged : `list` [`SetAsideDecision`]
        Frames kept with a warning: an uneven sky with normal stars (a
        gradient or an obstruction such as a tree), not cloud, and frames
        that fail a check but were put back by hand.
    put_back_paths : `set` [`str`]
        Which of `flagged` were put back by hand.
    """

    moved: list[SetAsideDecision] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    # How each session (batch) of frames ended up. A batch is judged only if
    # it has enough readable frames; otherwise it is not checked at all, which
    # is different from being checked and found clean.
    batches_judged: int = 0
    batches_too_small: int = 0
    batches_with_many_set_aside: int = 0
    warnings: list[str] = field(default_factory=list)
    warning_by_path: dict[str, str] = field(default_factory=dict)
    measurements: list[dict[str, Any]] = field(default_factory=list)
    flagged: list[SetAsideDecision] = field(default_factory=list)
    put_back_paths: set[str] = field(default_factory=set)
    # By path, the one word of each frame that was judged.
    verdicts: dict[str, str] = field(default_factory=dict)

    def actions_by_path(self) -> dict[str, str]:
        """Return the action text of each moved frame, for its stored rows.

        Returns
        -------
        actions : `dict` [`str`, `str`]
            Original frame path mapped to the sentence stored as the
            ``action_taken`` of the frame's set-aside check measurements. See
            `set_aside_action_text`. A flagged frame, kept with a warning,
            gets "frame kept, flagged: " and its reason.
        """
        actions = {decision.path: f"frame kept, flagged: {decision.reason}" for decision in self.flagged}
        actions.update({
            decision.path: set_aside_action_text(decision.kind, decision.reason) for decision in self.moved
        })
        return actions

    def reasons_by_path(self) -> dict[str, str]:
        """Return the recorded reason for each moved frame.

        Returns
        -------
        reasons : `dict` [`str`, `str`]
            Original frame path mapped to the reason, starting with
            `SET_ASIDE_EXCLUSION_REASON_PREFIX`.
        """
        return {
            decision.path: f"{SET_ASIDE_EXCLUSION_REASON_PREFIX}: {decision.kind} ({decision.reason})"
            for decision in self.moved
        }


def capture_setting_key(frame: Any) -> tuple[str, ...]:
    """Name the way a frame was taken: camera, optic, filter, exposure, gain.

    Parameters
    ----------
    frame : `Any`
        A frame record.

    Returns
    -------
    key : `tuple` [`str`, ...]
        Equal for two frames taken the same way. Gains are compared as
        numbers, so "800" and "800.0" match.
    """
    focal_length = frame.capture.focal_length_mm
    return (
        str(frame.capture.camera),
        str(round(float(focal_length))) if focal_length else "",
        str(frame.capture.filter.value),
        str(frame.capture.exposure_s),
        canonical_iso_text(frame.capture.gain),
    )


def split_into_batches(frames: Sequence[Any]) -> list[list[Any]]:
    """Group frames into batches that can be judged against each other.

    Frames share a batch when they have the same capture setting (camera,
    optic, filter, exposure and gain) and were taken less than
    `SESSION_GAP_SECONDS` apart. Each gain setting is its own batch, because
    a frame's star count and sky level depend on the gain, so a frame is
    judged only against frames taken the same way.

    Parameters
    ----------
    frames : `Sequence`
        Frame records. A frame with no start time is placed by file name.

    Returns
    -------
    batches : `list` [`list`]
        The batches, each in time order.
    """
    session_gap_seconds = resolve(SESSION_GAP_SECONDS).value
    by_setup: dict[tuple[str, ...], list[Any]] = defaultdict(list)
    for frame in frames:
        by_setup[capture_setting_key(frame)].append(frame)

    batches: list[list[Any]] = []
    for setup_frames in by_setup.values():
        ordered = sorted(setup_frames, key=lambda frame: (frame.capture._started_unix or 0.0, frame.path))
        current = [ordered[0]]
        for frame in ordered[1:]:
            previous_time = current[-1].capture._started_unix
            if (
                frame.capture._started_unix is not None
                and previous_time is not None
                and frame.capture._started_unix - previous_time > session_gap_seconds
            ):
                batches.append(current)
                current = []
            current.append(frame)
        batches.append(current)
    return batches


def measure_sky_unevenness(measurements: Sequence[dict[str, Any]]) -> list[float | None]:
    """Measure how much each frame's sky pattern differs from the session's.

    Each frame carries the sky level in a grid of boxes (``sky_grid_adu``).
    The boxes are divided by the frame's own sky level (the median of its
    boxes), which removes the overall brightness. The session's typical
    pattern is the median of those fractions box by box. It holds what every
    frame shares: vignetting, the dust the flat does not remove and the
    steady gradient of the sky glow, which is the plane that best fits the
    pattern. A frame's unevenness is the root-mean-square difference between
    its fractions and that pattern. Thin cloud lights part of the frame, so
    it raises the number.

    Parameters
    ----------
    measurements : `Sequence` [`dict`]
        Frame measurements of one batch.

    Returns
    -------
    unevenness : `list` [`float` or `None`]
        One value per frame, `None` for a frame with no grid.
    """
    patterns: list[np.ndarray | None] = []
    for measurement in measurements:
        grid = measurement.get("sky_grid_adu")
        if grid is None:
            patterns.append(None)
            continue
        boxes = np.asarray(grid, dtype=float).ravel()
        level = float(np.median(boxes))
        patterns.append(boxes / level - 1.0 if level > 0 else None)
    usable = [pattern for pattern in patterns if pattern is not None]
    if not usable:
        return [None] * len(measurements)
    typical_pattern = np.median(np.array(usable), axis=0)
    return [
        None if pattern is None else float(np.sqrt(np.mean((pattern - typical_pattern) ** 2)))
        for pattern in patterns
    ]


def find_other_field_sizes(
    centres: Sequence[tuple[float, float] | None], offsets: Sequence[float | None], link_distance: float
) -> list[int]:
    """Find the frames that sit on a deliberate second field.

    The frames off the main pointing (offset above the limit) are grouped:
    two centres closer than ``link_distance`` belong to one group, and so
    does a chain of them. A group is a second field when it holds at least
    `POINTING_FIELD_MINIMUM_FRAMES` frames and `POINTING_FIELD_MINIMUM_SHARE`
    of the matched frames. Smaller groups are strays.

    Parameters
    ----------
    centres : `Sequence` [`tuple` [`float`, `float`] or `None`]
        Each frame's matched centre in pixels, `None` when not matched.
    offsets : `Sequence` [`float` or `None`]
        Each frame's distance from the main pointing, as a share of the
        frame width, or `None`.
    link_distance : `float`
        The largest step, in pixels, between two centres of one group.

    Returns
    -------
    sizes : `list` [`int`]
        For each frame, the size of the second field it belongs to, or 0
        when it is on the main field or is a stray.
    """
    limit = resolve(OFF_FIELD_POINTING_FRACTION).value
    away = [
        index
        for index, (centre, offset) in enumerate(zip(centres, offsets, strict=True))
        if centre is not None and offset is not None and offset > limit
    ]
    group_of = {index: index for index in away}

    def root(index: int) -> int:
        """Find the group a frame belongs to.

        Returns
        -------
        group : `int`
            The index that names the group.
        """
        while group_of[index] != index:
            group_of[index] = group_of[group_of[index]]
            index = group_of[index]
        return index

    for position, first in enumerate(away):
        for second in away[position + 1 :]:
            if math.dist(centres[first], centres[second]) < link_distance:  # type: ignore[arg-type]
                group_of[root(first)] = root(second)
    members: dict[int, list[int]] = defaultdict(list)
    for index in away:
        members[root(index)].append(index)
    matched = sum(1 for centre in centres if centre is not None)
    minimum_frames = resolve(POINTING_FIELD_MINIMUM_FRAMES).value
    minimum_share = resolve(POINTING_FIELD_MINIMUM_SHARE).value
    sizes = [0] * len(centres)
    for group in members.values():
        if len(group) >= minimum_frames and len(group) >= minimum_share * matched:
            for index in group:
                sizes[index] = len(group)
    return sizes


def measure_pointing_offsets(
    measurements: Sequence[dict[str, Any]],
) -> tuple[list[float | None], list[int], str]:
    """Measure how far each frame's centre lies from the session's main field.

    The brightest stars of the frame in the middle of the batch are the
    reference. Every frame is matched to it
    (`raw_frame_check.measure_field_offset`), which tries the frame as it
    is and turned half a revolution, so a meridian flip does not count as a
    move. The main pointing is the median centre of all the matched frames,
    and a frame's offset is its distance from it divided by the frame
    width. Frames beyond the limit are grouped
    (`find_other_field_sizes`) to tell a deliberate second field from a
    stray.

    The star positions come from the frames themselves, not from the header
    pointing or from a stored stack's shifts. On NGC 7331 the header
    pointing did not show the 720-pixel miss after the flip, and stored shifts
    do not exist before the first stack.

    Parameters
    ----------
    measurements : `Sequence` [`dict`]
        Frame measurements of one batch, in time order, each with ``_stars``,
        ``width_px`` and ``height_px``.

    Returns
    -------
    offsets : `list` [`float` or `None`]
        One value per frame, `None` for a frame that could not be matched.
    other_field_sizes : `list` [`int`]
        For each frame, the number of frames on the second field it belongs
        to, or 0 (main field or stray).
    note : `str`
        A sentence about frames left unjudged, or an empty string.
    """
    measured = [m for m in measurements if m.get("_stars") is not None and len(m["_stars"])]
    if len(measured) < len(measurements) / 2 or not measured:
        return (
            [None] * len(measurements),
            [0] * len(measurements),
            ("Pointing was not judged: too few frames had stars to match." if measurements else ""),
        )
    reference = measurements[len(measurements) // 2]
    if reference.get("_stars") is None or not len(reference["_stars"]):
        reference = measured[len(measured) // 2]
    centres: list[tuple[float, float] | None] = []
    for measurement in measurements:
        stars = measurement.get("_stars")
        if measurement is reference:
            centres.append((0.0, 0.0))
        elif stars is None or not len(stars):
            centres.append(None)
        else:
            found = raw_frame_check.measure_field_offset(
                reference["_stars"], stars, (measurement["height_px"], measurement["width_px"])
            )
            centres.append(None if found is None else (found[0], found[1]))
    matched = [centre for centre in centres if centre is not None]
    if len(matched) < len(measurements) / 2:
        return (
            [None] * len(measurements),
            [0] * len(measurements),
            (
                f"Pointing was not judged: only {len(matched)} of {len(measurements)} frames could be "
                "matched to the reference frame's stars."
            ),
        )
    main_row = statistics.median(centre[0] for centre in matched)
    main_column = statistics.median(centre[1] for centre in matched)
    offsets = [
        None
        if centre is None
        else math.hypot(centre[0] - main_row, centre[1] - main_column) / measurement["width_px"]
        for centre, measurement in zip(centres, measurements, strict=True)
    ]
    width = statistics.median(m["width_px"] for m in measurements)
    other_field_sizes = find_other_field_sizes(
        centres, offsets, resolve(OFF_FIELD_POINTING_FRACTION).value * width
    )
    unmatched = len(measurements) - len(matched)
    note = (
        f"Pointing could not be matched for {unmatched} of {len(measurements)} frames; "
        "those frames were not judged for it."
        if unmatched
        else ""
    )
    return offsets, other_field_sizes, note


def session_unevenness_limit(unevenness: Sequence[float | None]) -> float | None:
    """Find the sky unevenness above which a frame of a session is uneven.

    Parameters
    ----------
    unevenness : `Sequence` [`float` or `None`]
        Each frame's value from `measure_sky_unevenness`.

    Returns
    -------
    limit : `float` or `None`
        `UNEVEN_SKY_SIGMAS` robust spreads above the median, and at least
        `UNEVEN_SKY_MINIMUM`. `None` when fewer than
        `MINIMUM_FRAMES_TO_JUDGE` frames have a value.
    """
    known = [value for value in unevenness if value is not None]
    if len(known) < resolve(MINIMUM_FRAMES_TO_JUDGE).value:
        return None
    return max(
        resolve(UNEVEN_SKY_MINIMUM).value,
        statistics.median(known) + resolve(UNEVEN_SKY_SIGMAS).value * robust_sigma(known),
    )


def set_aside_elongation_limit(
    elongations: Sequence[float], colour_camera: bool, *, earlier: bool = False
) -> float | None:
    """Find the star elongation above which a frame of a batch is set aside.

    Parameters
    ----------
    elongations : `Sequence` [`float`]
        The known star elongations of the batch's frames.
    colour_camera : `bool`
        Whether the batch was taken with a colour camera, which gets the
        wider `COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN`.
    earlier : `bool`, optional
        Whether the elongations are of definition version 1, which has limits
        of its own.

    Returns
    -------
    limit : `float` or `None`
        The larger of `TRAILED_ELONGATION_LIMIT` and the batch median plus
        the rise (`ELONGATION_RISE_ABOVE_MEDIAN`, or the colour camera's).
        A frame above it is trailed. `None` when no elongation is known.
    """
    if not elongations:
        return None
    if earlier:
        rise = (
            EARLIER_COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN
            if colour_camera
            else EARLIER_ELONGATION_RISE_ABOVE_MEDIAN
        )
        return max(EARLIER_TRAILED_ELONGATION_LIMIT, statistics.median(elongations) + rise)
    rise_parameter = (
        COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN if colour_camera else ELONGATION_RISE_ABOVE_MEDIAN
    )
    return max(
        resolve(TRAILED_ELONGATION_LIMIT).value,
        statistics.median(elongations) + resolve(rise_parameter).value,
    )


def width_comparison_key(frame: Any) -> tuple[str, str, str]:
    """Name the frames whose star widths are compared with each other.

    Star width does not depend on the gain, and a target's sessions differ in
    seeing and focus rather than in exposure, so the comparison set is wider
    than a batch: all frames of one target with the same camera, optic and
    filter, from every session and exposure.

    Parameters
    ----------
    frame : `Any`
        A frame record (see `capture_setting_key`).

    Returns
    -------
    key : `tuple` [`str`, `str`, `str`]
        Camera, focal length in millimeters (rounded, or an empty string) and
        filter. Equal for frames compared with each other.
    """
    focal_length = frame.capture.focal_length_mm
    return (
        str(frame.capture.camera),
        str(round(float(focal_length))) if focal_length else "",
        str(frame.capture.filter.value),
    )


def typical_star_width(widths: Sequence[float | None], minimum_frames: int | None = None) -> float | None:
    """Find the typical star width of a comparison set.

    Parameters
    ----------
    widths : `Sequence` [`float` or `None`]
        The known star widths of the set's frames, in pixels (`None` for a
        frame with none).
    minimum_frames : `int`, optional
        The fewest widths to judge by. `MINIMUM_FRAMES_TO_JUDGE` when left
        out; the live check asks for fewer.

    Returns
    -------
    typical : `float` or `None`
        The median width, or `None` when fewer than `MINIMUM_FRAMES_TO_JUDGE`
        frames have a width.
    """
    known = [value for value in widths if value is not None]
    if len(known) < (minimum_frames or resolve(MINIMUM_FRAMES_TO_JUDGE).value):
        return None
    return statistics.median(known)


def judge_batch_with_notes(
    measurements: Sequence[dict[str, Any]],
) -> tuple[list[SetAsideDecision], list[str]]:
    """Pick the batch frames that fail the cloud and alignment check.

    The check is for clouded frames and for frames not aligned on the target
    (trailed or off the field). See `judge_batch_in_full`; the frames kept
    with a warning are left out.

    Returns
    -------
    decisions : `list` [`SetAsideDecision`]
        The frames to move.
    notes : `list` [`str`]
        One sentence for each check that could not be made on some frames.
    """
    decisions, _, notes = judge_batch_in_full(measurements)
    return decisions, notes


def judge_batch_in_full(
    measurements: Sequence[dict[str, Any]],
    typical_width_px: float | None = None,
    minimum_frames: int | None = None,
    judge_pointing: bool = True,
) -> tuple[list[SetAsideDecision], list[SetAsideDecision], list[str]]:
    """Pick the batch frames that fail the cloud and alignment check.

    The cloud rules are dimmed starlight, few stars, an uneven sky and trailed
    stars. The target alignment rule is a center off the session's field. The
    rules are tried on every frame, and a frame that breaks several is
    reported for each (see `RuleFinding`):

    - Trailed stars: the frame's stored star elongation is above both
      `TRAILED_ELONGATION_LIMIT` and the batch median plus the rise
      (`ELONGATION_RISE_ABOVE_MEDIAN`, or the colour camera's).
    - Wide stars: the frame's star width is above `WIDTH_OUTLIER_RATIO` times
      the typical width. The typical width is the one the caller gives (the
      median of the target's frames of the same camera, optic and filter, see
      `width_comparison_key`), or, when none is given, the batch median.
      It is stored as ``"out_of_focus"``. A frame that is also trailed is
      stored as ``"trailed"``, because the trailed rule is tried first and
      the frame takes the kind of the first rule it broke; both reasons are
      kept in the reason text.
    - Dim stars: the same stars give less than
      `star_light.CLOUD_STAR_LIGHT_FRACTION` of the light they give in the
      clearest frames (see `star_light.measure_star_light`). Not tried on a
      frame that is already trailed or too wide, whose light is spread out.
    - Few stars: fewer than `CLOUD_STAR_FRACTION` of the batch median. A
      frame whose starlight is normal, under a normal sky, is not clouded: it
      is reported as smeared stars.
    - Uneven sky: the sky pattern differs from the session's by more than
      `UNEVEN_SKY_SIGMAS` robust spreads above the typical difference, and
      by at least `UNEVEN_SKY_MINIMUM` (see `measure_sky_unevenness`). It is
      called cloud, and the frame set aside, only when the stars suffer
      too: a star transparency below `UNEVEN_SKY_TRANSPARENCY_FRACTION`.
      Otherwise the frame is kept and flagged "uneven sky (gradient or
      obstruction)".
    - Off the field: the frame's centre is more than
      `OFF_FIELD_POINTING_FRACTION` of the frame width from the session's
      main pointing (see `measure_pointing_offsets`). When a second
      pointing holds at least `POINTING_FIELD_MINIMUM_FRAMES` frames and
      `POINTING_FIELD_MINIMUM_SHARE` of the session, the frame is on a
      deliberate second field. It is set aside too, with the reason "Other
      field (n frames): not in this stack", so the person can put it back.

    The measurements are updated in place with ``sky_unevenness`` and
    ``pointing_offset_fraction``, so the caller can store them for kept
    frames too.

    Parameters
    ----------
    measurements : `Sequence` [`dict`]
        One entry per frame, in time order: ``path``, ``star_count``,
        ``star_elongation`` (or `None`), ``sky_median_adu``, ``sky_grid_adu``,
        ``_stars``, ``width_px``, ``height_px``, and optionally
        ``airmass``, ``offset``, ``binning`` (see `star_light.light_inputs`),
        ``bright_star_flux_adu``, ``star_width_px`` (or `None`) and
        ``colour_camera`` (a colour camera gets the wider
        `COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN`).
    typical_width_px : `float` or `None`, optional
        The typical star width, in pixels, that the width rule compares with.
        `None` uses the median of this batch's widths.
    minimum_frames : `int`, optional
        The fewest frames to judge. `MINIMUM_FRAMES_TO_JUDGE` when left out.
    judge_pointing : `bool`, optional
        `False` leaves the off-field rule out, for a caller that has no use
        for it.

    Returns
    -------
    decisions : `list` [`SetAsideDecision`]
        The frames to move, in the order given. Empty when the batch is
        too small to judge.
    flagged : `list` [`SetAsideDecision`]
        The frames kept with a warning (uneven sky with normal stars).
    notes : `list` [`str`]
        One sentence for each check that could not be made on some frames.
    """
    notes: list[str] = []
    if len(measurements) < (minimum_frames or resolve(MINIMUM_FRAMES_TO_JUDGE).value):
        return [], [], notes
    cloud_sky_multiple = resolve(CLOUD_SKY_MULTIPLE).value
    typical_stars = statistics.median(m["star_count"] for m in measurements)
    median_flux = median_or_none([m.get("bright_star_flux_adu") for m in measurements])
    typical_sky = statistics.median(m["sky_median_adu"] for m in measurements)

    elongations = [m.get("star_elongation") for m in measurements]
    known_elongations = [value for value in elongations if value is not None]
    elongation_limit = set_aside_elongation_limit(
        known_elongations, any(m.get("colour_camera") for m in measurements)
    )
    if len(known_elongations) < len(measurements):
        missing = len(measurements) - len(known_elongations)
        notes.append(
            f"{missing} of {len(measurements)} frames have no star elongation, so trailing was not "
            "judged for them."
        )

    widths = [m.get("star_width_px") for m in measurements]
    known_widths = [value for value in widths if value is not None]
    typical_width = typical_width_px if typical_width_px is not None else typical_star_width(widths)
    width_ratio = resolve(WIDTH_OUTLIER_RATIO).value
    width_limit = None if typical_width is None else width_ratio * typical_width
    # A batch with no width key at all has not been through the measurer.
    if any("star_width_px" in m for m in measurements) and len(known_widths) < len(measurements):
        missing = len(measurements) - len(known_widths)
        notes.append(
            f"{missing} of {len(measurements)} frames have no star width, so wide stars were not judged "
            "for them."
        )

    unevenness = measure_sky_unevenness(measurements)
    unevenness_limit = session_unevenness_limit(unevenness)
    if unevenness_limit is None:
        notes.append("The sky was not checked for unevenness: too few frames had a sky grid.")

    pointing_offsets, other_field_sizes, pointing_note = (
        measure_pointing_offsets(measurements)
        if judge_pointing
        else ([None] * len(measurements), [0] * len(measurements), None)
    )
    if pointing_note:
        notes.append(pointing_note)
    pointing_limit = resolve(OFF_FIELD_POINTING_FRACTION).value
    light_shares = star_light.measure_star_light(
        measurements, minimum_frames or resolve(MINIMUM_FRAMES_TO_JUDGE).value
    )
    light_limit = resolve(star_light.CLOUD_STAR_LIGHT_FRACTION).value

    transparency_limit = resolve(UNEVEN_SKY_TRANSPARENCY_FRACTION).value
    decisions: list[SetAsideDecision] = []
    flagged: list[SetAsideDecision] = []
    for measurement, elongation, width, uneven, offset, other_field_size, light_share in zip(
        measurements,
        elongations,
        widths,
        unevenness,
        pointing_offsets,
        other_field_sizes,
        light_shares,
        strict=True,
    ):
        measurement["sky_unevenness"] = uneven
        measurement["pointing_offset_fraction"] = offset
        star_count = measurement["star_count"]
        flux = measurement.get("bright_star_flux_adu")
        sky = measurement["sky_median_adu"]
        findings: list[RuleFinding] = []
        if elongation is not None and elongation_limit is not None and elongation > elongation_limit:
            findings.append(
                RuleFinding(
                    "trailed",
                    "trailed",
                    f"Stars trailed: elongation {elongation:.2f}, limit {elongation_limit:.2f}",
                )
            )
        if (
            width is not None
            and width_limit is not None
            and typical_width is not None
            and width > width_limit
        ):
            findings.append(
                RuleFinding(
                    "wide_stars",
                    "out_of_focus",
                    f"Stars wide: {width:.2f} px against a typical {typical_width:.2f} px, "
                    f"limit {width_limit:.2f} px",
                )
            )
        cloudy_sky = typical_sky > 0 and sky > cloud_sky_multiple * typical_sky
        # A trailed or blurred star spreads its light past the box it is
        # measured in, so its frame is not judged by light.
        smeared = bool(findings)
        if light_share is not None and light_share < light_limit and not smeared:
            findings.append(
                RuleFinding(
                    "dim_stars",
                    "clouded",
                    f"Dim stars: the same stars give {light_share:.0%} of their light in the clearest "
                    f"frames, limit {light_limit:.0%}"
                    + (f", sky {sky / typical_sky:.1f} times normal" if cloudy_sky else ""),
                )
            )
        if star_count < CLOUD_STAR_FRACTION * typical_stars:
            words = f"Few stars: {star_count} against a typical {typical_stars:.0f}" + (
                f", sky {sky / typical_sky:.1f} times normal" if cloudy_sky else ", sky level normal"
            )
            # Few stars under a normal sky is stored as "trailed" too. The
            # name is kept, because it is stored in the quality rows and in
            # `excluded_frames.json`; readers word it as "stars smeared, or far
            # fewer than usual".
            if light_share is not None and light_share >= light_limit and not cloudy_sky:
                findings.append(
                    RuleFinding(
                        "smeared_stars",
                        "trailed",
                        f"{words}, but the same stars give {light_share:.0%} of their light",
                    )
                )
            else:
                findings.append(RuleFinding("few_stars", "clouded" if cloudy_sky else "trailed", words))
        uneven_finding = None
        if uneven is not None and unevenness_limit is not None and uneven > unevenness_limit:
            # Against the session's own median, as the limit was derived.
            star_share = star_count / typical_stars if typical_stars else 1.0
            session_flux_share = None if flux is None or not median_flux else flux / median_flux
            transparency = (
                math.sqrt(star_share * session_flux_share) if session_flux_share is not None else star_share
            )
            stars_suffer = transparency < transparency_limit
            star_words = (
                f"star transparency {transparency:.2f} of the typical (limit {transparency_limit:.2f}; "
                f"stars {star_share:.2f}"
                + (f", star flux {session_flux_share:.2f})" if session_flux_share is not None else ")")
            )
            if stars_suffer:
                findings.append(
                    RuleFinding(
                        "uneven_sky",
                        "clouded",
                        f"Uneven sky, likely cloud: {uneven:.3f}, limit {unevenness_limit:.3f}; {star_words}",
                    )
                )
            else:
                uneven_finding = RuleFinding(
                    "uneven_sky_kept",
                    "kept",
                    f"Uneven sky (gradient or obstruction): {uneven:.3f}, limit {unevenness_limit:.3f}; "
                    f"{star_words}, so not cloud",
                )
        if offset is not None and offset > pointing_limit:
            reason = (
                f"Other field ({other_field_size} frames): not in this stack"
                if other_field_size
                else f"Pointing off the main field: {offset:.2f} of the field width, "
                f"limit {pointing_limit:.2f}"
            )
            findings.append(RuleFinding("off_field", "off_field", reason))
        if findings:
            decisions.append(_decision_from_findings(measurement, findings, typical_stars))
        elif uneven_finding is not None:
            flagged.append(_decision_from_findings(measurement, [uneven_finding], typical_stars))
    return decisions, flagged, notes


def _decision_from_findings(
    measurement: dict[str, Any], findings: Sequence[RuleFinding], typical_stars: float
) -> SetAsideDecision:
    """Build a decision from a frame's measurements and the rules it broke.

    Returns
    -------
    decision : `SetAsideDecision`
        The kind of the first finding, and every finding's reason.
    """
    return SetAsideDecision(
        path=measurement["path"],
        kind=findings[0].kind,
        reason="; ".join(finding.reason for finding in findings),
        star_count=int(measurement["star_count"]),
        typical_star_count=float(typical_stars),
        star_elongation=measurement.get("star_elongation"),
        sky_median_adu=float(measurement["sky_median_adu"]),
        sky_unevenness=measurement.get("sky_unevenness"),
        pointing_offset_fraction=measurement.get("pointing_offset_fraction"),
        findings=tuple(findings),
    )


def judge_batch(measurements: Sequence[dict[str, Any]]) -> list[SetAsideDecision]:
    """Pick the batch frames that fail the cloud and alignment check.

    Parameters
    ----------
    measurements : `Sequence` [`dict`]
        See `judge_batch_with_notes`.

    Returns
    -------
    decisions : `list` [`SetAsideDecision`]
        The frames to move, in the order given. Empty when the batch is
        too small to judge.
    """
    return judge_batch_with_notes(measurements)[0]


RULE_WORDS = {
    "trailed": "trailed",
    "wide_stars": "wide stars",
    "dim_stars": "dim stars",
    "few_stars": "few stars",
    "smeared_stars": "smeared stars",
    "uneven_sky": "uneven sky",
    "off_field": "off field",
}
"""The words that name each rule in a warning."""


def describe_many_set_aside(decisions: Sequence[SetAsideDecision], batch_size: int) -> str | None:
    """Write the warning for a batch in which many frames were set aside.

    Parameters
    ----------
    decisions : `Sequence` [`SetAsideDecision`]
        What `judge_batch_with_notes` found for the batch.
    batch_size : `int`
        Frames judged in the batch.

    Returns
    -------
    warning : `str` or `None`
        For example "35 of 123 frames set aside: 4 trailed, 12 off field, 19
        uneven sky". A frame that broke two rules counts under each. `None`
        when no more than `WARN_SET_ASIDE_FRACTION` of the batch was set
        aside.
    """
    if len(decisions) <= WARN_SET_ASIDE_FRACTION * batch_size:
        return None
    counts: dict[str, int] = defaultdict(int)
    for decision in decisions:
        for finding in decision.findings:
            counts[finding.rule] += 1
    parts = ", ".join(f"{count} {RULE_WORDS.get(rule, rule)}" for rule, count in counts.items())
    return f"{len(decisions)} of {batch_size} frames set aside: {parts}"


def stored_frame_values(
    target_id: str, metric: str, definition_version: int | None = None
) -> dict[str, float]:
    """Read the stored value of one frame metric for each frame of a target.

    A frame stored by colour plane has one row per plane, and the median of
    the planes is used. The store is only read.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    metric : `str`
        A frame-level metric name, for example ``frame.star_elongation``.
    definition_version : `int`, optional
        Only rows of this definition. A metric whose definition changed needs
        it, so values measured in two ways are never mixed.

    Returns
    -------
    values : `dict` [`str`, `float`]
        The newest stored value of each frame, by the frame's subject id
        (see `frame_subject_id`). Empty when the library has no such rows or
        no quality database.
    """
    try:
        store = QualityStore.from_configuration(get_configuration())
        rows = store.query(metric=metric, level=SubjectLevel.FRAME, target_id=target_id, library_only=True)
    except (AstrometricsError, sqlite3.Error, OSError) as error:
        logger.debug("Could not read the stored %s of '%s': %s", metric, target_id, error)
        return {}
    by_frame: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        if definition_version is not None and row.definition_version != definition_version:
            continue
        if row.value is not None and math.isfinite(row.value):
            by_frame[row.subject.subject_id].append(row.value)
    return {subject_id: statistics.median(values) for subject_id, values in by_frame.items()}


def stored_star_elongations(target_id: str) -> dict[str, float]:
    """Read the stored star elongation of each frame of a target.

    The frame measurement stores ``frame.star_elongation`` for every frame it
    measures (see `stored_frame_values`). A value of an earlier definition is
    not given, so that frame is measured again.

    Parameters
    ----------
    target_id : `str`
        The target's id.

    Returns
    -------
    elongations : `dict` [`str`, `float`]
        The newest stored value of each frame, by the frame's subject id.
    """
    return stored_frame_values(target_id, FRAME_STAR_ELONGATION, definition_version_of(FRAME_STAR_ELONGATION))


def stored_star_widths(target_id: str) -> dict[str, float]:
    """Read the stored star width of each frame of a target.

    The frame measurement stores ``frame.star_width_moffat_px`` for every
    frame it measures, beside the star elongation (see `stored_frame_values`).

    Parameters
    ----------
    target_id : `str`
        The target's id.

    Returns
    -------
    widths : `dict` [`str`, `float`]
        The newest stored width of each frame in pixels, by the frame's
        subject id.
    """
    return stored_frame_values(
        target_id, FRAME_STAR_WIDTH_MOFFAT_PX, definition_version_of(FRAME_STAR_WIDTH_MOFFAT_PX)
    )


def make_set_aside_measurer(
    target_id: str | None, paths: Sequence[str] = ()
) -> Callable[[str], dict[str, Any]]:
    """Build the function that measures one frame for the set-aside step.

    The raw-frame check gives the star count, sky level, sky grid and star
    positions. The star elongation and width are the frame's stored values. The
    frames of `paths` with no stored value of the present definition are
    measured here, many in one Siril run, when this function is built.

    Parameters
    ----------
    target_id : `str` or `None`
        The target's id. `None` reads no stored values.
    paths : `Sequence` [`str`], optional
        The frames that will be measured.

    Returns
    -------
    measure : `Callable`
        Takes a frame path and returns the measurement dict, with
        ``star_elongation``, ``star_width_px`` (each `None` when unknown) and
        ``elongation_source`` (``"stored"``, ``"measured"`` or `None`) added.
        A frame whose stars were measured here also carries ``_star_shapes``,
        which the stacking stage stores, so the next stack does not run Siril
        on the frame again.
    """
    elongations = stored_star_elongations(target_id) if target_id else {}
    widths = stored_star_widths(target_id) if target_id else {}
    # The width is what every measured frame has; an elongation can be missing
    # for good, when Siril gives none.
    shapes = measure_star_shapes([
        path for path in paths if not target_id or frame_subject_id(path, target_id) not in widths
    ])

    def measure(path: str) -> dict[str, Any]:
        """Measure one frame.

        Returns
        -------
        measurement : `dict`
            The raw-frame measurement plus the star shape.
        """
        measurement = kept_raw_frame_measurement(path)
        shape: StarShapes | None = shapes.get(path)
        if shape is not None:
            elongation, width = shape.elongation, shape.width_px
            measurement["_star_shapes"] = shape
        else:
            subject_id = frame_subject_id(path, target_id) if target_id else ""
            elongation, width = elongations.get(subject_id), widths.get(subject_id)
        source = "stored" if shape is None else "measured"
        measurement["star_elongation"] = elongation
        measurement["elongation_source"] = source if elongation is not None else None
        measurement["star_width_px"] = width
        return measurement

    return measure


def _measure_frames(
    frames: Sequence[Any],
    measure: Callable[[str], dict[str, Any]],
    progress: LoopProgress | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Measure frames in parallel, keeping the ones that can be read.

    Parameters
    ----------
    frames : `Sequence`
        The frames to measure.
    measure : `Callable`
        Measures one frame file.
    progress : `LoopProgress` or `None`, optional
        Told about each frame as its result comes in, to write progress lines.

    Returns
    -------
    measurements : `list` [`dict`]
        One entry per readable frame, in the order given.
    unreadable : `list` [`str`]
        Paths that raised an error.

    Notes
    -----
    `RunAbandonedError` is raised if the job was cancelled. No further frame
    is started.
    """

    def safe_measure(frame: Any) -> dict[str, Any] | None:
        # A frame that has not started when the job is cancelled is not
        # measured. The error must not be taken for an unreadable frame.
        raise_if_abandoned()
        try:
            measurement = measure(frame.path)
        except RunAbandonedError:
            raise
        except (AstrometricsError, *FITS_READ_ERRORS, *DATA_ERRORS) as error:
            logger.debug("Cannot measure '%s' for the set-aside check: %s", frame.path, error)
            return None
        measurement["path"] = frame.path
        return measurement

    # Worker threads start without the caller's job context. Each task gets
    # its own copy, so the messages it logs go to this job's log and not to
    # the log of every job that is running.
    caller_context = contextvars.copy_context()

    def measure_in_job_context(frame: Any) -> dict[str, Any] | None:
        """Measure one frame inside a copy of the caller's job context.

        Returns
        -------
        measurement : `dict` or `None`
            The frame's measurements, or `None` if it could not be read.
        """
        return caller_context.copy().run(safe_measure, frame)

    # A cancel is looked for while waiting (`completed_unless_abandoned`), so
    # it is seen within half a second even while every worker is busy. It
    # cancels the frames not yet started and does not wait for the frames in
    # progress, so the job stops after at most one frame per worker has been
    # read, and those results are dropped.
    with stopping_on_abandonment(ThreadPoolExecutor(max_workers=MEASUREMENT_THREADS)) as pool:
        futures = [pool.submit(measure_in_job_context, frame) for frame in frames]
        for _finished in completed_unless_abandoned(futures):
            if progress is not None:
                progress.tick()
    results = [future.result() for future in futures]
    unreadable = [frame.path for frame, result in zip(frames, results, strict=True) if result is None]
    if unreadable:
        # One line, not one per frame: a folder of missing frames would
        # otherwise bury the rest of the log.
        logger.warning(
            "Could not measure %d of %d frames for the set-aside check (first: '%s'). "
            "Run with debug logging to see each reason.",
            len(unreadable),
            len(frames),
            unreadable[0],
        )
    return [result for result in results if result is not None], unreadable


def find_frames_to_set_aside(
    frames: Sequence[Any],
    measure: Callable[[str], dict[str, Any]] | None = None,
    target_id: str | None = None,
) -> SetAsideReport:
    """Decide which frames fail the cloud and alignment check, moving none.

    Parameters
    ----------
    frames : `Sequence`
        Light frame records of the target.
    measure : `Callable`, optional
        Measures one frame file. Defaults to `make_set_aside_measurer`;
        tests pass a stand-in.
    target_id : `str`, optional
        The target's id, to read the stored star elongations of its frames
        when `measure` is not given.

    Returns
    -------
    report : `SetAsideReport`
        ``moved`` holds the decisions (nothing has been moved yet), ``notes``
        the batches left alone, ``unreadable`` the frames that could not be
        measured.
    """
    minimum_frames_to_judge = resolve(MINIMUM_FRAMES_TO_JUDGE).value
    kept_by_hand = {frame.path for frame in frames if is_put_back(frame)}
    report = SetAsideReport()
    batches = split_into_batches(frames)
    # Only batches big enough to judge are measured, so only they are counted.
    progress = LoopProgress(
        "Checked",
        sum(len(batch) for batch in batches if len(batch) >= minimum_frames_to_judge),
    )
    if measure is None:
        measure = make_set_aside_measurer(
            target_id,
            [frame.path for batch in batches if len(batch) >= minimum_frames_to_judge for frame in batch],
        )
    # Every batch is measured before any is judged, because the width rule
    # compares a batch with the target's other sessions.
    measured_batches: list[tuple[tuple[str, str, str], list[dict[str, Any]]]] = []
    for batch in batches:
        if len(batch) < minimum_frames_to_judge:
            report.batches_too_small += 1
            report.notes.append(
                f"{len(batch)} frame(s) of one night are too few to judge "
                f"(at least {minimum_frames_to_judge} needed); none moved."
            )
            continue
        measurements, unreadable = _measure_frames(batch, measure, progress)
        report.unreadable.extend(unreadable)
        report.measurements.extend(measurements)
        if len(measurements) < minimum_frames_to_judge:
            report.batches_too_small += 1
            report.notes.append(
                f"Only {len(measurements)} of {len(batch)} frame(s) of one night could be read "
                f"(at least {minimum_frames_to_judge} needed to judge); none moved."
            )
            continue
        frames_by_path = {frame.path: frame for frame in batch}
        for measurement in measurements:
            measurement.update(star_light.light_inputs(frames_by_path[measurement["path"]]))
        measured_batches.append((width_comparison_key(batch[0]), measurements))
    widths_by_key: dict[tuple[str, str, str], list[float | None]] = defaultdict(list)
    for key, measurements in measured_batches:
        widths_by_key[key].extend(measurement.get("star_width_px") for measurement in measurements)
    for key, measurements in measured_batches:
        decisions, flagged, judging_notes = judge_batch_in_full(
            measurements, typical_star_width(widths_by_key[key])
        )
        by_hand = [decision for decision in decisions if decision.path in kept_by_hand]
        if by_hand:
            decisions = [decision for decision in decisions if decision.path not in kept_by_hand]
            report.flagged.extend(
                replace(decision, reason=f"{PUT_BACK_REASON_PREFIX}{decision.reason}") for decision in by_hand
            )
            report.put_back_paths.update(decision.path for decision in by_hand)
            report.notes.append(f"{len(by_hand)} frame(s) fail a check but stay: they were put back by hand.")
        report.notes.extend(judging_notes)
        report.flagged.extend(flagged)
        if flagged:
            report.notes.append(
                f"{len(flagged)} of {len(measurements)} frames of one night have an uneven sky but "
                "normal stars (a gradient or an obstruction); they are kept and flagged."
            )
        for measurement in measurements:
            # The star positions were needed only to match the pointing.
            measurement.pop("_stars", None)
        warning = describe_many_set_aside(decisions, len(measurements))
        if warning:
            report.batches_with_many_set_aside += 1
            report.warnings.append(warning)
            report.warning_by_path.update({decision.path: warning for decision in decisions})
        report.batches_judged += 1
        report.moved.extend(decisions)
        report.verdicts.update(_verdicts(measurements, [*decisions, *by_hand]))
    return report


def _verdicts(measurements: Sequence[dict[str, Any]], failed: Sequence[SetAsideDecision]) -> dict[str, str]:
    """Give the one word of each judged frame.

    Returns
    -------
    verdicts : `dict` [`str`, `str`]
        By path: ``"good"`` or the first of `VERDICT_WORDS` that the frame's
        rules have. A frame that fails only a rule with no word (pointing at
        another field) has none.
    """
    rules = {decision.path: {finding.rule for finding in decision.findings} for decision in failed}
    verdicts = {}
    for measurement in measurements:
        broken = rules.get(measurement["path"], set())
        words = {VERDICT_WORDS[rule] for rule in broken if rule in VERDICT_WORDS}
        word = next((word for word in VERDICT_WORDS.values() if word in words), None if broken else "good")
        if word is not None:
            verdicts[measurement["path"]] = word
    return verdicts


def _keep_verdicts(frames: Sequence[Any], verdicts: dict[str, str]) -> None:
    """Write the stacker's words onto the frame records.

    A frame the stacker finds nothing wrong with stays "drifting": the stacker
    does not follow the drift.
    """
    for frame in frames:
        word = verdicts.get(frame.path)
        if word is None or (word == "good" and frame.quality.verdict == "drifting"):
            continue
        frame.quality.verdict = word


def set_aside_gate(report: SetAsideReport) -> GateResult:
    """Turn a set-aside report into the stack's gate record.

    The three outcomes are kept apart on purpose:

    - ``failed``: more than a quarter of a batch was set aside. The frames
      were moved all the same; the gate says how many and why, so a limit that
      does not suit the equipment is easy to see.
    - ``not_checked``: no batch had enough readable frames to judge, so
      nothing was checked.
    - ``passed``: at least one batch was judged and none had many frames set
      aside. Batches too small to judge are named in the detail.

    Parameters
    ----------
    report : `SetAsideReport`
        What `find_frames_to_set_aside` found.

    Returns
    -------
    gate : `GateResult`
        The result, named ``frame_set_aside``.
    """
    source = (
        f"at least {resolve(MINIMUM_FRAMES_TO_JUDGE).value} frames per night; "
        f"warns above {WARN_SET_ASIDE_FRACTION:.0%} set aside"
    )
    if report.batches_with_many_set_aside:
        return failed_gate(
            GATE_NAME,
            "; ".join(report.warnings),
            limit=WARN_SET_ASIDE_FRACTION,
            limit_source=source,
        )
    if report.batches_judged == 0:
        return unchecked_gate(
            GATE_NAME,
            "no night had enough readable frames to check for clouds or trails",
            limit_source=source,
        )
    detail = f"{report.batches_judged} night(s) checked, {len(report.moved)} frame(s) moved"
    if report.batches_too_small:
        detail += f"; {report.batches_too_small} night(s) too small to check"
    return passed_gate(GATE_NAME, limit=WARN_SET_ASIDE_FRACTION, limit_source=source, detail=detail)


def _unused_destination(directory: str, file_name: str) -> str:
    """Return a free path in `directory` for `file_name`.

    Returns
    -------
    destination : `str`
        ``directory/file_name``, or that name with ``_1``, ``_2`` and so on
        added when it is taken.
    """
    destination = os.path.join(directory, file_name)
    stem, extension = os.path.splitext(file_name)
    counter = 1
    while os.path.exists(destination):
        destination = os.path.join(directory, f"{stem}_{counter}{extension}")
        counter += 1
    return destination


def read_set_aside_manifest(manifest_path: str) -> list[dict[str, Any]]:
    """Read a set-aside manifest.

    Returns
    -------
    entries : `list` [`dict`]
        One entry per moved frame, or an empty list if there is no manifest.
    """
    if not os.path.exists(manifest_path):
        return []
    with open(manifest_path, encoding="utf-8") as manifest_file:
        return json.load(manifest_file)


def _write_manifest(manifest_path: str, entries: list[dict[str, Any]]) -> None:
    """Write a set-aside manifest.

    The new copy is written beside the old one and then replaces it, so a
    crash never leaves a half-written manifest.
    """
    temporary_path = manifest_path + ".tmp"
    with library_files.open_for_writing(temporary_path, "w", encoding="utf-8") as manifest_file:
        json.dump(entries, manifest_file, indent=2)
    library_files.replace(temporary_path, manifest_path)


def _move_to_set_aside(decision: SetAsideDecision, warning: str | None = None) -> str:
    """Move one frame into the `_excluded` folder beside it and record it.

    Parameters
    ----------
    decision : `SetAsideDecision`
        The frame to move and why.
    warning : `str`, optional
        The batch warning to store in the frame's manifest entry, when many
        frames of its batch were set aside.

    Returns
    -------
    new_path : `str`
        Where the frame now is.
    """
    set_aside_directory = os.path.join(os.path.dirname(decision.path), SET_ASIDE_FOLDER_NAME)
    library_files.make_folder(set_aside_directory, exist_ok=True)
    new_path = _unused_destination(set_aside_directory, os.path.basename(decision.path))
    library_files.move(decision.path, new_path)

    manifest_path = os.path.join(set_aside_directory, MANIFEST_FILE_NAME)
    entries = read_set_aside_manifest(manifest_path)
    entries.append({
        "file": os.path.basename(new_path),
        "original_path": decision.path,
        "kind": decision.kind,
        "reason": decision.reason,
        "star_count": decision.star_count,
        "typical_star_count": decision.typical_star_count,
        "star_elongation": decision.star_elongation,
        "sky_median_adu": decision.sky_median_adu,
        "sky_unevenness": decision.sky_unevenness,
        "pointing_offset_fraction": decision.pointing_offset_fraction,
        "rules": [finding.rule for finding in decision.findings],
        "moved_at": datetime.now(UTC).isoformat(timespec="seconds"),
    })
    if warning:
        entries[-1]["warning"] = warning
    _write_manifest(manifest_path, entries)
    return new_path


def set_aside_bad_frames(
    target: Any,
    frames: Sequence[Any],
    measure: Callable[[str], dict[str, Any]] | None = None,
) -> tuple[list[Any], SetAsideReport]:
    """Move frames that fail the cloud and alignment check out of the target.

    Only light frames are judged. The moved frames are removed from
    ``target.frames`` too, so the target no longer lists them, and its total
    exposure is recalculated. The target is changed in memory; the caller
    saves it. A run made with ``save=False`` leaves the files where they are
    and only leaves the frames out.

    Parameters
    ----------
    target : `Target`
        The target being stacked.
    frames : `Sequence`
        The frames the stack is about to use.
    measure : `Callable`, optional
        Measures one frame file; tests pass a stand-in. Defaults to
        `make_set_aside_measurer`.

    Returns
    -------
    kept_frames : `list`
        `frames` without the moved ones.
    report : `SetAsideReport`
        What was moved and what was left alone.
    """
    light_frames = list(frames)
    report = find_frames_to_set_aside(light_frames, measure, getattr(target, "id", None))
    _keep_verdicts(light_frames, report.verdicts)

    moved_paths: set[str] = set()
    for decision in list(report.moved):
        if in_unsaved_run():
            # The file stays where it is; only this run leaves it out.
            moved_paths.add(decision.path)
            continue
        try:
            _move_to_set_aside(decision, report.warning_by_path.get(decision.path))
        except OSError as error:
            logger.warning("Could not move '%s' into %s: %s", decision.path, SET_ASIDE_FOLDER_NAME, error)
            report.moved.remove(decision)
            report.notes.append(f"Could not move {os.path.basename(decision.path)}: {error}")
            continue
        moved_paths.add(decision.path)

    for warning in report.warnings:
        logger.warning("Set-aside check for target '%s': %s", getattr(target, "id", "?"), warning)
    if moved_paths:
        logger.info(
            "Left out %d frame(s) with clouds or trailed stars; %s is not changed (target '%s')."
            if in_unsaved_run()
            else "Moved %d frame(s) with clouds or trailed stars into %s for target '%s'.",
            len(moved_paths),
            SET_ASIDE_FOLDER_NAME,
            getattr(target, "id", "?"),
        )
        target.frames = [frame for frame in target.frames if frame.path not in moved_paths]
    kept_frames = [frame for frame in frames if frame.path not in moved_paths]
    return kept_frames, report


def drop_frames_already_set_aside(
    target: Any, frames: Sequence[Any], frames_path: str
) -> tuple[list[Any], list[Any]]:
    """Drop frames that an earlier run moved into `_excluded`.

    The set-aside step removes the frames it moves from the target's
    records, but that change only lasts if the target was saved afterwards.
    When it was not, the target still lists files that are no longer in
    their folder, and the stack would count them as frames it kept. A frame
    is dropped only when the `_excluded` manifest lists its original path
    and no file lies there now, so a frame that was restored stays.

    The target is changed in memory; the caller saves it.

    Parameters
    ----------
    target : `Target`
        The target being stacked.
    frames : `Sequence`
        The frames the stack is about to use.
    frames_path : `str`
        The library's frames folder, where the `_excluded` folders are found.

    Returns
    -------
    kept_frames : `list`
        `frames` without the ones already set aside.
    set_aside_frames : `list`
        The frames that were dropped.
    """
    set_aside_frames = find_frames_already_set_aside(getattr(target, "id", ""), frames, frames_path)
    if not set_aside_frames:
        return list(frames), []
    dropped_paths = {frame.path for frame in set_aside_frames}
    target.frames = [frame for frame in target.frames if frame.path not in dropped_paths]
    kept_frames = [frame for frame in frames if frame.path not in dropped_paths]
    return kept_frames, set_aside_frames


def find_frames_already_set_aside(target_id: str, frames: Sequence[Any], frames_path: str) -> list[Any]:
    """Find the frames that an earlier run moved into `_excluded`.

    A frame counts only when the `_excluded` manifest lists its original path
    and no file lies there now, so a frame that was restored does not count.
    Nothing is changed. The stacker (through `drop_frames_already_set_aside`)
    and the set-aside preview both use this one rule.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    frames : `Sequence`
        The frames to look through.
    frames_path : `str`
        The library's frames folder, where the `_excluded` folders are found.

    Returns
    -------
    set_aside_frames : `list`
        The frames of `frames` that are already set aside, in their order.
    """
    set_aside_paths = {
        os.path.normpath(entry.original_path) for entry in list_set_aside_frames(frames_path, target_id)
    }
    if not set_aside_paths:
        return []
    return [
        frame
        for frame in frames
        if os.path.normpath(frame.path) in set_aside_paths and not os.path.exists(frame.path)
    ]


def restore_set_aside_frames(directory: str, only_files: Collection[str] | None = None) -> list[str]:
    """Move set-aside frames back to where they came from.

    Parameters
    ----------
    directory : `str`
        A folder holding an `_excluded` folder, or the `_excluded` folder
        itself.
    only_files : `Collection` [`str`], optional
        The file names (as in the manifest's ``file`` field) to move back.
        The other frames stay in `_excluded`. Every frame is moved back when
        this is left out.

    Returns
    -------
    restored : `list` [`str`]
        The original paths of the frames moved back. A frame whose original
        place is now taken stays in `_excluded`.
    """
    set_aside_directory = (
        directory
        if os.path.basename(os.path.normpath(directory)) == SET_ASIDE_FOLDER_NAME
        else os.path.join(directory, SET_ASIDE_FOLDER_NAME)
    )
    manifest_path = os.path.join(set_aside_directory, MANIFEST_FILE_NAME)
    entries = read_set_aside_manifest(manifest_path)

    restored: list[str] = []
    remaining: list[dict[str, Any]] = []
    for entry in entries:
        current_path = os.path.join(set_aside_directory, entry["file"])
        original_path = entry["original_path"]
        if only_files is not None and entry["file"] not in only_files:
            remaining.append(entry)
            continue
        if not os.path.exists(current_path) or os.path.exists(original_path):
            remaining.append(entry)
            continue
        library_files.make_folder(os.path.dirname(original_path), exist_ok=True)
        library_files.move(current_path, original_path)
        restored.append(original_path)

    if remaining:
        _write_manifest(manifest_path, remaining)
    elif os.path.exists(manifest_path):
        library_files.delete_file(manifest_path)
        if not os.listdir(set_aside_directory):
            library_files.delete_empty_folder(set_aside_directory)
    return restored


def decision_to_set_aside_frame(decision: SetAsideDecision) -> SetAsideFrame:
    """Describe a decision in the shape the public API returns.

    Returns
    -------
    frame : `SetAsideFrame`
        The frame's measurements, with no move time and no folder yet.
    """
    return SetAsideFrame(
        file=os.path.basename(decision.path),
        original_path=decision.path,
        kind=decision.kind,
        reason=decision.reason,
        star_count=decision.star_count,
        typical_star_count=decision.typical_star_count,
        sky_median_adu=decision.sky_median_adu,
    )


def target_folder_names(target_id: str) -> list[str]:
    """List the folder names a target's lights may be stored under.

    Returns
    -------
    names : `list` [`str`]
        The id as written, then with spaces and underscores swapped, then
        with the spaces removed. Each name appears once.
    """
    return list(
        dict.fromkeys([
            target_id,
            target_id.replace(" ", "_"),
            target_id.replace("_", " "),
            target_id.replace(" ", ""),
        ])
    )


def find_set_aside_folders(frames_path: str, target_id: str) -> list[str]:
    """Find the `_excluded` folders that hold set-aside frames of a target.

    Parameters
    ----------
    frames_path : `str`
        The library's frames folder.
    target_id : `str`
        The target's id.

    Returns
    -------
    folders : `list` [`str`]
        Paths of the `_excluded` folders below the target's ``lights``
        folder that hold a manifest.
    """
    folders = []
    for name in target_folder_names(target_id):
        root = os.path.join(frames_path, "lights", name)
        if not os.path.isdir(root):
            continue
        folders.extend(
            directory
            for directory, _, files in os.walk(root)
            if os.path.basename(directory) == SET_ASIDE_FOLDER_NAME and MANIFEST_FILE_NAME in files
        )
    return folders


def list_set_aside_frames(frames_path: str, target_id: str) -> list[SetAsideFrame]:
    """List the frames set aside for a target, as the manifests record them.

    Parameters
    ----------
    frames_path : `str`
        The library's frames folder.
    target_id : `str`
        The target's id.

    Returns
    -------
    frames : `list` [`SetAsideFrame`]
        One entry per frame still in an `_excluded` folder, with the folder
        it is in.
    """
    frames = []
    for folder in find_set_aside_folders(frames_path, target_id):
        for entry in read_set_aside_manifest(os.path.join(folder, MANIFEST_FILE_NAME)):
            frames.append(
                SetAsideFrame(
                    file=entry["file"],
                    original_path=entry["original_path"],
                    kind=entry["kind"],
                    reason=entry["reason"],
                    star_count=entry["star_count"],
                    typical_star_count=entry["typical_star_count"],
                    roundness=entry.get("roundness"),
                    sky_median_adu=entry["sky_median_adu"],
                    moved_at=entry.get("moved_at"),
                    folder=folder,
                )
            )
    return frames
