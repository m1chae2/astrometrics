"""Purpose: Abstract base class for guiding drivers.

Description: Guiding keeps a guide star still on the guide camera by
sending the mount short correction pulses. The guider that does it is
chosen by the active telescope's ``guiding_protocol`` setting:

- ``phd2``: PHD2 runs the guiding. The driver reads PHD2's guide steps,
  and the pulses KStars/Ekos sends to the mount when PHD2 is quiet.
- ``internal``: KStars/Ekos commands the mount itself. The driver reads
  the pulses the mount received.
- ``simulator``: reads the pulses a simulated mount received.

The app runs no guide loop of its own. A guiding driver only reads what
the guider measured since the last call (`read_samples`).
"""

import abc

from pydantic import BaseModel, ConfigDict, Field

from wayfindinglib.drivers.interfaces.base_protocol_driver import ProtocolDriver
from wayfindinglib.models.session.telemetry import GuidingSample, GuidingSampleSource

__all__ = ["GuidingDriver", "GuidingReading"]


class GuidingReading(BaseModel):
    """The guide samples a driver read, and where they came from."""

    model_config = ConfigDict(populate_by_name=True)

    samples: list[GuidingSample] = Field(default_factory=list, description="New samples, oldest first.")
    source: GuidingSampleSource | None = Field(
        default=None, description="Where the samples came from, or `None` when there are none."
    )


class GuidingDriver(ProtocolDriver):
    """Abstract base for guiding drivers."""

    @abc.abstractmethod
    async def read_samples(self) -> GuidingReading:
        """Return what another guider measured since the last call.

        Returns
        -------
        reading : `GuidingReading`
            The new samples and their source. Empty when nothing new
            arrived.
        """
