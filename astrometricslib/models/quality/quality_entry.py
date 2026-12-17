"""The shape of one metric's entry in a product's ``quality`` group.

A star's light curve and a star's spectrum each carry a ``quality`` group. Each
registered metric of the product is one field of that group, and its value is
a `QualityEntry`. The entry has the fields of a `QualityMeasurement` that a
reader of one product needs: the value with its error bar, the unit, the
status, the reason, the outcome of the check against its limit, the limit and
the job that made it.

The classes that hold the entries are generated from the metric registry (see
`pipelines/shared/quality/quality_class_generator.py`).
"""

import math
from typing import Self

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.limit import QualityLimit
from astrometricslib.models.quality.measurement import MeasurementStatus


class QualityEntry(BaseModel):
    """One metric's value for one product, with how far to trust it.

    Parameters
    ----------
    value : `float` or `None`
        The value. ``None`` exactly when the status is ``not_measured``.
    value_err : `float` or `None`
        The statistical 1-sigma error bar of the value, in the same unit.
        ``None`` when the metric reports no uncertainty.
    unit : `str`
        The metric's unit from its declaration. ``""`` for a unitless value.
    status : `MeasurementStatus`
        Measured, assumed or not measured.
    reason : `str`
        Why the value is missing or assumed. Required for ``not_measured``
        and ``assumed``. It also holds the one-line note a check adds, such as
        why the type differs from the catalog's.
    check_outcome : `GateStatus` or `None`
        Whether the value passed, failed or was not checked against its limit.
        ``None`` for a metric with no limit.
    limit : `QualityLimit` or `None`
        The limit the check used, with its source.
    job_id : `str`
        The job that made the value.
    """

    model_config = ConfigDict(frozen=True)

    value: float | None = None
    value_err: float | None = None
    unit: str = ""
    status: MeasurementStatus
    reason: str = ""
    check_outcome: GateStatus | None = None
    limit: QualityLimit | None = None
    job_id: str

    @field_validator("value", "value_err")
    @classmethod
    def _require_finite_number(cls, number: float | None) -> float | None:
        """Refuse NaN and infinity, which no entry may hold.

        Parameters
        ----------
        number : `float` or `None`
            The value or error bar being set.

        Returns
        -------
        number : `float` or `None`
            The same number.

        Raises
        ------
        ValueError
            If the number is NaN or infinite.
        """
        if number is not None and not math.isfinite(number):
            raise ValueError("A value or error bar must be a finite number, not NaN or infinity.")
        return number

    @model_validator(mode="after")
    def _check_value_matches_status(self) -> Self:
        """Check that the value, reason and limit fit the status.

        Returns
        -------
        entry : `QualityEntry`
            This entry, unchanged.

        Raises
        ------
        ValueError
            If the value, reason or limit do not fit the status.
        """
        if self.status == MeasurementStatus.NOT_MEASURED:
            if self.value is not None:
                raise ValueError("A not_measured entry must have value None.")
        elif self.value is None:
            raise ValueError(f"A {self.status.value} entry must have a value.")
        if self.status != MeasurementStatus.MEASURED and not self.reason.strip():
            raise ValueError(f"A {self.status.value} entry must give a reason.")
        if self.value_err is not None and self.value is None:
            raise ValueError("An entry with no value cannot have an error bar.")
        return self
