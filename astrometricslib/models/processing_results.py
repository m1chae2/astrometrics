"""Data structures for what the processing pipelines take and report back.

`ProcessingPipelines` holds one object per pipeline: stacking, enhancement
(the preview picture), astrometry, photometry, spectroscopy and the asteroid
search. A caller reads named fields of these structures instead of guessing
at the keys of a dictionary.

- `RunResult` is what every pipeline's ``run`` returns: the job that did the
  run, whether it ran or was skipped and why, and the stack it worked on.
  The products are read from their owners, such as ``result.stack.quality``,
  and the measured stars from ``result.stars``.
- `EnhancementSettings` holds the picture choices for one enhancement run.
- `FrameCheck` says what a stack would do with its frames: which it
  would set aside and why, and which darks, flats and bias each exposure
  group would use. It is made without stacking anything.
- `PlannedExposures` describes exposures not taken yet, and `StackForecast`
  says what they would do for a stack.
"""

from collections.abc import Callable
from typing import Any, ClassVar, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.job_queries import JobSummary
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Stack

__all__ = [
    "BrightObjectChoice",
    "EnhancementSettings",
    "FrameCheck",
    "PlannedExposures",
    "PredictedCalibration",
    "PredictedFrame",
    "PredictedGroup",
    "RunResult",
    "StackForecast",
]


class RunPlace(BaseModel):
    """Which library a run saved its results in, and which stars."""

    model_config = ConfigDict(frozen=True)

    star_ids: list[str] = Field(default_factory=list)
    library_folder: str = ""
    stacks_folder: str = ""


class RunResult(BaseModel):
    """What one pipeline ``run`` did.

    A run has saved its own results in the library, unless it was made with
    ``save=False``. The stack is then a copy in a temporary folder.

    Attributes
    ----------
    job : `JobSummary`
        The job that did the run. A run made inside a larger job gives that
        job.
    outcome : {"ran", "skipped"}
        Whether the run did its work. A run that fails raises an error
        instead.
    stack : `Stack` or `None`
        The entry of ``target.stacks`` the run made or worked on. With
        ``save=False`` it is not one of the library's. `None`
        when the image named is not a stack in the library.
    reason : `str`
        Why the run was skipped. Empty when it ran.
    notes : `list` [`str`]
        Short remarks for the user. With ``save=False`` they include the
        checks that failed.
    stars : `list` [`StellarObject`]
        The stars the run measured and saved, with their light curves and
        spectra. Empty for a pipeline that measures no stars, and for a run
        that was skipped. They are read when first asked for. After a run
        with ``save=False`` they can be read until the program that made the
        run ends.
    """

    model_config = ConfigDict(frozen=True)

    job: JobSummary
    outcome: Literal["ran", "skipped"]
    stack: Stack | None = None
    reason: str = ""
    notes: list[str] = Field(default_factory=list)

    _read_stars: ClassVar[Callable[[RunPlace], list[StellarObject]] | None] = None
    _read_stack: ClassVar[Callable[[RunPlace, Stack], Stack] | None] = None
    """Read the stars and the stack from the library. The processing API sets
    both, because this layer holds records only and reads no files."""
    _place: RunPlace = PrivateAttr(default_factory=RunPlace)
    _stars: list[StellarObject] | None = PrivateAttr(default=None)

    @property
    def stars(self) -> list[StellarObject]:
        """The stars the run measured and saved, read when first asked for."""
        if self._stars is None:
            read = type(self)._read_stars
            self._stars = read(self._place) if self._place.star_ids and read is not None else []
        return self._stars

    @model_serializer(mode="wrap")
    def _write_with_place(self, write: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Write which stars there are, not their light curves and spectra.

        Returns
        -------
        data : `dict` [`str`, `~typing.Any`]
            The fields, and ``place`` with the ids and the library's folders.
        """
        return {**write(self), "place": self._place.model_dump()}

    @model_validator(mode="wrap")
    @classmethod
    def _read_with_place(cls, data: Any, read: ModelWrapValidatorHandler[Self]) -> Self:
        """Read a written result back, with its stack and stars.

        Returns
        -------
        result : `RunResult`
            The result.
        """
        if not isinstance(data, dict) or "place" not in data:
            return read(data)
        result = read({name: value for name, value in data.items() if name != "place"})
        place = RunPlace.model_validate(data["place"])
        # What a stack shows is worked out from the library's records.
        if result.stack is not None and cls._read_stack is not None:
            result = result.model_copy(update={"stack": cls._read_stack(place, result.stack)})
        result._place = place
        return result


class BrightObjectChoice(BaseModel):
    """One nebula or galaxy the catalogs list inside a stack's field."""

    # SIMBAD's main name for the object.
    simbad_id: str
    # SIMBAD's main type code (such as "HII" or "G").
    object_type: str
    # The broad kind the type maps to: "nebula" or "galaxy".
    category: str
    ra_deg: float
    dec_deg: float
    # SIMBAD's major axis in arcminutes, or None when it lists none.
    major_axis_arcmin: float | None = None


class EnhancementSettings(BaseModel):
    """Picture choices for one enhancement run that replace the settings.

    Each field left as `None` uses the configured value. The values apply to
    the run they are given to and are never written to the configuration.

    Attributes
    ----------
    denoise : `bool` or `None`
        `False` skips Cosmic Clarity. `True` runs it even if the settings
        have it switched off.
    denoise_strength : `float` or `None`
        Cosmic Clarity's denoise strength, from 0 to 1.
    star_toning : `bool` or `None`
        Turn the star toning on or off.
    sharpen : `bool` or `None`
        Turn the sharpening of bright parts on or off. A star, a planet, a
        comet, a globular cluster and a target of an unknown kind are never
        sharpened.
    """

    model_config = ConfigDict(frozen=True)

    denoise: bool | None = None
    denoise_strength: float | None = None
    star_toning: bool | None = None
    sharpen: bool | None = None


class PredictedFrame(BaseModel):
    """One frame a stack would set aside, or keep with a warning."""

    path: str
    # The file name, for a list.
    file: str
    # Why, in one sentence with the frame's value and the limit.
    reason: str
    # "clouded", "trailed", "out_of_focus" or "off_field" (the set-aside
    # step), "uneven_sky" (kept with a warning), "minority_gain",
    # "already_set_aside",
    # "background_split" or "exposure_not_foldable" (its exposure length has
    # too few frames and no group within the fold ratio limit).
    kind: str


class PredictedCalibration(BaseModel):
    """The calibration frames of one kind that an exposure group would use."""

    # "dark", "bias", "flat" or "flat_bias" (the bias made for the flats).
    kind: str
    # How many frames the library would use. Zero when none fits.
    frame_count: int
    # The distinct folders the frames lie in, so a person can see which set
    # of the library was chosen (for example
    # ``darks/ZWO ASI 533MM Pro/0.0/30.0``).
    folders: list[str] = Field(default_factory=list)
    # The gain and offset of the chosen frames, such as "gain 100, offset 10".
    # Empty when the library does not say.
    settings: str = ""
    # Mismatches the library worked around (the frames are still used), such
    # as a dark of another temperature or flats of another offset.
    flags: list[str] = Field(default_factory=list)
    # Mismatches that stop the frames from being used (a binning mismatch).
    blocking_flags: list[str] = Field(default_factory=list)


class PredictedGroup(BaseModel):
    """One exposure group of a stack and the calibration it would get."""

    exposure_s: float
    # The observing night, for a spectral group split by night; else None.
    night: str | None = None
    frames_kept: int
    first_file: str
    last_file: str
    filter_name: str
    gain: str
    offset: str
    binning: str
    temperature_c: float | None = None
    dark: PredictedCalibration
    bias: PredictedCalibration
    flat: PredictedCalibration
    # Only when the flats need a bias of their own; else None.
    flat_bias: PredictedCalibration | None = None
    # Every flag and note of this group's calibration in one list.
    warnings: list[str] = Field(default_factory=list)


class PlannedExposures(BaseModel):
    """Exposures not taken yet, to forecast what they would do for a stack.

    Attributes
    ----------
    count : `int`
        How many exposures.
    exposure_s : `float`
        The length of one, in seconds.
    sky_rate_e_per_s_per_px : `float` or `None`
        How bright the sky will be, in electrons per second per pixel. `None`
        gives them the sky of the frames in the stack.
    configuration_id : `str` or `None`
        The equipment setup they are taken with. `None` takes the setup of
        the stack with the most exposure.
    filter : `FilterType` or `None`
        The filter they are taken through. `None` takes the filter of that
        stack.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    count: int = Field(ge=1)
    exposure_s: float = Field(gt=0.0)
    sky_rate_e_per_s_per_px: float | None = Field(default=None, gt=0.0)
    configuration_id: str | None = None
    filter: FilterType | None = None


class StackForecast(BaseModel):
    """What planned exposures would do for the stack they go into."""

    model_config = ConfigDict(frozen=True)

    # The total exposure afterwards, in seconds.
    exposure_s: float
    # The noise afterwards over the noise now. 0.83 is 17% less.
    noise_ratio: float
    # The noise afterwards, as in the stack's `quality`.
    noise_fraction: float | None = None
    # The faintest star afterwards, in magnitudes.
    limiting_magnitude: float | None = None
    # Whether one more hour, after these exposures, still makes faint stars at
    # least 5% clearer. False is certain. None when the part of the noise that
    # stays is not known and the hour would help without it.
    more_time_helps: bool | None = None
    # What was assumed, one sentence each.
    notes: list[str] = Field(default_factory=list)


class NoiseCurvePoint(BaseModel):
    """How clear faint stars are in a stack of some of the frames.

    Attributes
    ----------
    frame_count : `int`
        How many frames the stack holds.
    exposure_s : `float`
        Their total exposure, in seconds.
    relative_signal_to_noise : `float`
        The signal-to-noise ratio of a faint star over its ratio in the first
        point of the curve, which is 1.
    relative_signal_to_noise_err : `float` or `None`
        Its error (one standard deviation). `None` for the first point, which
        is 1 by definition. It covers which stars and which circles of empty
        sky were measured, and not which frames happen to be in the smallest
        stacks. The errors of two points are not independent.
    """

    model_config = ConfigDict(frozen=True)

    frame_count: int
    exposure_s: float
    relative_signal_to_noise: float
    relative_signal_to_noise_err: float | None = None


class NoiseCurve(BaseModel):
    """How much clearer faint stars get as frames are added to a stack.

    With only random noise, twice the frames make them 41% clearer.

    Attributes
    ----------
    points : `list` [`NoiseCurvePoint`]
        The curve, fewest frames first. Each point has twice the frames of
        the one before, and the last has all of them.
    last_doubling_gain : `float` or `None`
        How much clearer faint stars became over the last doubling: 0.31 is
        31%.
    last_doubling_gain_err : `float` or `None`
        Its error (one standard deviation).
    notes : `list` [`str`]
        What was left out or fits only roughly, one sentence each.
    """

    model_config = ConfigDict(frozen=True)

    points: list[NoiseCurvePoint]
    last_doubling_gain: float | None = None
    last_doubling_gain_err: float | None = None
    notes: list[str] = Field(default_factory=list)


class FrameCheck(BaseModel):
    """What a stack would do with its frames, made without stacking.

    The frame checks and the calibration choice are the ones the stack runs
    (`frame_screening.screen_frames` and `batch_calibration`), so the answer
    and the stack cannot disagree. Nothing is stacked, moved, stored or saved.
    """

    target_id: str
    kind: Literal["imaging", "spectral"]
    camera: str | None = None
    frames_selected: int
    frames_kept: int
    # The file names of the first and last chosen frame ("" when none).
    first_file: str = ""
    last_file: str = ""
    # False when only the frame choice or the forecast was made: no frame was
    # looked at, so none is set aside or flagged.
    checks_run: bool = True
    set_aside: list[PredictedFrame] = Field(default_factory=list)
    flagged: list[PredictedFrame] = Field(default_factory=list)
    groups: list[PredictedGroup] = Field(default_factory=list)
    # Checks that failed, were not run, or have a note: one sentence each.
    warnings: list[str] = Field(default_factory=list)
    # What each frame check found, in the order they ran.
    gates: list[GateResult] = Field(default_factory=list)
    # Frames the set-aside check could not read. They stay in the stack.
    unreadable: list[str] = Field(default_factory=list)
    # True when no frame is left, so a stack would fail.
    nothing_left: bool = False
    # What the planned exposures would do. None when none were given, or when
    # there is no stack to add them to.
    forecast: StackForecast | None = None
    note: str = "Nothing was stacked, moved, stored or saved."
