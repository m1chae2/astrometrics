"""Purpose: Build frame records for tests from a flat list of values.

Description: A frame record keeps its values in groups (``capture``,
``pointing``, ``quality``). A test that needs three values of three groups
should not have to spell the groups out, so `make_frame` puts each value where
it belongs. The tests of both libraries and of the app use it.
"""

from typing import Any

from astrometricslib.models.target import FrameCapture, FramePointing, FrameQuality, FrameRecord

__all__ = ["make_frame"]


def make_frame(path: str = "/frames/a.fits", **values: Any) -> FrameRecord:
    """Build a frame record from values named without their group.

    Parameters
    ----------
    path : `str`, optional
        The frame's file.
    **values : `Any`
        Fields of the record or of one of its groups, and private values with
        their underscore, for example ``gain=100`` or ``_file_size=7``.

    Returns
    -------
    frame : `FrameRecord`
        The record. A name that no group has is refused by the record.
    """
    groups: dict[str, dict[str, Any]] = {"capture": {}, "pointing": {}, "quality": {}}
    fields = {"capture": FrameCapture, "pointing": FramePointing, "quality": FrameQuality}
    own: dict[str, Any] = {}
    private = {name: value for name, value in values.items() if name.startswith("_")}
    for name, value in values.items():
        if name in private:
            continue
        group = next((key for key, model in fields.items() if name in model.model_fields), None)
        (own if group is None else groups[group])[name] = value
    frame = FrameRecord.model_validate({"path": path, **own, **groups})
    for name, value in private.items():
        setattr(frame if name in frame.__private_attributes__ else frame.quality, name, value)
    return frame
