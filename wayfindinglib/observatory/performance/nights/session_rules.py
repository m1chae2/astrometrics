"""Purpose: The rule table of the per-night analyses.

Description: The guiding and capture analyses of one observing night
(`wayfindinglib.observatory.performance`) used to have a shape of their own
for the
things they say. They now make `TargetStatement` objects, so there is one
advice shape in the library. This module holds one `QualityRule` row for each
thing they, and the focus drift of a night, can say. A row gives the
statement kind, the severity of a warning, the action class, the register
entry ID behind it and the confidence it gives.

The evidence status of the analyses is:

* Guiding rules: partly measured.
* Capture rules: partly measured.
* The focus drift: a design estimate.

A statement built from a row can have a lower confidence than the row when
its evidence is weaker than the rule assumes (a poor guide signal, limits from
partly matching equipment, a proxy). The row gives the base label only.

A statement that says a night is within its limits is a ``constraint`` with
``info`` severity. It states where the night sits against a limit and asks
for nothing. Missing data is an ``insufficient_data`` statement with its
reason, as everywhere else.

This module imports only models, so Control and Planning code can both read
the table. The statements are built in `wayfindinglib.observatory.performance`.
"""

from wayfindinglib.models.quality.rule import QualityRule
from wayfindinglib.models.quality.statements import ActionClass, Confidence, Severity, StatementKind

__all__ = ["SESSION_RULES", "SESSION_RULES_BY_NAME"]

_GUIDING_ENTRY = "WAY-45"
_CAPTURE_ENTRY = "WAY-46"


def _guiding_rule(
    name: str,
    kind: StatementKind,
    severity: Severity,
    action_class: ActionClass | None,
    wording: str,
    purpose: str,
    *,
    plain_wording: str,
) -> QualityRule:
    """Build one row of the guiding analysis.

    Returns
    -------
    rule : `QualityRule`
        The row, backed by (partly measured).
    """
    return QualityRule(
        name=name,
        statement_kind=kind,
        action_class=action_class,
        severity=severity,
        register_entry=_GUIDING_ENTRY,
        confidence=Confidence.PARTLY_MEASURED,
        wording=wording,
        plain_wording=plain_wording,
        purpose=purpose,
    )


def _capture_rule(
    name: str,
    kind: StatementKind,
    severity: Severity,
    action_class: ActionClass | None,
    wording: str,
    purpose: str,
    *,
    plain_wording: str,
) -> QualityRule:
    """Build one row of the capture analysis.

    Returns
    -------
    rule : `QualityRule`
        The row, backed by (partly measured).
    """
    return QualityRule(
        name=name,
        statement_kind=kind,
        action_class=action_class,
        severity=severity,
        register_entry=_CAPTURE_ENTRY,
        confidence=Confidence.PARTLY_MEASURED,
        wording=wording,
        plain_wording=plain_wording,
        purpose=purpose,
    )


_WARNING = StatementKind.WARNING
_RECOMMENDATION = StatementKind.RECOMMENDATION
_CONSTRAINT = StatementKind.CONSTRAINT
_MISSING = StatementKind.INSUFFICIENT_DATA

SESSION_RULES: tuple[QualityRule, ...] = (
    _guiding_rule(
        "guiding_insufficient_data",
        _MISSING,
        Severity.INFO,
        None,
        "Only {samples} measured guide samples exist for this night; at least {minimum} are needed.",
        "A night with too few guide samples cannot be judged, so the analysis says so and stops.",
        plain_wording=(
            "Only {samples:.0f} guide readings exist for this night, too few to judge the guiding. Guide "
            "for at least six minutes with the guide log on."
        ),
    ),
    _guiding_rule(
        "recalibrate_guider",
        _WARNING,
        Severity.WARNING,
        ActionClass.SESSION_PROCEDURE,
        "The guider's calibration measured a mount speed that is impossible or unusual. Recalibrate it.",
        "Corrections from a wrong calibration move the mount the wrong amount.",
        plain_wording=(
            "The guider's calibration looks wrong, so its corrections were off. Recalibrate it under a clear "
            "sky with a bright, well-focused star."
        ),
    ),
    _guiding_rule(
        "check_guide_signal",
        _WARNING,
        Severity.WARNING,
        ActionClass.ADJUSTMENT,
        "The guiding data was gathered poorly: {failed_checks}.",
        "Error numbers from a weak, lost or jumping guide star describe the measurement, not the mount.",
        plain_wording=(
            "The guiding data was poor this night, so its error numbers say little about the mount. Check the"
            " guide camera settings, the guide focus and the sky."
        ),
    ),
    _guiding_rule(
        "update_guide_optics_configuration",
        _WARNING,
        Severity.WARNING,
        ActionClass.ADJUSTMENT,
        "The guide log's plate scale differs from the configured guide equipment.",
        "Limits and calibration use the configured optics, so a wrong configuration makes them wrong.",
        plain_wording=(
            "The pixel size of the guide camera in the log differs from your setup. Update the guide scope or"
            " camera so the checks use the real optics."
        ),
    ),
    _guiding_rule(
        "guiding_above_limit",
        _RECOMMENDATION,
        Severity.ADVICE,
        ActionClass.ADJUSTMENT,
        "Guiding error was {rms:.2f} arcsec per axis, above the {limit:.2f} arcsec this equipment absorbs.",
        "Guiding error above the limit widens stars more than the blur tolerance allows.",
        plain_wording=(
            "The guiding drifted by about {error:.2f} arcsec, more than your equipment can absorb "
            "({limit:.2f}), so stars may look soft. Check the mount balance and the guide settings."
        ),
    ),
    _guiding_rule(
        "exposure_length_limited",
        _RECOMMENDATION,
        Severity.ADVICE,
        ActionClass.CAPTURE_SETTINGS,
        "Only {clean_fraction:.0%} of {exposure_s:g} s exposures would have had clean guiding.",
        "An exposure length that rarely has clean guiding wastes frames; a shorter one may work.",
        plain_wording=(
            "Only about {clean_percent:.0f}% of {exposure_s:g} s frames would have guided cleanly, so "
            "frames this long may be wasted. Try shorter frames, or check the guiding."
        ),
    ),
    _capture_rule(
        "captures_not_in_library",
        _RECOMMENDATION,
        Severity.ADVICE,
        ActionClass.SESSION_PROCEDURE,
        "Ekos finished {captures_without_frame} light exposures that have no frame in the library.",
        "Without all the frames, the analysis describes only part of the night.",
        plain_wording=(
            "{captures_without_frame:.0f} light exposures finished in Ekos but have no frame in the library, "
            "so this analysis sees only part of the night. Download or sort the missing frames."
        ),
    ),
    _capture_rule(
        "frequent_aborted_captures",
        _RECOMMENDATION,
        Severity.ADVICE,
        ActionClass.SESSION_PROCEDURE,
        "{aborted_captures} exposures were cancelled, more than on 90% of this equipment's earlier nights.",
        "Many cancelled exposures point at a cause to find in the session log.",
        plain_wording=(
            "{aborted_captures:.0f} exposures were cancelled, more than on most earlier nights. Look at the "
            "session log to find out why."
        ),
    ),
    _capture_rule(
        "sensor_temperature_drift",
        _RECOMMENDATION,
        Severity.INFO,
        ActionClass.CALIBRATION,
        "{frames_outside_tolerance} frames were taken far from the night's median sensor temperature.",
        "One set of dark frames suits only frames near its own temperature.",
        plain_wording=(
            "{frames_outside_tolerance:.0f} frames were taken at a different camera temperature than the "
            "rest. One set of darks may not fit them all, so take darks at several temperatures."
        ),
    ),
    QualityRule(
        name="focus_drift",
        statement_kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.SESSION_PROCEDURE,
        register_entry="WAY-D09",
        confidence=Confidence.DESIGN_ESTIMATE,
        wording=(
            "Stars widen by {slope:.2f} px per degree C. To keep the width within {allowed_percent:.0f}% of "
            "best focus, refocus every {interval:.1f} degrees C (give or take {tolerance:.1f})."
        ),
        plain_wording=(
            "Stars get wider as the temperature changes, so refocus roughly every "
            "{interval:.1f} "
            "degrees C "
            "(give or take {tolerance:.1f})."
        ),
        purpose=(
            "Focus moves with temperature, so a refocus interval keeps the stars sharp through the night."
        ),
    ),
)
"""One row for each thing the per-night analyses can say.

The names are the former ``RecommendationKind`` values, except that the
``insufficient_data`` kind carries the name of its analysis, so every name is
unique across the library.
"""

SESSION_RULES_BY_NAME: dict[str, QualityRule] = {rule.name: rule for rule in SESSION_RULES}
"""The rows by name, for building a statement from its rule."""
