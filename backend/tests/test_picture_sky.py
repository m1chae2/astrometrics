"""Purpose: Test finding where in the sky good pictures were taken.

Description: The library is a stand-in that holds real `Target` and
`FrameRecord` objects, so the fields read are the library's own. The reads run
at once instead of in a thread, and the test sets the clock.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from astrometricslib import FrameRecord, Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import StorageError
from backend.services.observatory.picture_sky import READ_EVERY_S, PictureSky

TAKEN = datetime(2026, 12, 30, 3, 0, tzinfo=UTC)
NIGHT = observing_night_id(TAKEN.timestamp())


def _frame(name: str, azimuth: float | None, height: float | None, verdict: str | None = None) -> FrameRecord:
    """Make a frame record.

    Returns
    -------
    frame : `FrameRecord`
        Taken at `TAKEN`.
    """
    return FrameRecord(
        path=f"/frames/{name}.fits",
        capture={"started_at": TAKEN},
        pointing={"azimuth_deg": azimuth, "altitude_deg": height},
        quality={"verdict": verdict},
    )


class _Library:
    """A stand-in for the library's targets."""

    def __init__(self, frames: list[FrameRecord]) -> None:
        """Hold one target with these frames."""
        self.frames = frames
        self.version = 1
        self.reads = 0
        self.is_broken = False
        self.targets = SimpleNamespace(get_record_versions=self._versions, query=self._query)

    def _versions(self) -> Any:
        """Give the record versions, as the library does.

        Returns
        -------
        versions : `types.SimpleNamespace`
            With one target.

        Raises
        ------
        StorageError
            When the test broke the library.
        """
        if self.is_broken:
            raise StorageError("The library cannot be read.")
        return SimpleNamespace(versions={"M 1": str(self.version)})

    def _query(self) -> list[Target]:
        """Give the targets.

        Returns
        -------
        targets : `list` [`Target`]
            The one target.
        """
        self.reads += 1
        return [Target(id="M 1", frames=self.frames)]


def _sky(library: _Library) -> tuple[PictureSky, list[int], list[float]]:
    """Make the reader, counting told changes, with a clock the test sets.

    Returns
    -------
    pictures, changes, now : `PictureSky`, `list` [`int`], `list` [`float`]
        The clock reads the one entry of ``now``.
    """
    changes: list[int] = []
    now = [0.0]
    pictures = PictureSky(
        library, on_change=lambda: changes.append(1), clock=lambda: now[0], start=lambda work: work()
    )
    return pictures, changes, now


def test_only_good_pictures_with_a_place_in_the_sky_count() -> None:
    """Clouded and trailed frames show nothing; no verdict counts as good."""
    library = _Library([
        _frame("good", 100.0, 50.0, "good"),
        _frame("unjudged", 110.123, 55.0),
        _frame("soft", 120.0, 60.0, "out_of_focus"),
        _frame("cloudy", 130.0, 50.0, "clouded"),
        _frame("streaked", 140.0, 50.0, "trailed"),
        _frame("nowhere", None, 50.0),
        _frame("down", 150.0, -5.0),
    ])
    pictures, changes, _ = _sky(library)
    assert pictures.pointings() == frozenset()

    pictures.refresh()

    assert pictures.pointings() == {(NIGHT, 100.0, 50.0), (NIGHT, 110.12, 55.0), (NIGHT, 120.0, 60.0)}
    assert changes == [1]


def test_the_frames_are_read_again_only_when_something_changed() -> None:
    """Not more than once a minute, and only for a new record version."""
    library = _Library([_frame("first", 100.0, 50.0)])
    pictures, changes, now = _sky(library)
    pictures.refresh()
    library.frames = [*library.frames, _frame("second", 200.0, 50.0)]
    library.version = 2

    pictures.refresh()
    assert library.reads == 1

    now[0] = READ_EVERY_S
    pictures.refresh()
    assert (library.reads, len(pictures.pointings()), changes) == (2, 2, [1, 1])

    now[0] = 2 * READ_EVERY_S
    pictures.refresh()
    assert (library.reads, changes) == (2, [1, 1])


def test_a_library_that_cannot_be_read_keeps_the_last_list() -> None:
    """It is tried again later, and no change is told."""
    library = _Library([_frame("first", 100.0, 50.0)])
    pictures, changes, now = _sky(library)
    pictures.refresh()
    library.is_broken = True
    now[0] = READ_EVERY_S

    pictures.refresh()

    assert (len(pictures.pointings()), changes) == (1, [1])
    library.is_broken, library.version, now[0] = False, 2, 2 * READ_EVERY_S
    pictures.refresh()
    assert library.reads == 2
