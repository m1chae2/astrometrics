"""Purpose: Small helpers that put quality findings into everyday words.

Description: Every quality rule has a technical message (with the numbers,
for scripts and the AI companion) and a plain message (for the observer).
The plain message is one or two short sentences in everyday words. This
module holds the few helpers the rules share when they write it:

* `exposure_phrases` writes the exposure of a capture setting as a phrase
  that reads well mid-sentence ("the 90 s frames", or "these frames" when the
  exposure is not known).
* `plain_missing_data` writes the plain message of a rule that could not be
  checked because data is missing.
* `format_plain` fills a rule's plain template, and stops with a clear error
  when a field is missing, so a wrong template is found by a test and not
  by a user.

The module imports only the rule model.
"""

from collections.abc import Mapping
from typing import Any

from wayfindinglib.models.quality.rule import QualityRule

__all__ = [
    "exposure_phrases",
    "format_plain",
    "plain_missing_data",
]


def exposure_phrases(exposure_s: float | None) -> dict[str, str]:
    """Write a capture setting's exposure as phrases for plain templates.

    Parameters
    ----------
    exposure_s : `float` or `None`
        The exposure of one frame, in seconds, or ``None`` when the setting
        does not say.

    Returns
    -------
    phrases : `dict` [`str`, `str`]
        ``exposure_phrase`` (``"the 90 s frames"`` or ``"these frames"``) and
        ``exposure_clause`` (``"90 s "`` or an empty string, to put before the
        word "frames").
    """
    if exposure_s is None:
        return {"exposure_phrase": "these frames", "exposure_clause": ""}
    return {
        "exposure_phrase": f"the {exposure_s:g} s frames",
        "exposure_clause": f"{exposure_s:g} s ",
    }


def format_plain(rule: QualityRule, values: Mapping[str, Any]) -> str:
    """Fill a rule's plain template.

    Parameters
    ----------
    rule : `QualityRule`
        The rule.
    values : `Mapping` [`str`, `Any`]
        The fields of the template. Extra fields are ignored.

    Returns
    -------
    plain_message : `str`
        The plain message.

    Notes
    -----
    A template that needs a field ``values`` does not hold raises a
    ``KeyError``. That is a bug in the code that builds the statement, and a
    test finds it.
    """
    return rule.plain_wording.format_map(dict(values))


def plain_missing_data(rule_name: str) -> str:
    """Write the plain message of a rule that could not be checked.

    Parameters
    ----------
    rule_name : `str`
        The rule's name, such as ``"calibration_gap"``.

    Returns
    -------
    plain_message : `str`
        A sentence that says the check could not be made and where to read
        what is missing.
    """
    words = rule_name.replace("_", " ")
    return (
        f"'{words}' could not be checked yet because some measurements are missing. "
        "The reason says what to measure."
    )
