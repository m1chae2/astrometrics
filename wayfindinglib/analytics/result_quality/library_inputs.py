"""Purpose: Read what the sky model and the suggestions need from the library.

Description: The suggestions, the focus drift of a night and the sky
prediction work on the same kind of input: the capture setting of each frame,
its time and direction, the observing site, and a sky model for each piece of
equipment. This module is the one reader.

* ``frame_times`` and ``target_direction``: the time and place of a target's
  frames, read from the frame records and the target's position;
* ``stored_site``: the observing site, read without storing anything;
* ``dominant_setting``: the capture setting that holds most of the exposure;
* ``LibraryInputs``: a reader that keeps what it has read for the life of one
  run, and gives the frame observations of a camera and the sky models of the
  equipment.

Nothing here writes. A missing site is rebuilt in memory from the
configuration, and a note says so.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import time
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from astrometricslib import CaptureSetting, Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import VersionedCache
from astrometricslib.exceptions import AstrometricsError, NotFoundError
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import QualityMeasurement
from wayfindinglib.analytics.data_versions import library_data_version
from wayfindinglib.analytics.result_quality.frame_observations import (
    SKY_RATE_METRIC,
    FrameObservation,
    equipment_key,
    frame_observations_from_measurements,
)
from wayfindinglib.analytics.result_quality.sky_model import (
    SkyModel,
    SkyRateSample,
    fit_sky_model,
)
from wayfindinglib.data_access.site_profile_reader import configured_observer_location, resolve_site_location
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile

logger = logging.getLogger(__name__)

PHOTOMETRY_RUN_METRIC = "photometry.variable_candidate_count"
"""A number that every photometry run stores, so a target with a row of it has
been through photometry."""

SKY_MODEL_CACHE_MAXIMUM_ENTRIES = 16
"""How many fitted sky models the cache keeps. A model is a few small tables,
and a library has a few cameras, so 16 is plenty. Design estimate."""

_SKY_MODEL_CACHE = VersionedCache(maximum_entries=SKY_MODEL_CACHE_MAXIMUM_ENTRIES)
"""The fitted sky models, by library, equipment key and site. Each is kept
until the finished-night measurements of its camera change
(``quality.records.get_camera_data_version`` with ``before_night``). A frame
of the night in progress does not change them."""

CAMERA_OBSERVATIONS_CACHE_MAXIMUM_ENTRIES = 8
"""How many cameras' frame observations the cache keeps. A library has a few
cameras and one camera's observations are a few thousand small records, so 8
stay well under a few megabytes. Design estimate."""

_CAMERA_OBSERVATIONS_CACHE = VersionedCache(maximum_entries=CAMERA_OBSERVATIONS_CACHE_MAXIMUM_ENTRIES)
"""The frame observations of each camera, by library and camera. Each is
kept until the finished-night measurements of its camera change; the night in
progress is not read."""

DEFAULT_SITE_PROFILE_ID = "default"
"""The id of the stored default site."""

SITE_AGREEMENT_DEG = TunedParameter(
    name="wayfinding.site_agreement_deg",
    default=0.01,
    unit="deg",
    description="Two site positions closer than this in latitude and longitude count as the same place.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="WAY-D82",
)
"""Two site positions closer than this in latitude and longitude count as the
same place. 0.01 degree is about 1 km, far finer than anything the sky model
or the airmass depends on. Design estimate."""

# -----------------------------------------------------------------------------
# Frames and targets
# -----------------------------------------------------------------------------


def frame_exposure_s(exposure_text: str | float | None) -> float | None:
    """Read a frame record's exposure as seconds.

    Parameters
    ----------
    exposure_text : `str` or `float` or `None`
        The frame record's ``exposure_s`` field.

    Returns
    -------
    seconds : `float` or `None`
        The exposure, or ``None`` when it is not a positive number.
    """
    if exposure_text is None:
        return None
    try:
        seconds = float(exposure_text)
    except TypeError, ValueError:
        return None
    return seconds if seconds > 0.0 and math.isfinite(seconds) else None


def frame_times(target: Target) -> dict[str, float]:
    """Give the middle of each light frame's exposure.

    Parameters
    ----------
    target : `Target`
        The library target.

    Returns
    -------
    times : `dict` [`str`, `float`]
        Seconds since the Unix epoch, by frame subject id. A frame with no
        start time is left out.
    """
    times: dict[str, float] = {}
    for frame in target.frames:
        if frame.capture.started_at is None:
            continue
        half = (frame_exposure_s(frame.capture.exposure_s) or 0.0) / 2.0
        times[target._frame_subject_id(frame)] = frame.capture.started_at.timestamp() + half
    return times


def target_direction(target: Target) -> tuple[float, float] | None:
    """Read a target's position in degrees.

    Parameters
    ----------
    target : `Target`
        The library target.

    Returns
    -------
    direction : `tuple` [`float`, `float`] or `None`
        Right ascension and declination, or ``None`` when the target's
        position is not known or is unverified.
    """
    if target.sky is None or target.sky_unverified:
        return None
    return float(target.sky.ra.deg), float(target.sky.dec.deg)


def times_and_directions(
    targets: Iterable[Target],
) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    """Give the time and the direction of every light frame of some targets.

    Parameters
    ----------
    targets : `Iterable` [`Target`]
        The library targets.

    Returns
    -------
    epochs, directions : `tuple`
        The middle of each frame's exposure and the (right ascension,
        declination) it points at, both by frame subject id. A frame of a
        target with no usable position has a time and no direction.
    """
    epochs: dict[str, float] = {}
    directions: dict[str, tuple[float, float]] = {}
    for target in targets:
        direction = target_direction(target)
        for frame_id, epoch in frame_times(target).items():
            epochs[frame_id] = epoch
            if direction is not None:
                directions[frame_id] = direction
    return epochs, directions


def dominant_setting(observations: Sequence[FrameObservation]) -> CaptureSetting | None:
    """Find the capture setting with the most exposure time.

    Parameters
    ----------
    observations : `Sequence` [`FrameObservation`]
        The frames.

    Returns
    -------
    setting : `CaptureSetting` or `None`
        The setting, or ``None`` when no frame has an exposure time. A tie
        goes to the setting met first.
    """
    totals: dict[CaptureSetting, float] = defaultdict(float)
    for observation in observations:
        totals[observation.capture_setting] += observation.capture_setting.exposure_s or 0.0
    totals = {setting: seconds for setting, seconds in totals.items() if seconds}
    return max(totals, key=lambda setting: totals[setting]) if totals else None


def build_target_observations(
    target: Target, rows: Sequence[QualityMeasurement], settings: Mapping[int, CaptureSetting]
) -> list[FrameObservation]:
    """Turn a target's frame rows into one observation per frame.

    Parameters
    ----------
    target : `Target`
        The target; its frame records give the times, and its position gives
        the direction.
    rows : `Sequence` [`QualityMeasurement`]
        The target's stored rows.
    settings : `Mapping` [`int`, `CaptureSetting`]
        The capture settings by id.

    Returns
    -------
    observations : `list` [`FrameObservation`]
        The frames.
    """
    return frame_observations_from_measurements(rows, settings, *times_and_directions([target]))


# -----------------------------------------------------------------------------
# The site
# -----------------------------------------------------------------------------


def stored_site(butler: Any, config: Any, notes: list[str] | None = None) -> SiteProfile:
    """Read the observing site without storing anything.

    The configured location wins when it is set. A stored default profile
    is the fallback for a configuration with no location. It once shadowed
    the configuration (the copy came out Denver while the configuration said
    45.76 N, -110.74 E), so the configuration is read first now.

    Parameters
    ----------
    butler : `DiskButler`
        The storage layer.
    config : `AppConfiguration`
        The configuration, for the site.
    notes : `list` [`str`], optional
        Where to add a remark when the stored profile and the configuration
        disagree.

    Returns
    -------
    site : `SiteProfile`
        The configured site (keeping the stored profile's name, seeing and
        avoidance zones when there is one), else the stored default site,
        else one built from the Denver fallback (with a warning in the log).
    """
    stored = butler.get("site_profile", {"id": DEFAULT_SITE_PROFILE_ID})
    configured = configured_observer_location(config)
    if configured is None:
        if stored is not None:
            return stored
        configured = resolve_site_location(config)
    elif stored is not None:
        differs = (
            abs(stored.latitude_deg - configured["latitude"]) > resolve_parameter(SITE_AGREEMENT_DEG).value
            or abs(stored.longitude_deg - configured["longitude"])
            > resolve_parameter(SITE_AGREEMENT_DEG).value
        )
        if differs and notes is not None:
            notes.append(
                f"The stored site profile ({stored.latitude_deg:.2f}, {stored.longitude_deg:.2f}) disagrees "
                f"with the configured location ({configured['latitude']:.2f}, "
                f"{configured['longitude']:.2f}). "
                "The configured location was used."
            )
        return stored.model_copy(
            update={
                "latitude_deg": configured["latitude"],
                "longitude_deg": configured["longitude"],
                "elevation_m": configured["elevation"],
            }
        )
    return SiteProfile(
        id=DEFAULT_SITE_PROFILE_ID,
        name="Default Site",
        latitude_deg=configured["latitude"],
        longitude_deg=configured["longitude"],
        elevation_m=configured["elevation"],
    )


# -----------------------------------------------------------------------------
# What the whole library knows
# -----------------------------------------------------------------------------


class _IncompleteReadError(Exception):
    """A read of a camera's frames failed in part.

    Raised inside the cache builder so the cache keeps nothing, and caught by
    `LibraryInputs.camera_observations`, which uses the partial result once.

    Parameters
    ----------
    observations : `list` [`FrameObservation`]
        What could be read.
    """

    def __init__(self, observations: list[FrameObservation]) -> None:
        """Hold the partial result."""
        super().__init__("The frames of a camera could only be read in part.")
        self.observations = observations


@dataclass
class LibraryInputs:
    """What the whole library knows about the equipment, read once and kept.

    A sky model needs the frames of every target taken with a camera. They are
    read the first time they are asked for, and kept for the life of this
    object (one run).

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    butler : `DiskButler`
        The storage layer, for the site.
    config : `AppConfiguration`
        The configuration, for the telescopes and the site.
    known_site : `SiteProfile`, optional
        A site the caller already has. It is used instead of reading one.
    now : `float`, optional
        The moment that decides which observing night is not finished yet, as
        seconds since the Unix epoch. Defaults to the present, read each time
        it is needed.

    Attributes
    ----------
    notes : `list` [`str`]
        Remarks made while reading, such as a missing site.
    """

    astrometrics: Any
    butler: Any
    config: Any
    known_site: SiteProfile | None = None
    notes: list[str] = field(default_factory=list)
    now: float | None = None
    _targets: dict[str, Target] | None = field(default=None, init=False, repr=False)
    _observations: dict[str, list[FrameObservation]] = field(default_factory=dict, init=False, repr=False)
    _rows: dict[str, list[QualityMeasurement]] = field(default_factory=dict, init=False, repr=False)
    _models: dict[str, tuple[SkyModel | None, str | None]] = field(
        default_factory=dict, init=False, repr=False
    )
    _camera_versions: dict[tuple[str, str], tuple[str | int, ...] | None] = field(
        default_factory=dict, init=False, repr=False
    )
    _site: SiteProfile | None = field(default=None, init=False, repr=False)
    _photometry_target_ids: frozenset[str] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        """Take a site the caller gave."""
        self._site = self.known_site

    @property
    def site(self) -> SiteProfile:
        """The observing site, read once and never stored.

        Returns
        -------
        site : `SiteProfile`
            The site. When none is stored, the note says where it came from.
        """
        if self._site is None:
            self._site = stored_site(self.butler, self.config, self.notes)
            if self.butler.get("site_profile", {"id": DEFAULT_SITE_PROFILE_ID}) is None:
                source = (
                    "the configuration"
                    if configured_observer_location(self.config) is not None
                    else "the built-in default site (Denver), because the configuration names none"
                )
                self.notes.append(
                    f"No observing site is stored, so the site was taken from {source}. "
                    "Altitudes, airmass and the Moon's place depend on it."
                )
        return self._site

    def targets_with_photometry(self) -> frozenset[str]:
        """List the targets that photometry has been run on, once.

        Returns
        -------
        target_ids : `frozenset` [`str`]
            The ids of the targets with a stored photometry run.
        """
        if self._photometry_target_ids is None:
            rows = self.astrometrics.quality.records.query(metric=PHOTOMETRY_RUN_METRIC)
            self._photometry_target_ids = frozenset(
                row.subject.target_id for row in rows if row.subject.target_id
            )
        return self._photometry_target_ids

    def targets(self) -> dict[str, Target]:
        """List the library's targets once.

        Returns
        -------
        targets : `dict` [`str`, `Target`]
            The targets by id.
        """
        if self._targets is None:
            self._targets = {target.id: target for target in self.astrometrics.targets.query().items}
        return self._targets

    def target(self, target_id: str) -> Target | None:
        """Find one target, from the listing when it has been read.

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        target : `Target` or `None`
            The target, or ``None`` when the library has none by that id or
            the lookup failed. A failed lookup leaves a note, so the read it
            belongs to counts as incomplete and is not kept.
        """
        if self._targets is not None:
            return self._targets.get(target_id)
        try:
            return self.astrometrics.targets.get(target_id)
        except NotFoundError:
            return None
        except (AstrometricsError, OSError, sqlite3.Error) as error:
            self.notes.append(f"The target {target_id} could not be read: {error}")
            return None

    @property
    def unfinished_night_id(self) -> str:
        """Name the observing night that is not finished yet.

        The camera-wide inputs (`camera_observations` and the sky model) read
        only the frames of nights before this one, because they describe what
        the camera usually does and a night in progress is not representative.
        """
        return observing_night_id(time.time() if self.now is None else self.now)

    def camera_rows(self, camera: str) -> list[QualityMeasurement]:
        """Read the sky rate rows of a camera's frames.

        Only finished nights are read. A frame of the night in progress
        (`unfinished_night_id`) is left out. So is a frame row with no night,
        because it may be from tonight.

        Parameters
        ----------
        camera : `str`
            The camera name.

        Returns
        -------
        rows : `list` [`QualityMeasurement`]
            The newest row of each frame.
        """
        if camera not in self._rows:
            rows: list[QualityMeasurement] = []
            try:
                rows.extend(
                    self.astrometrics.quality.records.query(
                        metric=SKY_RATE_METRIC, level="frame", camera=camera, library_only=True
                    )
                )
            except (AstrometricsError, sqlite3.Error) as error:
                self.notes.append(f"The library's sky rates for {camera} could not be read: {error}")
            unfinished = self.unfinished_night_id
            self._rows[camera] = [
                row
                for row in rows
                if row.subject.observing_night_id is not None and row.subject.observing_night_id < unfinished
            ]
        return self._rows[camera]

    def camera_observations(self, camera: str) -> list[FrameObservation]:
        """Build an observation for every library frame of a camera.

        Only finished nights are read: frames of the night in progress
        (`unfinished_night_id`) are left out.

        Parameters
        ----------
        camera : `str`
            The camera name.

        Returns
        -------
        observations : `list` [`FrameObservation`]
            One for each frame with a sky rate row. Their
            times and directions are filled in from the frame records of their
            targets.
        """
        if camera not in self._observations:
            try:
                library = str(self.config.get_library_path())
            except AttributeError, OSError, TypeError, ValueError:
                library = None
            if library is None:
                observations = self._read_camera_observations(camera)
            else:
                try:
                    # The observations are frozen records, so the cache hands
                    # out the same ones; the list is copied below.
                    observations = _CAMERA_OBSERVATIONS_CACHE.get_or_build(
                        ("camera_observations", library, camera),
                        lambda: self.camera_data_version(camera),
                        lambda: self._read_camera_observations(camera, keep_only_complete=True),
                        copy_result=False,
                    )
                except _IncompleteReadError as incomplete:
                    observations = incomplete.observations
            self._observations[camera] = list(observations)
        return self._observations[camera]

    def camera_data_version(self, camera: str) -> str | None:
        """Work out the version of the data a camera's sky model reads.

        Parameters
        ----------
        camera : `str`
            The camera name.

        Returns
        -------
        version : `str` or `None`
            The science library's opaque version of the camera's data
            (``quality.records.get_camera_data_version`` with
            ``before_night``). It changes when a measurement of a finished
            night or a calibration record of this camera is written, and not
            when a frame of the night in progress or another camera's record
            is. `None` when it cannot be read. It is read once for each
            camera and night in the life of this object.
        """
        night = self.unfinished_night_id
        key = (camera, night)
        if key not in self._camera_versions:
            # One object serves one run, so the version is read once for it,
            # and the sky model and the camera's frames both use that reading.
            self._camera_versions[key] = library_data_version(
                lambda: self.astrometrics.quality.records.get_camera_data_version(
                    camera=camera, before_night=night
                ),
                f"camera {camera}",
            )
        return self._camera_versions[key]

    def _read_camera_observations(
        self, camera: str, *, keep_only_complete: bool = False
    ) -> list[FrameObservation]:
        """Read the observations of a camera's frames from the library.

        Parameters
        ----------
        camera : `str`
            The camera name.
        keep_only_complete : `bool`, optional
            When true and a read failed (a note was added), raise
            `_IncompleteReadError` with the partial result, so the cache keeps
            nothing.

        Returns
        -------
        observations : `list` [`FrameObservation`]
            One for each frame with a sky rate row.

        Raises
        ------
        _IncompleteReadError
            If ``keep_only_complete`` is true and a read failed.
        """
        notes_before = len(self.notes)
        rows = self.camera_rows(camera)
        ids = sorted({row.subject.capture_setting_id for row in rows if row.subject.capture_setting_id})
        settings = (
            {
                stored.id: stored.setting
                for stored in self.astrometrics.quality.records.get_capture_settings(ids)
            }
            if ids
            else {}
        )
        owners = (
            self.target(target_id)
            for target_id in sorted({row.subject.target_id for row in rows if row.subject.target_id})
        )
        epochs, directions = times_and_directions(owner for owner in owners if owner is not None)
        observations = frame_observations_from_measurements(rows, settings, epochs, directions)
        if keep_only_complete and len(self.notes) > notes_before:
            raise _IncompleteReadError(observations)
        return observations

    def sky_model_for(
        self, setting: CaptureSetting, exclude_nights: Collection[str] = ()
    ) -> tuple[SkyModel | None, str | None]:
        """Fit the sky model of a capture setting's equipment key.

        Parameters
        ----------
        setting : `CaptureSetting`
            The capture setting.
        exclude_nights : `Collection` [`str`], optional
            Nights whose frames are left out of the fit, for a leave-one-out
            check. A model fitted without nights is kept apart from the
            model fitted with every night.

        Returns
        -------
        model, reason : `tuple`
            The model, or ``None`` and the reason there is none.
        """
        key = equipment_key(setting)
        excluded = tuple(sorted(set(exclude_nights)))
        model_key = key if not excluded else f"{key}|without:{','.join(excluded)}"
        if model_key not in self._models:
            site = self.site
            try:
                cache_key = (
                    "sky_model",
                    str(self.config.get_library_path()),
                    model_key,
                    site.latitude_deg,
                    site.longitude_deg,
                    site.elevation_m,
                )
            except AttributeError, OSError, TypeError, ValueError:
                cache_key = None
            # The fit reads every frame of the camera in the library, so it is
            # the same for every target and is kept until its camera changes.
            version = None if cache_key is None else (lambda: self.camera_data_version(setting.camera))

            def fit() -> tuple[SkyModel | None, str | None]:
                """Fit the model, leaving out the nights asked for.

                Returns
                -------
                model, reason : `tuple`
                    The model, or ``None`` and the reason there is none.
                """
                if not excluded:
                    return self._fit_sky_model(setting, key)
                return self._fit_sky_model(setting, key, frozenset(excluded))

            self._models[model_key] = _SKY_MODEL_CACHE.get_or_build(cache_key, version, fit)
        return self._models[model_key]

    def _fit_sky_model(
        self, setting: CaptureSetting, key: str, exclude_nights: frozenset[str] = frozenset()
    ) -> tuple[SkyModel | None, str | None]:
        """Fit the sky model of an equipment key from the camera's frames.

        Parameters
        ----------
        setting : `CaptureSetting`
            A capture setting of the equipment, which names the camera.
        key : `str`
            The equipment key of `setting`.
        exclude_nights : `frozenset` [`str`], optional
            Nights to leave out of the fit.

        Returns
        -------
        model, reason : `tuple`
            The model, or ``None`` and the reason there is none.
        """
        samples = [
            SkyRateSample(
                frame_id=observation.frame_id,
                night_id=observation.night_id,
                epoch_seconds=observation.epoch_seconds,
                ra_deg=observation.ra_deg,
                dec_deg=observation.dec_deg,
                sky_rate_e_per_s_per_px=observation.sky_rate_e_per_s_per_px,
            )
            for observation in self.camera_observations(setting.camera)
            if equipment_key(observation.capture_setting) == key
            and observation.night_id is not None
            and observation.night_id not in exclude_nights
            and observation.epoch_seconds is not None
            and observation.ra_deg is not None
            and observation.dec_deg is not None
            and observation.sky_rate_e_per_s_per_px
        ]
        site = self.site
        try:
            outcome = fit_sky_model(samples, key, site.latitude_deg, site.longitude_deg, site.elevation_m)
        except ValueError as error:
            return None, f"The sky model could not be fitted: {error}"
        return outcome.model, outcome.reason

    def all_sky_models(self) -> tuple[dict[str, SkyModel], list[str]]:
        """Fit a sky model for each piece of equipment in the library.

        Returns
        -------
        models, unavailable : `tuple`
            The fitted models by equipment key, and one sentence for each key
            that could not be fitted, with the reason.
        """
        representatives: dict[str, CaptureSetting] = {}
        for setting in (
            stored.setting for stored in self.astrometrics.quality.records.get_capture_settings()
        ):
            representatives.setdefault(equipment_key(setting), setting)
        models: dict[str, SkyModel] = {}
        unavailable: list[str] = []
        for key, setting in sorted(representatives.items()):
            model, reason = self.sky_model_for(setting)
            if model is not None:
                models[key] = model
            else:
                unavailable.append(f"{key}: {reason}")
        return models, unavailable


__all__ = [
    "DEFAULT_SITE_PROFILE_ID",
    "LibraryInputs",
    "build_target_observations",
    "dominant_setting",
    "frame_exposure_s",
    "frame_times",
    "stored_site",
    "target_direction",
    "times_and_directions",
]
