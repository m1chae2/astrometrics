"""Data structures for what the processing pipelines take and report back.

`ProcessingPipelines` holds one object per pipeline: stacking, enhancement
(the preview picture), astrometry, photometry, spectroscopy and the asteroid
search. A caller reads named fields of these structures instead of guessing
at the keys of a dictionary.

- `RunResult` is what every pipeline's ``run`` returns: the job that did the
  run, whether it ran or was skipped and why, and the stack it worked on.
  The products are read from their owners, such as ``result.stack.quality``.
- `EnhancementSettings` holds the picture choices for one enhancement run.
- `StackWeightPrediction` says how the stacker would weight a set of frames:
  the mode, each frame's exposure group and each frame's weight.
- `StackPrediction` says what a stack would do with its frames: which it
  would set aside and why, and which darks, flats and bias each exposure
  group would use. It is made without stacking anything.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.job_queries import JobSummary
from astrometricslib.models.quality.gate_result import GateResult
from astrometricslib.models.target import StackConfigurationResult

__all__ = [
    "BrightObjectChoice",
    "BrightObjectChoices",
    "EnhancementSettings",
    "PredictedCalibration",
    "PredictedFrame",
    "PredictedGroup",
    "RunResult",
    "StackPrediction",
    "StackWeightPrediction",
]


class RunResult(BaseModel):
    """What one pipeline ``run`` did. Every run has saved its own results.

    Attributes
    ----------
    job : `JobSummary`
        The job that did the run. A run made inside a larger job gives that
        job.
    outcome : {"ran", "skipped"}
        Whether the run did its work. A run that fails raises an error
        instead.
    stack : `StackConfigurationResult` or `None`
        The entry of ``target.stacks`` the run made or worked on. `None`
        when the image named is not a stack in the library.
    reason : `str`
        Why the run was skipped. Empty when it ran.
    notes : `list` [`str`]
        Short remarks for the user.
    """

    model_config = ConfigDict(frozen=True)

    job: JobSummary
    outcome: Literal["ran", "skipped"]
    stack: StackConfigurationResult | None = None
    reason: str = ""
    notes: list[str] = Field(default_factory=list)


class BrightObjectChoice(BaseModel):
    """One nebula or galaxy SIMBAD lists inside a stack's field.

    The cluster-nebula preview step reads these to find a nebula in a
    cluster's field.
    """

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


class BrightObjectChoices(BaseModel):
    """The nebulae and galaxies SIMBAD lists inside a target's stack.

    ``objects`` is empty when the list could not be made, and ``message``
    then says why in plain words. A list made from SIMBAD's stored answers
    has ``from_cache`` set.
    """

    target_id: str
    objects: list[BrightObjectChoice] = Field(default_factory=list)
    # Why there are no objects (no plate solution, no stack, SIMBAD not
    # reached), or None when the list was made.
    message: str | None = None
    from_cache: bool = False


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
    starnet : `bool`
        Stretch the stars and the rest of the picture on their own, using
        StarNet through Siril. It adds about 35 to 55 seconds. The star
        toning is not used with it, and a failed StarNet run gives the
        normal picture. Off by default.
    star_strength : `float` or `None`
        With ``starnet``, how much of the stars layer is blended, from 0 to
        1. Left out, 0.8.
    star_stretch : `float` or `None`
        With ``starnet``, the arcsinh strength of the stars' own stretch,
        from 1 to 100000. Larger values lift fainter stars. Left out, 1000.
    """

    model_config = ConfigDict(frozen=True)

    denoise: bool | None = None
    denoise_strength: float | None = None
    star_toning: bool | None = None
    starnet: bool = False
    star_strength: float | None = None
    star_stretch: float | None = None


class StackWeightPrediction(BaseModel):
    """How the stacker would weight a set of frames."""

    # The weighting mode: "equal", "noise", "wfwhm" (star width), "group" (the
    # frames fall in more than one exposure group), or the configured mode's
    # own text for a mode the forecast does not know.
    mode: str
    # For each frame, the length of the exposure group it would land in, in
    # seconds. Every entry is None when the frames stay in one group because
    # a length cannot be read or no length has enough frames. A frame that is
    # left out (see `left_out_reasons`) shows its own length.
    folded_exposure_lengths: list[float | None] = Field(default_factory=list)
    # For each frame, None when the stacker would stack it, or a plain
    # sentence when it would leave the frame out because its exposure length
    # has too few frames and no group within the fold ratio limit. Empty when
    # the prediction was made without this check. A frame left out has weight
    # 0 in `weights`.
    left_out_reasons: list[str | None] = Field(default_factory=list)
    # For each frame, the weight it would carry (the star-width weights have
    # mean 1; the others are not scaled). None when they are unknown.
    weights: list[float] | None = None
    # Why the weights are unknown. Empty when they are known.
    reasons: list[str] = Field(default_factory=list)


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


class StackPrediction(BaseModel):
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
    # False when only the frame choice was made (``checks=False``): nothing
    # below was looked at, so no frame is set aside or flagged.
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
    note: str = "Nothing was stacked, moved, stored or saved."
