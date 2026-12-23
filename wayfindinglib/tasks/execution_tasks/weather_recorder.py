"""Purpose: Save the weather of a night to its package.

Description: `WeatherRecorder` reads the temperature and humidity that the
INDI session reports, at a fixed interval, and adds each reading to the
package of the night. It sends no command to any device. Guiding is not
recorded here: the guide logs and the live guiding reader keep it.
"""

import logging
import re
import threading
from datetime import UTC, datetime
from typing import Any

from astrometricslib.exceptions import NotFoundError
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.observation_package import WeatherSample

__all__ = ["WeatherRecorder"]

logger = logging.getLogger(__name__)

_LEADING_FLOAT_PATTERN = re.compile(r"-?\d+(\.\d+)?")


def _parse_leading_float(value: Any) -> float | None:
    """Read the number that an INDI status text begins with.

    Parameters
    ----------
    value : `Any`
        The text, such as ``"10.5 C"``.

    Returns
    -------
    number : `float` or `None`
        The number, or `None` for a text with none, such as a dash.
    """
    match = _LEADING_FLOAT_PATTERN.match(str(value))
    return float(match.group()) if match else None


class WeatherRecorder:
    """Add weather readings to a package until it is told to stop.

    Parameters
    ----------
    indi_driver : `Any`
        The driver to read the status from.
    butler : `DiskButler`
        The storage.
    snapshot_interval_seconds : `int`, optional
        How often to save a reading (default 300).
    """

    def __init__(self, indi_driver: Any, butler: DiskButler, snapshot_interval_seconds: int = 300) -> None:
        self._indi_driver = indi_driver
        self._butler = butler
        self._snapshot_interval_seconds = snapshot_interval_seconds

    def read_weather(self) -> WeatherSample:
        """Read the weather now.

        Returns
        -------
        sample : `WeatherSample`
            The reading. A value the equipment does not report is `None`.
        """
        status = self._indi_driver.get_status()
        return WeatherSample(
            time=datetime.now(UTC),
            ambient_temperature_c=_parse_leading_float(getattr(status, "temperature", None)),
            humidity_percent=_parse_leading_float(getattr(status, "humidity", None)),
        )

    def run(self, package_id: str, stop: threading.Event) -> None:
        """Save a reading at every interval until `stop` is set.

        Each reading is stored at once, so a crash loses none.

        Parameters
        ----------
        package_id : `str`
            The package of the night.
        stop : `threading.Event`
            Set it to end the loop.

        Notes
        -----
        Raises `NotFoundError` if the package is not stored.
        """
        while not stop.wait(self._snapshot_interval_seconds):
            sample = self.read_weather()

            def add(records: PlanRecords, sample: WeatherSample = sample) -> None:
                """Add the reading to the package.

                Raises
                ------
                NotFoundError
                    If the package is not stored.
                """
                package = records.packages.get(package_id)
                if package is None:
                    raise NotFoundError(
                        f"No observation package {package_id!r}.", details={"package_id": package_id}
                    )
                package.weather.append(sample)

            self._butler.change_plan(add)
