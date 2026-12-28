"""Purpose: What the calibration calls return.

Description: `CalibrationSet` is one row of `calibration.query`: the dark, bias
or flat frames of one setting, how many there are and how good they are.
`CalibrationFrame` is one file of such a set, as `calibration.frames.query`
gives it. `FrameConcern` names a file a check found fault with.
`CalibrationMatch` is one group of `calibration.match`: light frames of one
setting, with the darks, biases and flats the stacker would use for them.

`FlatSetAssessment` holds what was measured on one set of flats. It is stored
in the calibration index, so a set is not measured again each time someone
asks about it.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.stellar_source import CalibrationGroupMatch
from astrometricslib.models.target import FrameCapture, FrameExclusion
from astrometricslib.utilities.iso_text import SettingNumber

__all__ = [
    "CalibrationFrame",
    "CalibrationMatch",
    "CalibrationSet",
    "FlatSetAssessment",
    "FrameConcern",
]


class FrameConcern(BaseModel):
    """One calibration frame that a check found fault with.

    Attributes
    ----------
    path : `str`
        The frame's file path.
    reason : `str`
        One plain sentence saying what is wrong with this frame.
    """

    model_config = ConfigDict(frozen=True)

    path: str
    reason: str


class CalibrationSet(BaseModel):
    """The dark, bias or flat frames of one setting, and how good they are.

    The stacker builds one master frame from a set. The checks are
    `GateResult` records, the same shape the stack's gates use, so a check
    that did not run (``not_checked``) is never mistaken for one that passed.
    The set is judged when it is asked for, from the stored numbers and the
    current limits.

    Attributes
    ----------
    kind : `str`
        ``"dark"``, ``"bias"`` or ``"flat"``.
    camera : `str`
        The camera name the frames are filed under.
    telescope : `str` or `None`
        A flat's telescope.
    filter : `FilterType` or `None`
        A flat's filter.
    gain, offset, binning : `int` or `None`
        The camera settings. The gain is the ISO of a DSLR. A value that is
        not a whole number, or a binning that differs by axis, is `None`.
    exposure_s : `float` or `None`
        A dark's exposure.
    sensor_temperature_c : `float` or `None`
        A dark's temperature, rounded to the step the library files darks by.
    frame_count : `int`
        The files in the set.
    status : `str`
        ``"good"`` (every check that ran passed), ``"warning"`` (one failed)
        or ``"not_checked"`` (the set is not measured yet).
    reason : `str`
        One plain sentence: the first problem, or that none was found, or why
        nothing was checked.
    unique_frame_count : `int`
        The files with different pixels. Files not measured yet count as
        unique.
    measured_frame_count : `int`
        The darks or biases whose numbers are stored. Flats are measured as
        one set, so this is every file of a measured flat set, or 0.
    checks : `list` [`GateResult`]
        One record per check.
    frames_of_concern : `list` [`FrameConcern`]
        The frames a check singled out, at most 25.
    measurements : `dict` [`str`, `float` or `None`]
        The numbers behind the checks, such as the mean level.
    smoothing_sigma_pixels : `float` or `None`
        For a flat set, the blur the stacker would apply to its master.
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["dark", "bias", "flat"]
    camera: str
    telescope: str | None = None
    filter: FilterType | None = None
    gain: SettingNumber = None
    offset: SettingNumber = None
    binning: int | None = None
    exposure_s: float | None = None
    sensor_temperature_c: float | None = None
    frame_count: int = Field(ge=0)
    status: Literal["good", "warning", "not_checked"]
    reason: str
    unique_frame_count: int = Field(ge=0)
    measured_frame_count: int = Field(default=0, ge=0)
    checks: list[GateResult] = Field(default_factory=list)
    frames_of_concern: list[FrameConcern] = Field(default_factory=list)
    measurements: dict[str, float | None] = Field(default_factory=dict)
    smoothing_sigma_pixels: float | None = None


class CalibrationFrame(BaseModel):
    """One dark, bias or flat file of the library.

    Attributes
    ----------
    path : `str`
        The file.
    kind : `str`
        ``"dark"``, ``"bias"`` or ``"flat"``.
    capture : `FrameCapture`
        The settings the library files the frame under: the camera, gain,
        offset and binning, a dark's exposure and temperature (rounded to the
        step darks are filed by) and a flat's filter. The other fields, such
        as the start time, are `None`; the file's header has them.
    exclusion : `FrameExclusion` or `None`
        Why the stacker leaves the frame out, or `None` when it uses it. The
        file of an excluded calibration frame stays where it is.
    """

    model_config = ConfigDict(frozen=True)

    path: str
    kind: Literal["dark", "bias", "flat"]
    capture: FrameCapture
    exclusion: FrameExclusion | None = None

    @property
    def status(self) -> str:
        """Whether the frame may be used: ``"included"`` or ``"excluded"``.

        This is worked out from ``exclusion`` every time and is not saved.
        """
        return "included" if self.exclusion is None else "excluded"


class CalibrationMatch(BaseModel):
    """One group of light frames and the calibration the stacker would use.

    The frames of a group share a camera, optic, filter, gain, offset and
    exposure. The dark, bias and flat matches come from the selection the
    stacking stage itself runs, so a match here is a match when stacking.

    Attributes
    ----------
    camera : `str`
        The camera name of the frames.
    focal_length_mm : `int` or `None`
        The optic's focal length in whole millimeters, or `None` when the
        frames do not record it.
    filter_name : `str`
        The filter, such as ``"L"``; ``"None"`` when the frames have none.
    gain : `int` or `None`
        The gain setting (or ISO) the frames record, or `None` when it is
        not known.
    offset : `int` or `None`
        The camera offset the frames record, or 0 when they record none.
    binning : `str` or `None`
        The binning the stacker matches the calibration with.
    exposure_s : `float`
        The exposure of one frame, in seconds. 0 when it is not known.
    frame_count : `int`
        How many light frames are in the group.
    dark, bias, flat : `CalibrationGroupMatch`
        What the stacker would use of each kind: the frame count, the
        files, the settings it fell back to and why nothing matched.
    """

    model_config = ConfigDict(frozen=True)

    camera: str
    focal_length_mm: int | None = None
    filter_name: str
    gain: SettingNumber
    offset: SettingNumber
    binning: str | None = None
    exposure_s: float
    frame_count: int = Field(ge=0)
    dark: CalibrationGroupMatch
    bias: CalibrationGroupMatch
    flat: CalibrationGroupMatch


class FlatSetAssessment(BaseModel):
    """How good one set of flats is.

    A set is every flat taken at the same gain and camera offset. Flats at
    other settings cannot calibrate these lights, so they are a different
    set.
    """

    model_config = ConfigDict(populate_by_name=True)

    # Where the set is filed in the calibration library.
    telescope: str
    camera: str
    filter: str
    # The gain (or ISO) setting, and the camera offset.
    gain: SettingNumber
    offset: float
    # The binning the flats were taken at, such as "2x2" ("1x1" for none).
    # Flats at another binning cannot calibrate these lights.
    binning: str | None = None
    # How many flat frames are in the set.
    frame_count: int = Field(alias="frameCount")
    # Mean brightness of a flat as a fraction of full scale (0 to 1). The
    # assessment flags a set below `MINIMUM_FLAT_LEVEL_FRACTION` or above
    # `MAXIMUM_FLAT_LEVEL_FRACTION` (in `flat_calibration.py`). `None` if no
    # frame was readable.
    level_fraction: float | None = Field(default=None, alias="levelFraction")
    # Expected noise of the master flat, as a fraction of its brightness.
    # Above `MAXIMUM_FLAT_NOISE_FRACTION` the stacker smooths the master
    # flat. `None` if unmeasured.
    noise_fraction: float | None = Field(default=None, alias="noiseFraction")
    # Width, in pixels, of the Gaussian blur the stacker would apply to the
    # master flat to bring its noise under the limit. `None` if none is needed.
    smoothing_sigma_pixels: float | None = Field(default=None, alias="smoothingSigmaPixels")
    # True when no problem was found: the set is bright enough, not
    # saturated and quiet enough to use as it is.
    passes: bool
    # One plain sentence for each problem found. Empty when `passes` is true.
    issues: list[str] = Field(default_factory=list)
