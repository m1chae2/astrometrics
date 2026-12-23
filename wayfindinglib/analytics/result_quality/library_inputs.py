"""Purpose: Read what the sky model and the suggestions need from the library.

Description: The suggestions, the focus drift of a night and the sky
prediction work on the same kind of input: the capture setting of each frame,
its time and direction, the observing site, and a sky model for each piece of
equipment. This module is the one reader.

* ``stored_site``: the observing site, read without storing anything;
* ``dominant_setting``: the capture setting that holds most of the exposure;
* ``LibraryInputs``: a reader that keeps what it has read for the life of one
  run, and gives the observations of every frame, the capture settings in use
  and the sky models of the equipment.

Everything comes from the library's targets and their frames. Nothing here
writes. A missing site is rebuilt in memory from the configuration, and a note
says so.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from astrometricslib import CaptureSetting, Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.drivers import VersionedCache
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.analytics.capture_history import telescope_names
from wayfindinglib.analytics.data_versions import library_counter
from wayfindinglib.analytics.result_quality.frame_observations import (
    FrameObservation,
    equipment_key,
    target_observations,
)
from wayfindinglib.analytics.result_quality.sky_model import (
    SkyModel,
    SkyRateSample,
    fit_sky_model,
)
from wayfindinglib.data_access.site_profile_reader import configured_observer_location, resolve_site_location
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile

logger = logging.getLogger(__name__)

SKY_MODEL_CACHE_MAXIMUM_ENTRIES = 16
"""How many fitted sky models the cache keeps. A model is a few small tables,
and a library has a few cameras, so 16 is plenty. Design estimate."""

_SKY_MODEL_CACHE = VersionedCache(maximum_entries=SKY_MODEL_CACHE_MAXIMUM_ENTRIES)
"""The fitted sky models, by library, equipment key and site. Each is kept
until the frames it is fitted to change. A frame of the night in progress is
not among them."""

_OBSERVATIONS_CACHE = VersionedCache(maximum_entries=1)
"""The observations of every frame of the library, kept until a target
changes."""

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
    _models: dict[str, tuple[SkyModel | None, str | None]] = field(
        default_factory=dict, init=False, repr=False
    )
    _site: SiteProfile | None = field(default=None, init=False, repr=False)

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

    @property
    def unfinished_night_id(self) -> str:
        """Name the observing night that is not finished yet.

        The sky models read only the frames of nights before this one, because
        they describe what the camera usually does and a night in progress is
        not representative.
        """
        return observing_night_id(time.time() if self.now is None else self.now)

    @cached_property
    def telescopes(self) -> dict[str, str]:
        """The telescope's name of each stored configuration, by its id."""
        return telescope_names(self.astrometrics)

    @cached_property
    def observations(self) -> tuple[FrameObservation, ...]:
        """One observation for each frame of the library whose camera is known.

        They are kept between runs until a target or a telescope changes.
        """
        counter = library_counter(self.astrometrics, "targets")
        return _OBSERVATIONS_CACHE.get_or_build(
            str(self.astrometrics.config.get_library_path()),
            None if counter is None else (counter, tuple(sorted(self.telescopes.items()))),
            lambda: tuple(
                observation
                for target in self.targets().values()
                for observation in target_observations(target, self.telescopes)
            ),
            copy_result=False,
        )

    @cached_property
    def capture_settings(self) -> tuple[CaptureSetting, ...]:
        """Every capture setting the library's frames were taken with."""
        return tuple(dict.fromkeys(observation.capture_setting for observation in self.observations))

    def sky_samples(self, camera: str) -> dict[str, list[SkyRateSample]]:
        """Gather the measured sky of a camera's frames.

        A frame of the night in progress (`unfinished_night_id`) is left out.
        So is one with no time, no direction or no measured sky.

        Parameters
        ----------
        camera : `str`
            The camera name.

        Returns
        -------
        samples : `dict` [`str`, `list` [`SkyRateSample`]]
            The samples, by the equipment key of their setting.
        """
        unfinished = self.unfinished_night_id
        samples: dict[str, list[SkyRateSample]] = defaultdict(list)
        for observation in self.observations:
            if (
                observation.capture_setting.camera == camera
                and observation.night_id is not None
                and observation.night_id < unfinished
                and observation.epoch_seconds is not None
                and observation.ra_deg is not None
                and observation.dec_deg is not None
                and observation.sky_rate_e_per_s_per_px
            ):
                samples[equipment_key(observation.capture_setting)].append(
                    SkyRateSample(
                        frame_id=observation.frame_id,
                        night_id=observation.night_id,
                        epoch_seconds=observation.epoch_seconds,
                        ra_deg=observation.ra_deg,
                        dec_deg=observation.dec_deg,
                        sky_rate_e_per_s_per_px=observation.sky_rate_e_per_s_per_px,
                    )
                )
        return samples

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
            check.

        Returns
        -------
        model, reason : `tuple`
            The model, or ``None`` and the reason there is none.
        """
        key = equipment_key(setting)
        excluded = frozenset(exclude_nights)
        model_key = "|without:".join([key, *([",".join(sorted(excluded))] if excluded else [])])
        if model_key not in self._models:
            site = self.site
            samples = [
                sample
                for sample in self.sky_samples(setting.camera).get(key, [])
                if sample.night_id not in excluded
            ]
            self._models[model_key] = _SKY_MODEL_CACHE.get_or_build(
                (
                    str(self.astrometrics.config.get_library_path()),
                    model_key,
                    site.latitude_deg,
                    site.longitude_deg,
                    site.elevation_m,
                ),
                tuple(samples),
                lambda: self._fit_sky_model(samples, key),
            )
        return self._models[model_key]

    def _fit_sky_model(
        self, samples: Sequence[SkyRateSample], key: str
    ) -> tuple[SkyModel | None, str | None]:
        """Fit the sky model of an equipment key.

        Parameters
        ----------
        samples : `~collections.abc.Sequence` [`SkyRateSample`]
            The measured sky of the equipment's frames.
        key : `str`
            The equipment key.

        Returns
        -------
        model, reason : `tuple`
            The model, or ``None`` and the reason there is none.
        """
        site = self.site
        try:
            outcome = fit_sky_model(samples, key, site.latitude_deg, site.longitude_deg, site.elevation_m)
        except ValueError as error:
            return None, f"The sky model could not be fitted: {error}"
        return outcome.model, outcome.reason

    def all_sky_models(self) -> dict[str, SkyModel]:
        """Fit a sky model for each piece of equipment in the library.

        Returns
        -------
        models : `dict` [`str`, `SkyModel`]
            The fitted models, by equipment key. Equipment with too few
            measured nights has none.
        """
        settings = {equipment_key(setting): setting for setting in self.capture_settings}
        models = {key: self.sky_model_for(setting)[0] for key, setting in settings.items()}
        return {key: model for key, model in models.items() if model is not None}


__all__ = [
    "DEFAULT_SITE_PROFILE_ID",
    "LibraryInputs",
    "dominant_setting",
    "stored_site",
]
