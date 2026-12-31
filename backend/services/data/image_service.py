"""Draw FITS frames for the app's viewer, measure stars on them, delete them.

The service is a thin adapter over the library's `Visualization.render`,
`QualityRecords` and `TargetCatalog`. It turns the paths the app sends into
paths on this computer, refuses a path outside the folders the app may read
(`image_paths.resolve_allowed_image`), and shapes each picture the way the
viewer reads it (`ViewerImage`): the library gives the picture's bytes, and
this service turns them into a data URL and adds the file's FITS header. A
frame's header alone is read through ``target:get_frame_header``
(`TargetService.get_frame_header`).
"""

import base64
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from datetime import time as time_of_day
from typing import Any

from astropy.io import fits
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import resolve_mounted_path
from astrometricslib.exceptions import (
    AstrometricsError,
    InvalidArgumentError,
    NotFoundError,
    ProcessingError,
)
from backend.rpc_answers import FoundStarsAnswer, MappedPosition, StarProfileAnswer
from backend.services.data.delete_answer import DeleteAnswer, delete_answer
from backend.services.data.image_paths import (
    COLOR_PICTURE_FILE_ENDING,
    PROCESSED_PICTURE_ENDING,
    resolve_allowed_image,
)
from backend.services.data.image_quality import ImageQuality, image_quality
from backend.services.data.newest_capture import newest_capture_path
from backend.services.data.stack_kinds import default_configuration_id, known_configurations, stack_setup

logger = logging.getLogger(__name__)

# How many images' detection lists the service keeps. A list of a few
# thousand stars is a few hundred kilobytes; this covers the images a person
# flips between while looking for missed stars.
DETECTION_CACHE_SIZE = 8


COLOR_PICTURE_KIND = "color"
"""The ``kind`` of a picture that has color."""

BLACK_AND_WHITE_PICTURE_KIND = "black and white"
"""The ``kind`` of a stretched single-plane picture."""


def _picture_kind(path: str) -> str:
    """Tell whether a stretched FITS picture is color or black and white.

    The color picture made from another setup is named ``_color_preview``.
    A color camera's own processed picture is a color one too: its FITS
    file has three planes. Only the header is read.

    Parameters
    ----------
    path : `str`
        Path of the stretched FITS picture.

    Returns
    -------
    kind : `str`
        `COLOR_PICTURE_KIND` or `BLACK_AND_WHITE_PICTURE_KIND`.
    """
    if os.path.basename(path).endswith(COLOR_PICTURE_FILE_ENDING):
        return COLOR_PICTURE_KIND
    from astropy.io import fits

    try:
        with fits.open(path, memmap=False) as hdul:
            planes = hdul[0].header.get("NAXIS3", 1)
    except OSError:
        return BLACK_AND_WHITE_PICTURE_KIND
    return COLOR_PICTURE_KIND if isinstance(planes, int) and planes >= 3 else BLACK_AND_WHITE_PICTURE_KIND


def _picture_made_time(path: str) -> float:
    """Give when a stretched FITS picture was made, from its header ``DATE``.

    Only the header is read. Editing a header changes the file's own time
    but not ``DATE``, so ``DATE`` is the better sort key. A ``DATE`` with no
    time zone is taken as UTC.

    Parameters
    ----------
    path : `str`
        Path of the stretched FITS picture.

    Returns
    -------
    made_time : `float`
        The ``DATE`` in seconds since the epoch, or the file's modification
        time when ``DATE`` is missing or unreadable.
    """
    from astropy.io import fits

    try:
        with fits.open(path, memmap=False) as hdul:
            text = str(hdul[0].header.get("DATE", "")).strip()
        made = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if made.tzinfo is None:
            made = made.replace(tzinfo=UTC)
        return made.timestamp()
    except OSError, ValueError:
        return os.path.getmtime(path)


def _detection_source(resolved: str) -> str:
    """Pick the file the Detections overlay searches for a shown image.

    The viewer shows a stack as its stretched ``_processed`` picture, but the
    astrometry run finds stars on the linear stack beside it. The stretch
    changes the noise, so searching the picture would give a different list.
    The stack is used when it is there and has the same size, so the markers
    still land on the picture's pixels.

    Parameters
    ----------
    resolved : `str`
        The real path of the shown image.

    Returns
    -------
    path : `str`
        The linear stack, or ``resolved`` itself.
    """
    base, extension = os.path.splitext(resolved)
    if not base.endswith(PROCESSED_PICTURE_ENDING):
        return resolved
    stack = base[: -len(PROCESSED_PICTURE_ENDING)] + extension
    if not os.path.isfile(stack):
        return resolved
    from astropy.io import fits

    try:
        shown = fits.getheader(resolved)
        linear = fits.getheader(stack)
    except OSError:
        return resolved
    same_size = all(shown.get(key) == linear.get(key) for key in ("NAXIS1", "NAXIS2"))
    return stack if same_size else resolved


class ViewerImage(BaseModel):
    """A picture the way the app's viewer reads it.

    Attributes
    ----------
    id : `str`
        What the picture shows, such as the target id or the frame's folder.
    min, max : `float`
        The brightness range shown, in pixel values (0 and 255 for a JPEG).
    image_data : `str`
        The picture as a ``data:image/png;base64,...`` (or JPEG) URL.
    headers : `list` [`dict` [`str`, `str`]]
        The FITS header of the file that was drawn: ``key``, ``value`` and
        ``comment`` of each card.
    path : `str` or `None`
        The file that was drawn.
    stretch_parameters : `dict` [`str`, `float`] or `None`
        The automatic stretch the picture was drawn with (``black_point``,
        ``white_point``, ``midtones``), or `None` when it was drawn without
        one.
    tonight_until : `datetime.datetime` or `None`
        For the last picture (``images:last``): when its observing night ends,
        so a screen stops showing it then. `None` for every other picture.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    min: float
    max: float
    image_data: str
    headers: list[dict[str, str]] = Field(default_factory=list)
    path: str | None
    stretch_parameters: dict[str, float] | None = Field(default=None)
    tonight_until: datetime | None = Field(default=None)


class TargetPicture(BaseModel):
    """One stretched FITS picture of a target, as the picture list gives it.

    ``images:list_pictures`` returns these.

    Attributes
    ----------
    path : `str`
        The stretched FITS file.
    kind : `str`
        ``"black and white"`` or ``"color"``.
    configuration_key : `str`
        The camera-and-telescope setup key of the stack, such as
        ``"ASI533MM@1000mm"``.
    camera : `str`
        The stack's camera.
    focal_length_mm : `float` or `None`
        The stack's focal length, or `None` when not known.
    stack_path : `str`
        The stacked FITS file the picture was made from.
    is_default_configuration : `bool`
        `True` when the stack was made with the default observatory
        configuration. The viewer opens on the newest such picture.
    modified_time : `float`
        The picture file's modification time, in seconds since the epoch.
    made_time : `float`
        When the picture was made: its FITS header ``DATE`` in seconds
        since the epoch, or the file's modification time when the header
        has no ``DATE``. The list is sorted by this.
    """

    model_config = ConfigDict(extra="forbid")

    path: str
    kind: str
    configuration_key: str
    camera: str = Field(default="")
    focal_length_mm: float | None = Field(default=None)
    stack_path: str
    is_default_configuration: bool = Field(default=False)
    modified_time: float
    made_time: float


def _taken_at(header: Mapping[str, Any]) -> datetime | None:
    """Say when a picture's exposure ended, from its FITS header.

    Parameters
    ----------
    header : `~collections.abc.Mapping`
        The header. ``DATE-OBS`` is when the exposure began, in UTC.

    Returns
    -------
    taken : `datetime.datetime` or `None`
        `None` when the header gives no time.
    """
    began = str(header.get("DATE-OBS", "")).strip().removesuffix("Z")
    try:
        taken = datetime.fromisoformat(began)
        exposure = float(header.get("EXPTIME", header.get("EXPOSURE", 0.0)))
    except TypeError, ValueError:
        return None
    return taken.replace(tzinfo=taken.tzinfo or UTC) + timedelta(seconds=exposure)


def _viewer_payload(picture: Any | None, image_id: str) -> dict[str, Any] | None:
    """Shape a rendered picture the way the app's viewer reads it.

    The viewer reads the picture as ``image_data``; the last-image panel
    reads it as ``image_data``. Both keys are sent.

    Parameters
    ----------
    picture : `RenderedImage` or `None`
        The picture the library drew.
    image_id : `str`
        What the picture shows, copied into the reply.

    Returns
    -------
    payload : `dict` or `None`
        The picture with its brightness range, header and path, or `None`
        when there is no picture.
    """
    if picture is None:
        return None
    headers: list[dict[str, str]] = []
    if picture.path:
        try:
            header = fits.getheader(picture.path, memmap=False)
            headers = [
                {"key": key, "value": str(header[key]), "comment": str(header.comments[key] or "")}
                for key in header.keys()
                if key
            ]
        except (OSError, ValueError, NotFoundError) as error:
            logger.warning("Could not read the header of %s while drawing it: %s", picture.path, error)
    stretch = picture.stretch_parameters
    encoded = base64.b64encode(picture.picture).decode("ascii")
    payload = ViewerImage(
        id=image_id,
        min=picture.black,
        max=picture.white,
        image_data=f"data:{picture.media_type};base64,{encoded}",
        headers=headers,
        path=picture.path,
        stretch_parameters=None if stretch is None else stretch.model_dump(),
    ).model_dump()
    payload["image_data"] = payload["image_data"]
    return payload


class ImageService:
    """Draw FITS frames, read FITS headers and delete frame files.

    Parameters
    ----------
    target_service : `TargetService`
        The service whose `Astrometrics` handle is shared, so frames are
        found with the same settings as the rest of the app.
    night_start : `~collections.abc.Callable`, optional
        Gives the telescope's noon with which the present observing night
        began, or `None` when the site is not known. Then this computer's
        noon is used.
    """

    def __init__(self, target_service: Any, night_start: Callable[[], datetime | None] | None = None) -> None:
        self.target_service = target_service
        # Gives the telescope's noon with which tonight began.
        self._night_start = night_start
        # The detection lists by real path, each with the file's modified
        # time and size when it was measured, newest last.
        self._detection_cache: OrderedDict[str, tuple[float, int, dict[str, Any]]] = OrderedDict()
        self._detection_cache_lock = threading.Lock()

    @property
    def _astrometrics(self) -> Any:
        """The library handle the target service holds.

        Returns
        -------
        astrometrics : `Astrometrics`
            The handle whose sub-APIs draw and find frames.
        """
        return self.target_service.astrometrics

    def get_light_frame_data_by_id(
        self, target_id: str, gain: float | None, exposure_s: float, index: int = 0, stretch: bool = True
    ) -> ViewerImage:
        """Draw one of a target's frames, chosen by gain, exposure and order.

        Parameters
        ----------
        target_id : `str`
            The target whose frame to draw.
        gain : `float` or `None`
            The gain or ISO of the frame, or `None` for a frame whose gain
            is not known (any gain then matches).
        exposure_s : `float`
            The exposure length of the frame, in seconds.
        index : `int`, optional
            Which matching frame, by order. Defaults to 0.
        stretch : `bool`, optional
            Brighten faint detail automatically. Defaults to `True`.

        Returns
        -------
        result : `dict` or `None`
            The picture as a data URL, with its brightness range.

        Notes
        -----
        A gain or exposure that is not a number raises
        `InvalidArgumentError`, and no matching frame `NotFoundError`.
        """
        path = self.get_target_frame_by_id(target_id, gain, exposure_s, index)
        picture = self._astrometrics.visualization.render(path, stretch=stretch)
        # The reply uses the stored target id, whatever spelling the app sent.
        shown_id = self.target_service.subjects.target(target_id).id
        return _viewer_payload(picture, shown_id)

    def get_target_frame_by_id(
        self, target_id: str, gain: float | None, exposure_s: float, index: int = 0
    ) -> str:
        """Find the path of a target's frame by gain, exposure and order.

        Parameters
        ----------
        target_id : `str`
            The target whose frame to find.
        gain : `float` or `None`
            The gain or ISO of the frame, or `None` for a frame whose gain
            is not known (any gain then matches).
        exposure_s : `float`
            The exposure length of the frame, in seconds.
        index : `int`, optional
            Which matching frame, by order. Defaults to 0.

        Returns
        -------
        path : `str`
            Filesystem path of the matching frame. An index past the last
            match gives the last one.

        Raises
        ------
        InvalidArgumentError
            If the gain or exposure is not a number.
        NotFoundError
            If no light frame has that gain and exposure.
        """
        target = self.target_service.subjects.target(target_id)
        try:
            gain_number = None if gain is None else float(gain)
            exposure_number = float(exposure_s)
        except (TypeError, ValueError) as error:
            raise InvalidArgumentError(
                "The gain and exposure must be numbers.", details={"gain": gain, "exposure_s": exposure_s}
            ) from error
        matches = [
            frame
            for frame in self._astrometrics.targets.frames.query(target)
            if not frame.is_spectral
            and frame.capture.started_at is not None
            and (gain_number is None or frame.capture.gain == gain_number)
            and frame.capture.exposure_s is not None
            and math.isclose(frame.capture.exposure_s, exposure_number, abs_tol=0.001)
        ]
        if not len(matches):
            raise NotFoundError(
                f"No frame found for gain {gain}, exposure {exposure_s} s, index {index}",
                details={"target": target.id, "gain": gain, "exposure_s": exposure_s, "index": index},
            )
        return matches[max(0, min(index, len(matches) - 1))].path

    def list_pictures(self, target_id: str) -> list[TargetPicture]:
        """List every stretched FITS picture of a target, newest made first.

        A target can have several stacks for each camera and telescope
        setup, from the imaging pass and from the spectral pass, and each
        stack can have a black and white and a color picture (see
        `Stack.pictures`). The Image Viewer opens on the
        first entry and lets the user switch to the others.

        Parameters
        ----------
        target_id : `str`
            The target whose pictures to list.

        Returns
        -------
        pictures : `list` [`dict`]
            One entry per picture that exists on disk: ``path``, ``kind``
            (``"black and white"`` or ``"color"``), ``configuration_key``,
            ``camera``, ``focal_length_mm`` (`None` when not known),
            ``stack_path``, ``is_default_configuration`` (the stack was made
            with the default observatory configuration), ``modified_time``
            (the file's modification time, seconds since the epoch) and
            ``made_time`` (the header ``DATE``, or the file time when there is
            none). Newest first by ``made_time``.

        Notes
        -----
        An unknown target is the library's `NotFoundError`.
        """
        target = self.target_service.subjects.target(target_id)
        default_id = default_configuration_id(self._astrometrics)
        configurations = known_configurations(self._astrometrics)
        entries: list[TargetPicture] = []
        for stack in target.stacks:
            setup = stack_setup(stack, configurations)
            for path in stack.pictures:
                entries.append(
                    TargetPicture(
                        path=path,
                        kind=_picture_kind(path),
                        configuration_key=setup.key,
                        camera=setup.camera,
                        focal_length_mm=setup.focal_length_mm,
                        stack_path=stack.stacked_image,
                        is_default_configuration=bool(default_id) and stack.configuration_id == default_id,
                        modified_time=os.path.getmtime(path),
                        made_time=_picture_made_time(path),
                    )
                )
        entries.sort(key=lambda entry: entry.made_time, reverse=True)
        return [entry.model_dump() for entry in entries]

    def _resolve(self, path: str) -> str:
        """Give the real path of an image the app sent, in the allowed folders.

        Parameters
        ----------
        path : `str`
            The path as the app sent it.

        Returns
        -------
        resolved : `str`
            The real path on this computer.

        Notes
        -----
        A path outside the library folders and the scratch folder raises
        `InvalidArgumentError` (`image_paths.resolve_allowed_image`).
        """
        return resolve_allowed_image(path, self.target_service.config)

    def map_position(self, from_path: str, x: float, y: float, to_path: str) -> MappedPosition:
        """Find where a pixel of one image is on another image.

        The viewer uses this to follow a measured star when the image on
        screen changes. The ways to follow it, in order, are the sky position
        (both images plate solved), the registration record of a stack
        (frame to stack, stack to frame, frame to frame, or those chained
        with the sky), and the same pixel as a guess.

        Parameters
        ----------
        from_path, to_path : `str`
            The two FITS images. Both must be inside the library folders or
            the scratch folder.
        x, y : `float`
            The pixel on the first image, 1-based (as in DS9).

        Returns
        -------
        result : `dict`
            The library's answer (`visualization.map_positions`, for one
            point): ``x`` and ``y`` (1-based, on the second image), ``method``
            ("sky", "stack alignment", "stack alignment + sky", "star
            matching", "same pixel" or "none") and ``note``. When the
            position cannot be followed, ``x`` and ``y`` are `None`,
            ``method`` is "none" and ``note`` says why.

        Notes
        -----
        An image outside the allowed folders raises `InvalidArgumentError`
        (`image_paths.resolve_allowed_image`), and a missing image file the
        library's `NotFoundError`.
        """
        source, destination = self._resolve(from_path), self._resolve(to_path)
        mapping = self._astrometrics.visualization.map_positions(
            source, destination, points=[(float(x), float(y))]
        )
        (point,) = mapping.points
        return {"x": point.mapped_x, "y": point.mapped_y, "method": mapping.method, "note": mapping.note}

    def measure_star_profile(
        self,
        path: str,
        x: float,
        y: float,
        radius_px: float | None = None,
        cut_angle_deg: float = 0.0,
        cut_half_length_px: float | None = None,
        search_radius_px: float | None = None,
    ) -> StarProfileAnswer:
        """Measure the profile of the star at a clicked position.

        Parameters
        ----------
        path : `str`
            The FITS image. It must be inside the library folders or the
            scratch folder.
        x, y : `float`
            The clicked position in 1-based pixels (as in DS9).
        radius_px : `float`, optional
            How far from the star's center the profile reaches. The star's
            width sets it when left out.
        cut_angle_deg : `float`, optional
            The direction of the straight cut, from +y toward +x.
        cut_half_length_px : `float`, optional
            How far the cut reaches each way from the center.
        search_radius_px : `float`, optional
            Move the click to the nearest star peak within this many image
            pixels. Left out, the click is not moved.

        Returns
        -------
        profile : `dict`
            The measurement: the refined center, the sky, the pixels of the
            radial profile, the Moffat and Gaussian fits, and the cut.

        Notes
        -----
        A path outside the library folders and the scratch folder raises
        `InvalidArgumentError` (`image_paths.resolve_allowed_image`).
        """
        resolved = self._resolve(path)
        result = self._astrometrics.visualization.measure_star(
            resolved,
            (x, y),
            radius_px=radius_px,
            cut_angle_deg=cut_angle_deg,
            cut_half_length_px=cut_half_length_px,
            search_radius_px=search_radius_px,
        )
        return result.model_dump()

    def measure_detections(self, path: str) -> FoundStarsAnswer:
        """List the stars the astrometry run's star finder detects in an image.

        The viewer's Detections overlay draws one marker for each. The result
        is kept for the file's modified time and size, so turning the overlay
        off and on again, or opening another panel on the same image, does not
        search the image twice. A changed file is searched again. A stack's
        ``_processed`` picture is searched on the linear stack beside it, as
        the astrometry run does (see `_detection_source`).

        Parameters
        ----------
        path : `str`
            The FITS image. It must be inside the library folders or the
            scratch folder.

        Returns
        -------
        detections : `dict`
            The measurement (`visualization.find_stars`): the stars (each
            with ``x``, ``y`` in 1-based pixels, ``flux``, ``merged`` and
            its ``point_source`` scores), their count, the kernel width used,
            the image's star width and the photometry circle radius.

        Notes
        -----
        A path outside the library folders and the scratch folder raises
        `InvalidArgumentError` (`image_paths.resolve_allowed_image`).
        """
        resolved = _detection_source(self._resolve(path))
        return self._measure_with_cache(
            resolved,
            self._detection_cache,
            self._detection_cache_lock,
            lambda: self._astrometrics.visualization.find_stars(resolved).model_dump(),
        )

    @staticmethod
    def _measure_with_cache(
        resolved: str,
        cache: OrderedDict[str, tuple[float, int, dict[str, Any]]],
        lock: threading.Lock,
        measure: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        """Return a file's measurement, reusing the last while it is unchanged.

        Parameters
        ----------
        resolved : `str`
            The real path of the file.
        cache : `collections.OrderedDict`
            The kept answers by path, each with the file's modified time and
            size, newest last.
        lock : `threading.Lock`
            Guards ``cache``.
        measure : `Callable`
            Measures the file when there is no kept answer.

        Returns
        -------
        result : `dict`
            The measurement as plain data.
        """
        try:
            status = os.stat(resolved)
            stamp = (status.st_mtime, status.st_size)
        except OSError:
            stamp = None
        if stamp is not None:
            with lock:
                cached = cache.get(resolved)
                if cached is not None and cached[:2] == stamp:
                    cache.move_to_end(resolved)
                    return cached[2]
        result = measure()
        if stamp is not None:
            with lock:
                cache[resolved] = (stamp[0], stamp[1], result)
                cache.move_to_end(resolved)
                while len(cache) > DETECTION_CACHE_SIZE:
                    cache.popitem(last=False)
        return result

    def delete_images(self, paths: list[str], target_id: str, token: str | None = None) -> DeleteAnswer:
        """Delete frame files of a target, or list what would go.

        Parameters
        ----------
        paths : `list`
            The frames, used or set aside, by their paths.
        target_id : `str`
            The target the frames belong to.
        token : `str`, optional
            The token of the list the app showed. Without one, the frames are
            only listed.

        Returns
        -------
        answer : `DeleteAnswer`
            What was deleted, or what would be. A path that names no frame of
            the target is left out: it was deleted before.
        """
        wanted = {os.path.normpath(resolve_mounted_path(path)) for path in paths}
        target = self.target_service.subjects.target(target_id)
        frames_api = self._astrometrics.targets.frames
        every = [*frames_api.query(target), *frames_api.query(target, status="excluded")]
        frames = [frame for frame in every if os.path.normpath(frame.path) in wanted]
        return delete_answer(frames_api.delete(frames, token=token))

    def _tonight_start(self) -> datetime:
        """Say when the present observing night began.

        Returns
        -------
        start : `datetime.datetime`
            The telescope's noon, else this computer's.
        """
        start = None
        if self._night_start is not None:
            try:
                start = self._night_start()
            except AstrometricsError as error:
                logger.debug("The telescope's night is not known: %s", error)
        if start is None:
            night = date.fromisoformat(observing_night_id(time.time()))
            start = datetime.combine(night, time_of_day(12)).astimezone()
        return start

    def _newest_of_tonight(self, night_start: datetime) -> str | None:
        """Find the newest picture, if it is from tonight.

        The screens show no picture of an earlier night, and nothing about
        one. The phone app uses the same rule.

        Parameters
        ----------
        night_start : `datetime.datetime`
            When the present night began.

        Returns
        -------
        path : `str` or `None`
            `None` when there is no picture, when its exposure ended before
            the night began, and when its time cannot be read.
        """
        path = newest_capture_path(self._astrometrics.config)
        for _attempt in range(2):
            if path is None:
                return None
            try:
                taken = _taken_at(fits.getheader(path, memmap=False))
            except FileNotFoundError:
                # A download moved it into its place; it is found there.
                path = newest_capture_path(self._astrometrics.config)
                continue
            except OSError, ValueError:
                # The camera may still be writing the file.
                return None
            return path if taken is not None and taken >= night_start else None
        return None

    def get_last_image(self, stretch: bool = True) -> ViewerImage | None:
        """Draw tonight's most recently created FITS file.

        Parameters
        ----------
        stretch : `bool`, optional
            Whether to apply the stretch/normalization before rendering.

        Returns
        -------
        result : `dict` or `None`
            The picture as a data URL, or `None` if the newest FITS file is
            not from tonight, there is none, or it cannot be drawn.
        """
        night_start = self._tonight_start()
        path = self._newest_of_tonight(night_start)
        for _attempt in range(2):
            if path is None:
                return None
            try:
                picture = self._astrometrics.visualization.render(path, stretch=stretch)
                break
            except NotFoundError:
                # A download moves a picture from the folder it was copied to
                # into its place, which can happen between the look and the
                # read. It is then found there.
                path = newest_capture_path(self._astrometrics.config)
            except ProcessingError:
                # The camera may still be writing the file.
                logger.exception("Failed to load the last image %s", path)
                return None
        else:
            logger.debug("The last image moved while it was being read: %s", path)
            return None
        # The panel names the picture after the folder the frame is in.
        folder = os.path.basename(os.path.dirname(path))
        payload = _viewer_payload(picture, folder)
        if payload is not None:
            payload["tonight_until"] = night_start + timedelta(hours=24)
        return payload

    def get_last_image_quality(self) -> ImageQuality | None:
        """Say how good the newest picture is, the one `get_last_image` draws.

        Returns
        -------
        quality : `ImageQuality` or `None`
            `None` if there is no picture from tonight.
        """
        path = self._newest_of_tonight(self._tonight_start())
        return None if path is None else image_quality(self._astrometrics, path)

    def convert_fits(self, path: str, maxdim: int = 2000, stretch: bool = True) -> ViewerImage:
        """Draw a FITS file, named by its path, for the viewer.

        Parameters
        ----------
        path : `str`
            The FITS file. It must be inside the library folders or the
            scratch folder.
        maxdim : `int`, optional
            Longest side of the picture, in pixels. Defaults to 2000.
        stretch : `bool`, optional
            Brighten faint detail automatically. Defaults to `True`.

        Returns
        -------
        result : `dict` or `None`
            The picture as a data URL, with its brightness range and FITS
            header.

        Notes
        -----
        A path outside the library folders and the scratch folder raises
        `InvalidArgumentError` (`image_paths.resolve_allowed_image`).
        """
        picture = self._astrometrics.visualization.render(
            self._resolve(path), max_dimensions=maxdim, stretch=stretch
        )
        return _viewer_payload(picture, "")
