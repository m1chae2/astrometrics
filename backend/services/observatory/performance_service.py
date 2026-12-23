"""Purpose: Serve how the equipment did on past nights, and its limits.

Description: The app's night pickers, the guiding summary of a night, the
alignments on the sky map and the tracking risk map all read
``wayfinder.observatory.performance``. This service gives each read its own
method, so each RPC reply has one type.

A list of nights leaves out the measured points of each alignment, because a
night can have ten thousand of them and a list only names the nights. The
library's records are shared by every reader, so they are copied here and
never changed.
"""

from typing import Any

from astrometricslib.arguments import check_limit

MAXIMUM_NIGHTS = 50
"""Most nights one list holds."""


class PerformanceService:
    """Read how the equipment did from the wayfinding library."""

    def __init__(self, observatory_api: Any) -> None:
        """Keep the part of the library that does the work.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`.
        """
        self._performance = observatory_api.performance

    def query(self, limit: int = 10) -> Any:
        """List the newest nights, without the points of their alignments.

        Parameters
        ----------
        limit : `int`, optional
            The most nights to return.

        Returns
        -------
        nights : `list` [`NightPerformance`]
            The nights, newest first.
        """
        check_limit(limit, 1, MAXIMUM_NIGHTS, allow_none=False)
        return [
            night.model_copy(
                update={
                    "alignments": [
                        alignment.model_copy(update={"time_series": []}) for alignment in night.alignments
                    ]
                }
            )
            for night in self._performance.query(limit=limit)
        ]

    def get(self, night: str) -> Any:
        """Read one night.

        Parameters
        ----------
        night : `str`
            The local date on which the night began.

        Returns
        -------
        performance : `NightPerformance` or `None`
            The night, or `None` when nothing is recorded for it.
        """
        return self._performance.get(night)

    def query_newest_alignments(self) -> Any:
        """Read the newest alignment of each target, from every night.

        Returns
        -------
        alignments : `list` [`Alignment`]
            One for each target, the newest first. Its ``id`` starts with its
            night, because two nights may use the same id.
        """
        newest: dict[str, Any] = {}
        for night in self._performance.query():
            for alignment in night.alignments:
                name = alignment.target_name.replace("_", " ").casefold()
                if name not in newest:
                    newest[name] = alignment.model_copy(update={"id": f"{night.night}/{alignment.id}"})
        return list(newest.values())

    def get_limits(self) -> Any:
        """Read what the equipment normally manages.

        Returns
        -------
        limits : `EquipmentLimits` or `None`
            The limits with the tracking risk map, or `None` when no telescope
            and camera are chosen.
        """
        return self._performance.get_limits()
