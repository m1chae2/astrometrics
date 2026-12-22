"""Purpose: Unit tests for deleting frames through the image service.

Description: The app names frames by their paths. The service finds the
target's frame records with those paths, used or set aside, and hands them to
the library's ``targets.frames.delete`` with the token the app sent.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from astrometricslib import FrameRecord
from backend.services.data.image_service import ImageService


def test_the_frames_are_listed_then_deleted_with_the_token() -> None:
    """Each call finds the records again and passes the token on."""
    used = [FrameRecord(path="/f/a.fits"), FrameRecord(path="/f/b.fits")]
    excluded = [FrameRecord(path="/f/_excluded/c.fits")]
    calls: list[tuple[list[str], str | None]] = []

    def delete(frames: list[FrameRecord], *, token: str | None = None) -> SimpleNamespace:
        """Answer as the library does.

        Returns
        -------
        result : `types.SimpleNamespace`
            The list first, and the delete with its token.
        """
        calls.append(([frame.path for frame in frames], token))
        items = [SimpleNamespace(kind="frame", name=frame.path) for frame in frames]
        outcome = "deleted" if token else "needs_token"
        return SimpleNamespace(outcome=outcome, items=items, token=None if token else "t1", failed=[])

    def query(_target: Any, status: str = "included") -> list[FrameRecord]:
        """Give the frames of one status.

        Returns
        -------
        frames : `list` [`FrameRecord`]
            The frames.
        """
        return used if status == "included" else excluded

    target_service = MagicMock()
    target_service.astrometrics.targets.frames = SimpleNamespace(query=query, delete=delete)
    service = ImageService(target_service)
    paths = ["/f/b.fits", "/f/_excluded/c.fits", "/f/gone.fits"]

    listed = service.delete_images(paths, "M 13")
    assert (listed.deleted, listed.files) == (False, paths[:2])
    assert service.delete_images(paths, "M 13", token=listed.token).deleted
    assert calls == [(paths[:2], None), (paths[:2], "t1")]
