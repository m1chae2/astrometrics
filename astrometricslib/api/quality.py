"""The quality sub-API: the measurements that earlier runs stored.

`QualityRecords` is ``astrometrics.quality``. Its ``records``
(`QualityMeasurements`) read the stored measurements. What was measured on a
frame, a stack, a light curve or a spectrum is in the ``quality`` of that
object, and the checks a job made are in ``astrometrics.jobs.get_checks``.
"""

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.quality.measurement import QualityMeasurement
from astrometricslib.models.target import Target

__all__ = ["QualityMeasurements", "QualityRecords"]


class QualityMeasurements:
    """The quality measurements that earlier runs stored.

    Reached as ``astrometrics.quality.records``. Nothing here measures or
    writes. A library with no stored measurements yet gives empty answers,
    and no database file or table is created by asking.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the library folder.
    """

    def __init__(self, config: AppConfiguration) -> None:
        self._config = config

    def query(
        self, *, metric: str | None = None, level: str | None = None, target: Target | None = None
    ) -> Page[QualityMeasurement]:
        """Read the newest stored measurement of each subject and metric.

        Owner:
            astrometricslib.pipelines.shared.quality.stored_measurements.query_measurements

        Parameters
        ----------
        metric : `str`, optional
            Only this metric, such as ``"frame.star_width_moffat_px"``.
        level : `str`, optional
            Only subjects of this level: ``"frame"``, ``"stack"``,
            ``"target"`` and so on (the values of `SubjectLevel`).
        target : `Target`, optional
            Only this target.

        Returns
        -------
        rows : `Page` [`QualityMeasurement`]
            The matching measurements, oldest first.

        Notes
        -----
        Raises `InvalidArgumentError` if ``metric`` is not registered or
        ``level`` is unknown. A stored row that fails the model's checks
        raises `StorageError`.
        """
        from astrometricslib.pipelines.shared.quality.stored_measurements import query_measurements

        return query_measurements(self._config, metric=metric, level=level, target=target)


class QualityRecords:
    """The quality sub-API, ``astrometrics.quality``.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    """

    records: QualityMeasurements

    def __init__(self, config: AppConfiguration) -> None:
        self.records = QualityMeasurements(config)
        """The stored measurements."""
