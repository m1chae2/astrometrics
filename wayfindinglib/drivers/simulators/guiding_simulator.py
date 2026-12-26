"""Purpose: The ``simulator`` guiding driver, for a simulated mount.

Description: It reads other guiders' samples as the ``internal`` driver
does: the guide pulses the mount (or the INDI simulator) received.
"""

from wayfindinglib.drivers.interfaces.guiding_driver import GuidingDriver, GuidingReading

__all__ = ["SimulatedGuidingDriver"]


class SimulatedGuidingDriver(GuidingDriver):
    """A guider whose pulses a simulated mount received."""

    def __init__(self, fallback: GuidingDriver) -> None:
        """Keep the reader of the mount's pulses.

        Parameters
        ----------
        fallback : `GuidingDriver`
            Reads the guide pulses the mount received.
        """
        self._fallback = fallback

    @property
    def protocol_name(self) -> str:
        """Registry key for this driver."""
        return "simulator"

    @property
    def display_name(self) -> str:
        """Human-readable label for this driver."""
        return "Guiding simulator"

    async def connect(self) -> bool:
        """Do nothing; there is no device.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        return True

    async def disconnect(self) -> bool:
        """Do nothing; there is no device.

        Returns
        -------
        success : `bool`
            Always `True`.
        """
        return True

    async def is_connected(self) -> bool:
        """Report that the simulator is always available.

        Returns
        -------
        connected : `bool`
            Always `True`.
        """
        return True

    async def read_samples(self) -> GuidingReading:
        """Return the guide pulses the mount received, as samples.

        Returns
        -------
        reading : `GuidingReading`
            The fallback driver's reading.
        """
        return await self._fallback.read_samples()
