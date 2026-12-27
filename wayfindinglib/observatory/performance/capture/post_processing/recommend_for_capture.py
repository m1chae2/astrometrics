"""Purpose: Turn a night's capture measurements into statements.

Description: Reads the pre-processing verdicts and the processing
measurements and says what, if anything, to change. Every statement is a
`TargetStatement` built from its row of the session rule table
(`wayfindinglib.observatory.performance.nights.session_rules`). Every statement
carries the evidence it rests on and the equipment-derived limit it was
compared with, so a reader can check it, and a confidence that says how far
the evidence alone supports it.

Rules applied, in order:

1. Too few frames: there is nothing to judge, so no statement.
2. Exposures Ekos finished that are not in the library.
3. Exposures cancelled more often than usual.
4. Sensor temperatures too far apart for one set of dark frames.
5. If nothing above applied, there is no statement. No warning means
   the night is within limits.

Every statement is about the equipment. How good the pictures are is in the
``quality`` of each frame and stack.

The counts and values a statement rests on go in `values`. Confidence is the
evidence status of the capture rules.
"""

from wayfindinglib.models.equipment_and_site.performance_envelope import PerformanceEnvelope
from wayfindinglib.models.quality.statements import TargetStatement
from wayfindinglib.models.session.capture_quality import CaptureInputQuality
from wayfindinglib.observatory.performance.nights.rule_support import (
    design_limit,
    envelope_limits,
    rule_confidence,
    session_statement,
    sort_by_severity,
)


def _captures_not_in_library(input_quality: CaptureInputQuality) -> TargetStatement | None:
    """Advise when Ekos finished exposures that have no frame in the library.

    Returns
    -------
    statement : `TargetStatement` or `None`
        Advice to download the missing frames, or `None` if every exposure
        has a frame or there is no Ekos record to compare with.
    """
    missing = input_quality.captures_without_frame
    if not missing:
        return None
    unknown_kind = input_quality.captures_without_frame_of_unknown_kind or 0
    caveat = (
        f" A further {unknown_kind} exposures have no saved path in the Ekos log and are not counted."
        if unknown_kind
        else ""
    )
    return session_statement(
        "captures_not_in_library",
        message=(
            f"Ekos finished {missing} light exposures this night that have no frame in the library "
            f"({input_quality.light_frames} frames are there). Download or sort the missing frames, "
            f"or this analysis describes only part of the night.{caveat}"
        ),
        values={
            "captures_without_frame": float(missing),
            "unclassified_captures_without_frame": float(unknown_kind),
            "ekos_light_captures": float(input_quality.ekos_light_captures or 0),
            "library_frames": float(input_quality.light_frames),
        },
        limits=[
            design_limit(
                input_quality.match_window_s,
                "s",
                "Farthest apart an Ekos exposure and a frame may start and still be the same exposure.",
                "WAY-D47",
            )
        ],
        confidence=rule_confidence("capture"),
    )


def _frequent_aborts(
    input_quality: CaptureInputQuality, envelope: PerformanceEnvelope | None
) -> TargetStatement | None:
    """Advise when an unusual share of exposures was cancelled.

    Returns
    -------
    statement : `TargetStatement` or `None`
        Advice, or `None` if the share was not above the limit.
    """
    if not input_quality.has_frequent_aborts:
        return None
    return session_statement(
        "frequent_aborted_captures",
        message=(
            f"{input_quality.aborted_captures} exposures were cancelled "
            f"({input_quality.abort_fraction:.0%} of those started), more than 90% of this equipment's "
            "earlier nights. Ekos cancels an exposure when the guider loses its star, focusing "
            "starts, or the operator stops the sequence; check the session log for the cause."
        ),
        values={
            "aborted_captures": float(input_quality.aborted_captures or 0),
            "abort_fraction": input_quality.abort_fraction,
        },
        limits=envelope_limits(
            envelope,
            ("capture_abort_fraction_high_limit",),
            applies=input_quality.limits_equipment_match != "none",
        ),
        confidence=rule_confidence("capture", degraded=True),
    )


def _temperature_spread(input_quality: CaptureInputQuality) -> TargetStatement | None:
    """Note when one set of dark frames cannot suit every frame of the night.

    Returns
    -------
    statement : `TargetStatement` or `None`
        An information-level note, or `None` if every frame is within the
        dark-temperature tolerance of the night's median.
    """
    if not input_quality.frames_outside_dark_tolerance:
        return None
    return session_statement(
        "sensor_temperature_drift",
        message=(
            f"{input_quality.frames_outside_dark_tolerance} frames were taken more than "
            f"{input_quality.dark_temperature_tolerance_c:g} C from the night's median sensor "
            f"temperature (the spread was {input_quality.sensor_temperature_spread_c:.1f} C). A dark "
            "frame calibrates a light well only within that range, so take darks at several "
            "temperatures, or let the sensor settle before imaging."
        ),
        values={
            "frames_outside_tolerance": float(input_quality.frames_outside_dark_tolerance),
            "temperature_spread_c": input_quality.sensor_temperature_spread_c,
        },
        limits=[
            design_limit(
                input_quality.dark_temperature_tolerance_c,
                "degC",
                "How far a dark frame's temperature may differ from a light frame's and still calibrate it, "
                "as the science library's matcher judges it.",
                "WAY-D47",
            )
        ],
        confidence=rule_confidence("capture"),
    )


def recommend_for_capture(
    input_quality: CaptureInputQuality, envelope: PerformanceEnvelope | None = None
) -> list[TargetStatement]:
    """Recommend what, if anything, to change after a night of capture.

    Parameters
    ----------
    input_quality : `CaptureInputQuality`
        The pre-processing result.
    envelope : `PerformanceEnvelope` or `None`, optional
        The equipment-derived limits. The statements list the ones they
        were compared with; without it they list none.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        Warnings first, then advice, then information.
    """
    if not input_quality.has_enough_frames:
        return []
    found = [
        _captures_not_in_library(input_quality),
        _frequent_aborts(input_quality, envelope),
        _temperature_spread(input_quality),
    ]
    recommendations = [item for item in found if item is not None]
    return sort_by_severity(recommendations)
