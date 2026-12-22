"""Data structures that describe frames the stacking pipeline set aside.

Before a stack, the pipeline moves light frames with clouds or trailed
stars into an `_excluded` folder next to them. These structures describe
those frames, so a person or a tool can see what was moved and why:
`SetAsideFrame` describes one frame, moved or about to be moved.

A frame that lies in an `_excluded` folder is a `FrameRecord` with an
``exclusion`` (see `TargetFrames.query` with ``status="excluded"``).
"""

from pydantic import BaseModel, ConfigDict, Field


class SetAsideFrame(BaseModel):
    """One light frame the set-aside step moved, or would move.

    The numbers are the measurements the decision rests on. They come from
    the same check that runs during an observing session.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The frame's file name.
    file: str
    # Where the frame lies (or lay) in the target's folder.
    original_path: str = Field(alias="originalPath")
    # "clouded" (far fewer stars than usual and a brighter sky), "trailed",
    # "out_of_focus" (stars much wider than the target's usual) or "off_field".
    # "trailed" also covers a frame with far fewer stars than usual under a
    # normal sky, so it means "stars smeared, or far fewer than usual". The
    # stored text of ``reason`` tells which. The name is kept because it is
    # stored in the quality rows and in each folder's ``excluded_frames.json``.
    # "by_hand" is a frame a person excluded; it has no measurements here.
    kind: str
    # One sentence saying what was measured.
    reason: str
    # Bright regions found in this frame, and the typical count of its batch.
    star_count: int | None = Field(default=None, alias="starCount")
    typical_star_count: float | None = Field(default=None, alias="typicalStarCount")
    # Median star roundness of this frame, from 0 to 1 (1 is round). `None`
    # if no stars were round enough to measure.
    roundness: float | None = None
    # Median pixel value of this frame, in camera counts (ADU).
    sky_median_adu: float | None = Field(default=None, alias="skyMedianAdu")
    # When the frame was moved (UTC, ISO 8601). `None` before it is moved.
    moved_at: str | None = Field(default=None, alias="movedAt")
    # The `_excluded` folder the frame is in now. `None` before it is moved.
    folder: str | None = None
