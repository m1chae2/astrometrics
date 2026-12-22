"""Data structures for tracking astronomical targets.

This module defines the pure data classes (like Target and FrameRecord)
used to store information about the objects being photographed.
These classes only hold data; the actual work (stacking, analysis)
happens elsewhere to keep the code organized and avoid import errors.
"""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.table import QTable
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.astropy_fields import AngleField, AstropyRecord, SkyCoordField
from astrometricslib.models.moving_object import AsteroidDetectionCandidate
from astrometricslib.models.quality.quality_summary import (
    AsteroidDetectionQualitySummary,
    AstrometryQualitySummary,
    PhotometryQualitySummary,
    SpectroscopyQualitySummary,
    StackQualitySummary,
)

if TYPE_CHECKING:
    from astrometricslib.utilities.stack_labels import FieldObject, FieldStar
    from astrometricslib.utilities.target_shape import TargetShape

# Declares this module's own public surface. Without it, sphinx-automodapi
# documents every imported name too, which is what produced the
# "stub file not found" warnings for re-exports and typing helpers.
__all__ = [
    "FitsHeaderEntry",
    "FrameCapture",
    "FrameExclusion",
    "FramePointing",
    "FrameQuality",
    "FrameRecord",
    "ImageCrop",
    "RenderedImage",
    "StretchParameters",
    "Target",
    "TargetCatalogValues",
    "TargetObjectType",
]


class _FramePart(BaseModel):
    """Base of a frame record and its groups of fields.

    A name that is not a field is refused, so a value given under an old or
    a wrong name is noticed instead of being lost.
    """

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel, extra="forbid")


class FrameCapture(_FramePart):
    """What the camera wrote in the frame's file: its settings and state.

    A value the file does not hold is `None`.
    """

    # When the exposure started, in UTC.
    started_at: datetime | None = None
    exposure_s: float | None = None
    # `FilterType.NONE` when there was no filter, or the file names none.
    filter: FilterType = FilterType.NONE
    # The camera's gain setting, or the ISO of a DSLR (a plain number, not
    # electrons per ADU).
    gain: int | None = None
    # The constant the camera adds to every pixel.
    offset: int | None = None
    binning: int | None = None
    camera: str | None = None
    # The focal length of the telescope. With the camera it says which
    # equipment took the frame: one target may be photographed with several
    # telescopes, and those pictures cannot be stacked together directly.
    focal_length_mm: float | None = None
    # How much sky each pixel covers.
    pixel_scale_arcsec: float | None = None
    sensor_temperature_c: float | None = None
    focuser_position: int | None = None
    focuser_temperature_c: float | None = None

    @field_validator("filter", mode="before")
    @classmethod
    def normalize_filter(cls, v: Any) -> Any:
        """Turn a filter name typed as text into the official FilterType.

        This runs automatically whenever a frame record is created, but
        other code also calls it directly to clean up a filter name it
        got from somewhere else -- see
        `astrometricslib.pipelines.stacking.stage` and
        `astrometricslib.pipelines.shared.frame_grouping`.

        Returns
        -------
        normalized : `Any`
            The matching `FilterType` if `v` is a name it recognizes,
            otherwise `v` unchanged.
        """
        if isinstance(v, str):
            mapping = {
                "LUMINANCE": FilterType.L,
                "RED": FilterType.R,
                "GREEN": FilterType.G,
                "BLUE": FilterType.B,
                "HA": FilterType.Ha,
                "OIII": FilterType.OIII,
                "SII": FilterType.SII,
                "SPEC": FilterType.SPEC,
                "SPECTROSCOPY": FilterType.SPEC,
                "NONE": FilterType.NONE,
            }
            norm = v.upper()
            return mapping.get(norm, v)
        return v

    @field_validator("started_at")
    @classmethod
    def _keep_the_start_in_utc(cls, moment: datetime | None) -> datetime | None:
        """Give the start time in UTC, whatever zone it was given in.

        Parameters
        ----------
        moment : `datetime.datetime` or `None`
            The time. One without a zone is taken as UTC, as in a FITS header.

        Returns
        -------
        moment : `datetime.datetime` or `None`
            The same moment in UTC.
        """
        if moment is None:
            return None
        return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)

    @property
    def _started_unix(self) -> float | None:
        """The start time in Unix seconds, for sorting and time arithmetic."""
        return None if self.started_at is None else self.started_at.timestamp()


class FramePointing(_FramePart):
    """Where the telescope pointed while the frame was taken.

    A value that is not known is `None`.
    """

    altitude_deg: float | None = None
    azimuth_deg: float | None = None
    # How much of Earth's atmosphere the starlight passed through.
    # 1.0 means straight overhead; higher numbers mean closer to the
    # horizon, where more air blurs and dims the picture.
    airmass: float | None = None
    # The side of the mount the telescope was on, "EAST" or "WEST". It has to
    # flip to the other side partway through the night, which can shift the
    # picture.
    pier_side: str | None = None


class FrameExclusion(_FramePart):
    """Why a frame is left out of the target's frames.

    The file is never deleted: it lies in an ``_excluded`` folder.
    """

    # "clouded", "trailed", "out_of_focus" or "off_field" when the stacker
    # moved it (see `SetAsideFrame.kind`), "by_hand" when a person did
    # (`TargetFrames.exclude`), or `None` when nothing records it.
    kind: str | None = None
    # One sentence saying what was measured. Empty when nothing records it.
    reason: str = ""
    # Where the frame lay before. `None` when that is not known, and then it
    # cannot be put back automatically.
    original_path: str | None = None


class FrameQuality(_FramePart):
    """What our own code measured from the frame's pixels.

    A value that was not measured is `None`.
    """

    # How wide the stars look: Siril's plain full width at half maximum.
    star_width_px: float | None = None
    # How round the stars look (1 is a perfect circle). A lower number can
    # mean that the telescope drifted during the exposure.
    star_roundness: float | None = None
    # The typical level of the empty sky, in camera counts.
    sky_level_adu: float | None = None
    # The part of the pixels that are saturated, from 0 to 1.
    saturated_fraction: float | None = None

    # The version of the method that gave `sky_level_adu`
    # (`BACKGROUND_LEVEL_METHOD` in `background_measurement.py`). A level
    # stored with no version, or with an older one, was measured another way
    # (version 1 mixed the color pixels of a raw color mosaic), so it is
    # measured again before it is compared with a newer level.
    _sky_level_method: int | None = PrivateAttr(default=None)
    # The level, in ADU, at or above which a pixel was counted as saturated
    # when `saturated_fraction` was measured. The stacking stage measures the
    # fraction again when this is missing or no longer matches the camera
    # profile's pixel-saturation level.
    _saturated_fraction_limit_adu: float | None = PrivateAttr(default=None)
    # How far the last registration moved the frame, in pixels.
    _registration_dx_px: float | None = PrivateAttr(default=None)
    _registration_dy_px: float | None = PrivateAttr(default=None)


class FrameRecord(_FramePart):
    """A single raw photograph: its file, its settings and its quality."""

    path: str
    # The target the frame belongs to. A `Target` fills it in for its frames,
    # so the library does not store it with the frame.
    target_id: str = ""
    # The id of the observatory configuration (the set of equipment) the
    # frame was taken with, matched by camera, focal length and night. None
    # until the library's configurations were seeded, or when no stored
    # configuration has this camera and focal length. The telescope's name is
    # read from the configuration.
    configuration_id: str | None = None
    capture: FrameCapture = Field(default_factory=FrameCapture)
    pointing: FramePointing = Field(default_factory=FramePointing)
    # `None` for a usable frame. Frames that have one come from
    # ``frames.query(target, status="excluded")``.
    exclusion: FrameExclusion | None = None
    quality: FrameQuality = Field(default_factory=FrameQuality)

    # The private attributes below only say whether the file must be read or
    # measured again. The library saves and reads them (`library_tables`).
    #
    # The file's size in bytes and last-change time in nanoseconds, from
    # `os.stat`, when the header was last read. Re-indexing compares them
    # with the file now and skips reading a file that has not changed.
    # Records saved before these existed have None and are read once.
    _file_size: int | None = PrivateAttr(default=None)
    _file_modified_ns: int | None = PrivateAttr(default=None)
    # Which set of header fields the last header read filled in
    # (`frame_scanning.HEADER_FIELDS_VERSION`). A record read before a field
    # was added to that set is read once more even when its file is unchanged,
    # so the new field is filled in. None for a record saved before this
    # existed.
    _header_fields_version: int | None = PrivateAttr(default=None)
    # The file size and last-change time the frame had when its quality
    # measurements were last recorded (`record_frame_measurements`). A frame
    # whose file still matches these has nothing new to measure. Both are None
    # for a frame that was never measured; they are kept apart from
    # `_file_size` and `_file_modified_ns` because a header re-read and a
    # pixel measurement happen at different times.
    _quality_measured_file_size: int | None = PrivateAttr(default=None)
    _quality_measured_file_modified_ns: int | None = PrivateAttr(default=None)
    # A short fingerprint of the frame metrics (their names and definition
    # versions) the frame's last measurement covered
    # (`frame_metric_set_fingerprint`). A frame whose fingerprint differs from
    # the current one was measured before a metric was added or redefined, so
    # it is measured again. None for a frame measured before this field
    # existed.
    _quality_measured_metric_set: str | None = PrivateAttr(default=None)
    # True after a person put the frame back (`TargetFrames.restore`). The
    # set-aside check of a stack then leaves it in the stack.
    _kept_by_hand: bool = PrivateAttr(default=False)

    @property
    def status(self) -> str:
        """Whether the frame may be used: ``"included"`` or ``"excluded"``.

        This is worked out from ``exclusion`` every time and is not saved.
        """
        return "included" if self.exclusion is None else "excluded"

    @property
    def is_spectral(self) -> bool:
        """Whether this is a spectroscopy frame.

        This is worked out from the filter every time and is not saved with
        the record.

        Returns
        -------
        is_spectral : `bool`
            `True` when the filter is the spectroscopy grating.
        """
        return self.capture.filter == FilterType.SPEC

    @property
    def wcs(self) -> Any | None:
        """Read the plate solution in the frame's own FITS header.

        The header is read on every use and nothing is kept. This is a plain
        property, not a field: it is not saved or serialized.

        Returns
        -------
        wcs : `astropy.wcs.WCS` or `None`
            The celestial part of the header's sky map, or `None` when the
            file is missing or has no plate solution.
        """
        from astrometricslib.utilities.stack_labels import read_stack_wcs

        return read_stack_wcs(self.path)


class StackQualitySummaries(BaseModel):
    """The quality summaries of the runs made on one stack.

    Each is `None` until a run of that kind has been made on the stack.
    """

    model_config = ConfigDict(populate_by_name=True)

    stacking: StackQualitySummary | None = Field(default=None, alias="stacking")
    astrometry: AstrometryQualitySummary | None = Field(default=None, alias="astrometry")
    spectroscopy: SpectroscopyQualitySummary | None = Field(default=None, alias="spectroscopy")
    photometry: PhotometryQualitySummary | None = Field(default=None, alias="photometry")
    asteroids: AsteroidDetectionQualitySummary | None = Field(default=None, alias="asteroids")


STACK_DETECTION_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("star_id", "", "The id of the star found at this position."),
    ("xcentroid", "pix", "Where the star's center is across the stack, counted from 0."),
    ("ycentroid", "pix", "Where the star's center is up the stack, counted from 0."),
    ("flux", "adu", "The star's summed brightness in the stack, in camera counts."),
    ("fwhm", "pix", "How wide the star looks, as its full width at half maximum."),
)
"""The columns of a stack's ``detections`` table: ``(name, unit, meaning)``."""


def _detection_table(
    star_ids: list[str],
    xcentroid: list[float | None],
    ycentroid: list[float | None],
    flux: list[float | None],
    fwhm: list[float | None],
) -> QTable:
    """Write the stars found on a stack as a table.

    Parameters
    ----------
    star_ids : `list` [`str`]
        The ids of the stars.
    xcentroid, ycentroid : `list` [`float` or `None`]
        The pixel position of each star (0-based). `None` is stored as NaN.
    flux : `list` [`float` or `None`]
        The summed brightness of each star in the stack.
    fwhm : `list` [`float` or `None`]
        The full width at half maximum of each star in pixels.

    Returns
    -------
    detections : `astropy.table.QTable`
        One row per star, with the columns of `STACK_DETECTION_COLUMNS`.
    """

    def column(values: list[float | None], unit: u.UnitBase) -> u.Quantity:
        """Make one numeric column, with NaN where a value is missing.

        Parameters
        ----------
        values : `list` [`float` or `None`]
            The values.
        unit : `astropy.units.UnitBase`
            The column's unit.

        Returns
        -------
        quantity : `astropy.units.Quantity`
            The column.
        """
        return u.Quantity([np.nan if value is None else value for value in values], unit, dtype=float)

    return QTable({
        "star_id": np.array(star_ids, dtype=str),
        "xcentroid": column(xcentroid, u.pix),
        "ycentroid": column(ycentroid, u.pix),
        "flux": column(flux, u.adu),
        "fwhm": column(fwhm, u.pix),
    })


class Stack(BaseModel):
    """One stacked image of a target, with the results of the runs made on it.

    A target has one stack for each equipment setup and filter it was shot
    with. A stack of frames that mix setups, or whose setup is not known,
    names no setup; a target keeps one such stack for each filter.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The target the stack belongs to. A `Target` fills it in for its stacks,
    # so the library does not store it with the stack.
    target_id: str = Field(default="", alias="targetId")
    # The observatory configuration (the equipment) the stacked frames share.
    # `None` when the frames mix setups, or no stored configuration fits them.
    # The camera, telescope and focal length are read from the configuration.
    configuration_id: str | None = Field(default=None, alias="configurationId")
    # The filter the stacked frames were shot through, or `None` when the
    # frames mix filters. The setup's `filters` say whether it is a grating,
    # which makes the stack a spectrum.
    filter: FilterType | None = Field(default=None, alias="filter")
    # The job that made the stacked image, or `None` when it is not known.
    # Only stacking sets it; later runs on the stack leave it as it is.
    job_id: str | None = Field(default=None, alias="jobId")
    # The path of the stacked FITS file.
    stacked_image: str = Field(default="", alias="stackedImage")
    # The moving objects the asteroid search found with this stack.
    asteroids: list[AsteroidDetectionCandidate] = Field(default_factory=list, alias="asteroids")
    # The summaries of the runs made on this stack. Empty on a record saved
    # before they were kept.
    quality: StackQualitySummaries = Field(default_factory=StackQualitySummaries, alias="quality")
    # Reads the stars found on this stack from the library, the first time
    # `detections` is used. Set by the library when it reads the target, or
    # when it first saves the stack.
    _detection_reader: Callable[[], QTable] | None = PrivateAttr(default=None)
    # The table `_detection_reader` gave, kept after the first read.
    _detections: QTable | None = PrivateAttr(default=None)
    # When the stacked frames were taken: the exposure-weighted middle of their
    # exposures, in Unix seconds (UTC), or `None` when it is not known. It is
    # not a public field yet; the library saves and reads it.
    _mid_exposure_timestamp: float | None = PrivateAttr(default=None)

    # The columns of `detections`, for the reference pages.
    table_columns: ClassVar[dict[str, tuple[tuple[str, str, str], ...]]] = {
        "detections": STACK_DETECTION_COLUMNS
    }

    @property
    def detections(self) -> QTable:
        """Read the stars the star finder detected on this stack.

        The table comes from the library's detection rows the first time it
        is used and is then kept. This is a plain property, not a field: it
        is not saved or serialized. The columns are listed in
        ``table_columns["detections"]``: ``star_id``, ``xcentroid``,
        ``ycentroid``, ``flux`` and ``fwhm``, with units.

        Returns
        -------
        detections : `astropy.table.QTable`
            One row per star, in star id order. Empty when the stack was not
            read from a library or no star was detected on it.
        """
        if self._detections is None:
            reader = self._detection_reader
            self._detections = reader() if reader is not None else _detection_table([], [], [], [], [])
        return self._detections

    @property
    def pictures(self) -> list[str]:
        """List the stretched FITS pictures that exist beside this stack.

        A stack has up to two: its black and white (or a color camera's own
        color) picture, ``<stack>_processed.fits``, and, for a monochrome
        stack, the color picture made from another setup,
        ``<stack>_color_preview.fits``. The names come from the stack's file
        name and each file is checked on disk, so this is worked out every
        time and is not saved (it is a plain property, not a field).

        Returns
        -------
        pictures : `list` [`str`]
            The paths of the pictures that exist, the processed one first,
            then the color one. Empty when the stack is not set or has none.
        """
        if not self.stacked_image:
            return []
        from astrometricslib.utilities.stack_preview_path import (
            color_preview_fits_path_for,
            processed_fits_path_for,
        )

        candidates = (
            processed_fits_path_for(self.stacked_image),
            color_preview_fits_path_for(self.stacked_image),
        )
        return [path for path in candidates if os.path.isfile(path)]

    @property
    def wcs(self) -> Any | None:
        """Read the stack's plate solution from its FITS header.

        The header is read on every use and nothing is kept, so a run that
        changes the stack is seen at once. This is a plain property, not a
        field: it is not saved or serialized.

        Returns
        -------
        wcs : `astropy.wcs.WCS` or `None`
            The celestial part of the header's sky map, or `None` when the
            stack is missing or has no plate solution.
        """
        from astrometricslib.utilities.stack_labels import read_stack_wcs

        return read_stack_wcs(self.stacked_image)

    @property
    def field_stars(self) -> list[FieldStar]:
        """Read the stars astrometry matched to a catalog on this stack.

        The stars come from the stack's labels file on every use, and only
        while the file's stamp matches the stack. This is a plain property,
        not a field: it is not saved or serialized.

        Returns
        -------
        field_stars : `list` [`FieldStar`]
            Each star has ``name``, ``x``, ``y`` and ``star_id``. Empty when
            no run has named the stack, or the stack changed since.
        """
        from astrometricslib.utilities.stack_labels import read_field_stars

        return read_field_stars(self.stacked_image) if self.stacked_image else []

    @property
    def field_objects(self) -> list[FieldObject]:
        """Read the galaxies, nebulae and groups astrometry saw on this stack.

        The objects come from the stack's labels file on every use, without
        reading its star lists, and only while the file's stamp matches the
        stack. This is a plain property, not a field: it is not saved or
        serialized.

        Returns
        -------
        field_objects : `list` [`FieldObject`]
            Each object has ``name``, ``simbad_id``, ``category``, ``x``,
            ``y`` (1-based pixels), ``major_axis_px``, ``minor_axis_px``,
            ``angle_deg``, ``ra_deg``, ``dec_deg``, ``major_axis_arcmin``,
            ``minor_axis_arcmin``, ``shape_assumed`` and ``members``. Empty
            when no run has looked for objects on the stack, none was seen,
            or the stack changed since.
        """
        from astrometricslib.utilities.stack_labels import read_field_objects

        return read_field_objects(self.stacked_image) if self.stacked_image else []


class TargetObjectType(StrEnum):
    """The kind of sky object a target is, read from its name.

    See `astrometricslib.utilities.target_classification` for the
    rules. `STAR` is every name that fits no other kind.
    """

    SOLAR_SYSTEM = "solar_system"
    MESSIER = "messier"
    NGC = "ngc"
    IC = "ic"
    COMET = "comet"
    CALIBRATION = "calibration"
    STAR = "star"


class TargetCatalogValues(AstropyRecord):
    """What the catalogs say about a target. Nothing here is measured by us.

    Each value is `None` when no catalog gives it.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, populate_by_name=True, validate_assignment=True)

    # SIMBAD's main object type code ("G" galaxy, "GlC" globular cluster, "PN"
    # planetary nebula, "*" star, ...). It is filled in when the position is
    # looked up in SIMBAD, and by
    # `astrometricslib.scripts.backfill_target_object_types` for targets saved
    # before it was recorded. `target_object_category` groups the codes.
    object_type: str | None = Field(default=None, alias="objectType")
    # The object's full length on the sky: SIMBAD's ``galdim_majaxis``. `None`
    # for a point source (`astrometricslib.scripts.backfill_target_sizes` fills
    # in targets saved before it was recorded). A run records it as the
    # target-size basis (issue #175), so the values sized to the target follow
    # it.
    major_axis: AngleField | None = Field(default=None, alias="majorAxis")
    # The object's full width on the sky, for drawing. It comes from OpenNGC
    # for a galaxy and from Stellarium's catalog for a nebula, so it can belong
    # to a slightly different length than `major_axis`.
    minor_axis: AngleField | None = Field(default=None, alias="minorAxis")
    # The direction of the length, measured from north toward east. It comes
    # from the same catalog as `minor_axis`.
    position_angle: AngleField | None = Field(default=None, alias="positionAngle")


class Target(BaseModel):
    """The main record for an astronomical target (like a galaxy or nebula).

    This class only stores data. If stacking images or analyzing
    the target, use the tools in the `TargetCatalog`.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, populate_by_name=True, validate_assignment=True)

    id: str = Field(default="", alias="id")
    # The common name, such as "Ring Nebula", or "" when there is none.
    name: str = Field(default="", alias="name")
    # The object's position (ICRS, J2000), or `None` when it is not known. A
    # double star holds its primary; a companion needs a target id of its own.
    # Changing it with `TargetCatalog.update` clears `sky_unverified`.
    sky: SkyCoordField | None = Field(default=None, alias="sky")
    # True when `sky` came from the center of a solved image because the
    # target's name could not be trusted in a catalog (not found, found
    # outside the image, or its id and common name disagreed). That point is
    # where the camera looked, not necessarily where the object is.
    sky_unverified: bool = Field(default=False, alias="skyUnverified")
    # What the catalogs say about the object, or `None` when none knows it.
    catalog: TargetCatalogValues | None = Field(default=None, alias="catalog")
    # Every stack of the target, images and spectra, in the order they were
    # recorded. Each entry names its setup (``configuration_id``) and the
    # filter it was shot through.
    stacks: list[Stack] = Field(default_factory=list, alias="stacks")
    # The usable frames. The ones that were set aside are not in this list
    # (see `TargetFrames.query`).
    frames: list[FrameRecord] = Field(default_factory=list, alias="frames")

    @field_validator("sky")
    @classmethod
    def _keep_only_an_icrs_position(cls, sky: SkyCoord | None) -> SkyCoord | None:
        """Turn a position into plain ICRS, the form the library stores.

        Parameters
        ----------
        sky : `astropy.coordinates.SkyCoord` or `None`
            The position, in any frame.

        Returns
        -------
        sky : `astropy.coordinates.SkyCoord` or `None`
            The same direction in ICRS, without a proper motion or a date.
        """
        return None if sky is None else SkyCoord(sky.icrs.ra, sky.icrs.dec, frame="icrs")

    @model_validator(mode="after")
    def _name_the_target_on_its_children(self) -> Target:
        """Give each stack and each frame this target's id.

        This runs when the target is made or read, and when one of its fields
        is set, so a renamed target renames its stacks and frames too.

        Returns
        -------
        target : `Target`
            This target.
        """
        for stack in self.stacks:
            stack.target_id = self.id
        for frame in self.frames:
            frame.target_id = self.id
        return self

    @computed_field(alias="exposureS")
    @property
    def exposure_s(self) -> float:
        """The total exposure time of the frames, in seconds.

        It is added up every time and is not saved. A frame whose exposure is
        not known adds nothing.
        """
        return float(sum(frame.capture.exposure_s or 0.0 for frame in self.frames))

    @property
    def kind(self) -> str | None:
        """What the object is, in plain words, such as ``"Planetary nebula"``.

        The name comes from SIMBAD's type code. When SIMBAD calls the object
        a star cluster or a star and the offline OpenNGC catalog calls it a
        nebula, the name is OpenNGC's. This is worked out every time and is
        not saved.

        Returns
        -------
        kind : `str` or `None`
            The plain name, or `None` when the type is not known.
        """
        from astrometricslib.utilities.target_kind import target_kind

        return target_kind(self)

    # The members below are internal: only the app, the MCP servers and
    # wayfindinglib use them. `test_public_surface.py` pins the list.

    @property
    def _designation(self) -> TargetObjectType:
        """Which list of objects the target's id comes from.

        A planet, the Sun or the Moon; a Messier, NGC or IC number; a comet
        or asteroid; a calibration folder; or otherwise a star.
        """
        from astrometricslib.utilities.target_classification import classify_target_name

        return classify_target_name(self.id)

    @property
    def _shape(self) -> TargetShape | None:
        """The ellipse to draw the object as, all from one catalog.

        Its length can differ from `catalog.major_axis`, which is SIMBAD's.
        It is for drawing only; no measurement may use it.

        Returns
        -------
        shape : `TargetShape` or `None`
            The length, width and angle, or `None` for an object to draw as
            a circle.
        """
        from astrometricslib.utilities.target_shape import target_shape

        return target_shape(self)

    @property
    def _category(self) -> str | None:
        """The broad kind of sky object, from SIMBAD's type code and the id.

        Returns
        -------
        category : `str` or `None`
            ``"galaxy"``, ``"nebula"``, ``"cluster"``, ``"star"``,
            ``"solar_system"``, or `None` when the type is not known.
        """
        from astrometricslib.utilities.target_object_category import target_category

        return target_category(self)

    def _frame_subject_id(self, frame: FrameRecord | str) -> str:
        """Name one of this target's frames the way quality rows name it.

        The id is the target's id followed by the part of the frame's path
        below the target's lights folder, so it does not change when the
        frames root moves to another mount.

        Parameters
        ----------
        frame : `FrameRecord` or `str`
            The frame, or its path.

        Returns
        -------
        subject_id : `str`
            ``"<target id>/<path below the target's lights folder>"``.
        """
        from astrometricslib.utilities.frame_identity import frame_subject_id

        return frame_subject_id(frame if isinstance(frame, str) else frame.path, self.id)


class FitsHeaderEntry(BaseModel):
    """A single piece of metadata (key/value pair) from a FITS image file."""

    key: str = Field(alias="key")
    value: str = Field(alias="value")
    comment: str = Field(default="", alias="comment")


class StretchParameters(BaseModel):
    """The automatic stretch used to draw a picture, so a viewer can redo it.

    The stretch maps a pixel value v to ``(v - black_point) / (white_point
    - black_point)``, clipped to 0..1, and then applies the midtones
    transfer function (MTF) with the balance ``midtones``. The black point
    sits 2.8 noise levels below the sky (the median), with the noise taken
    from the median absolute deviation (MAD); the white point is the
    brightest pixel; and the balance puts the sky at 25% brightness. These
    are the PixInsight and Siril defaults.

    Attributes
    ----------
    black_point : `float`
        The pixel value drawn black.
    white_point : `float`
        The pixel value drawn white.
    midtones : `float`
        The midtones balance, between 0 and 1. 0.5 leaves values unchanged.
    """

    model_config = ConfigDict(populate_by_name=True)

    black_point: float = Field(alias="blackPoint")
    white_point: float = Field(alias="whitePoint")
    midtones: float = Field(alias="midtones")


class ImageCrop(BaseModel):
    """The piece of an image a picture shows, in full-image pixels.

    Attributes
    ----------
    left_px, top_px : `int`
        The column and row of the piece's first pixel, counted from 1.
    width_px, height_px : `int`
        The piece's size in pixels.
    """

    model_config = ConfigDict(frozen=True)

    left_px: int
    top_px: int
    width_px: int
    height_px: int


class RenderedImage(BaseModel):
    """A picture of an image, as the bytes of a PNG or JPEG file.

    `Visualization.render` returns it. A Jupyter notebook shows it as a
    picture. A client that needs text, such as a web page, turns
    ``picture`` into a data URL itself.

    Attributes
    ----------
    picture : `bytes`
        The picture file.
    media_type : `str`
        ``"image/png"``, or ``"image/jpeg"`` for the stretched picture the
        enhancement stage saved beside a stack.
    path : `str` or `None`
        The file that was drawn, or `None` for an array.
    black, white : `float`
        The pixel values drawn black and white. 0 and 255 for the saved
        JPEG picture.
    width_px, height_px : `int`
        The picture's size.
    full_width_px, full_height_px : `int` or `None`
        The whole image's size. `None` for the saved JPEG picture.
    crop : `ImageCrop` or `None`
        The piece of the image shown, or `None` for the whole image.
    stretched : `bool`
        Whether the automatic stretch (or the saved stretched picture) was
        used.
    stretch_parameters : `StretchParameters` or `None`
        The automatic stretch the picture was drawn with, or `None` when it
        was drawn without one (a manual range, a linear view, an image with
        no measurable sky, or the saved JPEG picture).
    """

    model_config = ConfigDict(frozen=True)

    picture: bytes
    media_type: str = "image/png"
    path: str | None = None
    black: float
    white: float
    width_px: int
    height_px: int
    full_width_px: int | None = None
    full_height_px: int | None = None
    crop: ImageCrop | None = None
    stretched: bool = True
    stretch_parameters: StretchParameters | None = None

    def __repr__(self) -> str:
        """Describe the picture in one short line.

        Returns
        -------
        text : `str`
            The file name, the picture's size and its type.
        """
        name = self.path.replace("\\", "/").rsplit("/", 1)[-1] if self.path else "array"
        return f"RenderedImage({name!r}, {self.width_px}x{self.height_px} px, {self.media_type})"

    def _repr_mimebundle_(self, include: Any = None, exclude: Any = None) -> dict[str, bytes]:
        """Let Jupyter show the picture itself.

        Parameters
        ----------
        include, exclude : `Any`, optional
            Jupyter's choice of formats. Not used.

        Returns
        -------
        bundle : `dict` [`str`, `bytes`]
            The picture under its media type.
        """
        return {self.media_type: self.picture}
