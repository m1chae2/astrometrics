"""The declaration of one job check, the small sibling of a `MetricSpec`.

A check is a warning a job stores about its own work: a self-check
(``<pipeline>.gate_*``), a notice (``<pipeline>.notice_*``) or a give-up time.
It is stored as a quality row under its name, with the value, limit, outcome,
reason and action, but it is not a quality metric: the metric listing does not
offer it. The registry keeps this record only to check rows on writing and to
give them a unit on reading.
"""

from dataclasses import dataclass
from typing import ClassVar

from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.quality.metric_spec import UncertaintyKind


@dataclass(frozen=True)
class CheckSpec:
    """The declaration of one job check.

    Parameters
    ----------
    name : `str`
        The check name, such as ``"stacking.gate_flat_level"``.
    unit : `str`
        The unit of the value and of the limit.
    meaning : `str`
        One line in plain words.
    levels : `tuple` of `SubjectLevel`
        The subject levels the check applies to.
    definition_version : `int`, optional
        Raised whenever the way the value is found changes.
    """

    name: str
    unit: str
    meaning: str
    levels: tuple[SubjectLevel, ...]
    definition_version: int = 1

    # A check stores no uncertainty.
    uncertainty_kind: ClassVar[UncertaintyKind] = UncertaintyKind.NONE
