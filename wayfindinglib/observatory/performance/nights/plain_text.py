"""Purpose: Small helpers that put quality findings into everyday words.

Description: Every quality rule has a technical message (with the numbers,
for scripts and the AI companion) and a plain message (for the observer).
The plain message is one or two short sentences in everyday words. This
module holds the few helpers the rules share when they write it:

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
    "format_plain",
    "plain_missing_data",
]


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
        The rule's name, such as ``"focus_drift"``.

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
