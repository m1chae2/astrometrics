"""The quality checks the asteroid detection pipeline declares.

The pipeline registers no metric. It declares job checks: the run's gates
(see `record_quality.asteroid_run_gates`) and its notices, stored with the
run's job, with their outcome (passed, failed or not checked) and limit.

Names follow ``<checkpoint>.<snake_case>``, so a gate's name is joined to the
prefix ``gate_`` (for example ``asteroid_detection.gate_track_residuals``).
"""

from astrometricslib.models.quality.check_spec import CheckSpec
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.pipelines.shared.quality.notices import camera_without_profile_spec, notice_spec

ASTEROID_NOTICE_EPHEMERIS_QUERY_CAP = "asteroid_detection.notice_ephemeris_query_cap_reached"

ASTEROID_GATE_SEARCH_FRAMES = "asteroid_detection.gate_search_frames"
ASTEROID_GATE_POINTING_METADATA = "asteroid_detection.gate_pointing_metadata"
ASTEROID_GATE_EPHEMERIS_CROSS_MATCH = "asteroid_detection.gate_ephemeris_cross_match"
ASTEROID_GATE_UNMATCHED_MOVERS = "asteroid_detection.gate_unmatched_movers"
ASTEROID_GATE_TRACK_RESIDUALS = "asteroid_detection.gate_track_residuals"


def ephemeris_query_cap_notice_spec() -> CheckSpec:
    """Declare the notice for a run that hit the known-asteroid question limit.

    Returns
    -------
    spec : `CheckSpec`
        A run-level notice. Its value is the number of confirmed movers left
        unchecked; the row is stored only when the limit was reached.
    """
    return notice_spec(
        ASTEROID_NOTICE_EPHEMERIS_QUERY_CAP,
        SubjectLevel.RUN,
        "count",
        "Whether the limit on questions to the known-asteroid database was reached.",
    )


ASTEROID_DETECTION_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        ASTEROID_GATE_SEARCH_FRAMES,
        "count",
        "Whether enough frames were searched for a track to be possible.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTEROID_GATE_POINTING_METADATA,
        "count",
        "Whether any frame was left out for a missing pointing header.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTEROID_GATE_EPHEMERIS_CROSS_MATCH,
        "count",
        "Whether the known-asteroid database could be asked about the confirmed movers.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTEROID_GATE_UNMATCHED_MOVERS,
        "count",
        "Whether any confirmed mover matched no known asteroid.",
        (SubjectLevel.RUN,),
    ),
    CheckSpec(
        ASTEROID_GATE_TRACK_RESIDUALS,
        "",
        "Whether the straight-line test was judged against a measured position error.",
        (SubjectLevel.RUN,),
    ),
    camera_without_profile_spec("asteroid_detection"),
    ephemeris_query_cap_notice_spec(),
)
