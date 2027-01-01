"""Data saving and loading tools.

This file defines how the program interacts with the database and files,
following a standard pattern so different parts of the code don't have to
worry about where the data actually lives.
"""

import json
import logging
import math
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from astrometricslib._internal.drivers.library_tables import (
    BEST_CLASS_PROBABILITY_QUERY,
    OTHER_NAMES_QUERY,
    STAR_RECORD_COLUMNS,
    StackReference,
    StarStore,
    TargetStarResults,
    TargetStore,
    open_library_database,
)
from astrometricslib._internal.drivers.library_tables import _refresh_star_columns as refresh_star_columns
from astrometricslib._internal.drivers.library_tables import coerce_float as _coerce_float
from astrometricslib._internal.drivers.library_tables import split_target_ids as _split_target_ids
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.saved_stars import note_saved_stars
from astrometricslib.foundation.storage.butler import Butler as _GenericButler
from astrometricslib.foundation.storage.butler import DatasetSpec
from astrometricslib.foundation.storage.data_versions import (
    STARS_KIND,
    TARGETS_KIND,
    bump_data_version,
    get_target_document_signs,
    read_data_versions,
)

# Declares this module's own public surface. Without it, sphinx-automodapi
# documents every imported name too, which is what produced the
# "stub file not found" warnings for re-exports and typing helpers.
__all__ = [
    "POSITION_ONLY_STAR_ID_PREFIX",
    "STAR_RECORD_COLUMNS",
    "UNRESOLVED_DETECTION_ID",
    "AbstractCatalogAccess",
    "CatalogAccess",
    "FrameSelector",
    "StarPosition",
    "StarSummary",
    "holds_measurements",
]

logger = logging.getLogger(__name__)

UNRESOLVED_DETECTION_ID = re.compile(r":Star_\d+$")
"""The end of the id photometry gives each point source it finds in a single
frame: the session id (``"{target}:{night}:{gain}:{offset}"``) joined with
``":Star_<n>"``. These detections are kept in the star catalog, but they are
working records, not real catalog stars. One imaging session can leave
thousands of them."""


class FrameSelector(BaseModel):
    """The fields that say which frames are meant.

    These are the properties used to pick frames out of the
    library by hand -- which target, which role, which camera -- so the
    code asking for data never has to know where that data is stored.

    Despite selecting frames of the sky, none of these fields is a sky
    position: `target` names an object, not a right ascension and
    declination.

    Attributes
    ----------
    target : `str`, optional
        Astronomical target name, e.g. "M 81". Default `None`.
    role : `str`, optional
        Frame role, e.g. LIGHT, DARK, FLAT, BIAS. Default `None`.
    camera : `str`, optional
        Camera sensor identifier. Default `None`.
    telescope : `str`, optional
        Telescope optics identifier. Default `None`.
    filter : `FilterType`, optional
        Filter type enum. Default `None`.
    exposure_s : `float`, optional
        Exposure duration in seconds. Default `None`.
    gain : `int`, optional
        Gain setting, or the ISO of a DSLR. Default `None`.
    sequence_id : `int`, optional
        Frame sequence index. Default `None`.
    path : `str`, optional
        Optional physical path override. Default `None`.
    """

    target: str | None = Field(default=None, description="Astronomical target name, e.g. M 81")
    role: str | None = Field(default=None, description="Frame role, e.g. LIGHT, DARK, FLAT, BIAS")
    camera: str | None = Field(default=None, description="Camera sensor identifier")
    telescope: str | None = Field(default=None, description="Telescope optics identifier")
    filter: FilterType | None = Field(default=None, description="Filter type enum")
    exposure_s: float | None = Field(default=None, description="Exposure duration in seconds")
    gain: int | None = Field(default=None, description="Gain setting, or the ISO of a DSLR")
    sequence_id: int | None = Field(default=None, description="Frame sequence index")
    path: str | None = Field(default=None, description="Optional physical path override")


POSITION_ONLY_STAR_ID_PREFIX = "FIELD_J"
"""Marks a star known only by where it sits, with no catalog identity.

When plate solving finds a star that no catalog can name, the pipeline
mints an id out of the star's own measured position (see Step 3 of
`pipelines/astrometry/star_identifier.py`), so the id begins with this
prefix. Two solves of the same physical star scatter by a fraction of an
arcsecond and therefore mint two different ids, which is why these stars
are the ones that need matching by position rather than by name.
"""


class StarSummary(BaseModel):
    """The handful of facts about a star that a listing needs.

    A full `StellarObject` carries every measurement ever made of a star
    -- its spectra, its light curve, every identification attempt. A
    list of stars to scroll through needs almost none of that, and
    reading it all back for a catalog of a quarter million stars is slow
    enough to see. This is what a listing actually reads instead.
    """

    id: str
    name: str = ""
    right_ascension: float | None = None
    declination: float | None = None
    target_ids: list[str] = Field(default_factory=list)
    has_spectra: bool = False
    has_photometry: bool = False
    # Filled in by `list_star_summaries` and `list_stars_in_region`. A star
    # with no known brightness or spectral type keeps the defaults.
    magnitude: float | None = None
    spectral_type: str = ""


class StarPosition(BaseModel):
    """Where one star sits on the sky, and which targets it belongs to.

    Used when the only question is "what has already been recorded near
    this spot?", which needs coordinates and an id and nothing else.
    """

    id: str
    right_ascension: float
    declination: float
    target_ids: list[str] = Field(default_factory=list)


# A circle on the sky is searched by first cutting out a box that surely
# contains it, using the database's sorted columns, and then checking each
# star in the box against the circle. The box is made a hair larger than the
# circle so a star sitting exactly on the edge is never lost to rounding.
# 1e-6 degrees is about 0.004 arcseconds, far below any position we store.
_BOX_MARGIN_DEGREES = 1e-6

_FULL_CIRCLE_DEGREES = 360.0


def _region_search_box(
    ra_degrees: float, dec_degrees: float, radius_degrees: float
) -> tuple[tuple[float, float], list[tuple[float, float]] | None]:
    """Work out a box on the sky that contains a circle.

    Declination (up/down) is easy: the box is the circle's center plus and
    minus its radius. Right ascension (left/right) is harder for two
    reasons. Lines of equal right ascension squeeze together near the
    poles, so a circle there spans more right ascension than its radius.
    And right ascension wraps around from 360 back to 0, so a circle near
    that seam needs two ranges.

    Parameters
    ----------
    ra_degrees : `float`
        Right ascension of the circle's center, in degrees.
    dec_degrees : `float`
        Declination of the circle's center, in degrees.
    radius_degrees : `float`
        Radius of the circle, in degrees.

    Returns
    -------
    dec_range : `tuple` [`float`, `float`]
        Lowest and highest declination in the box.
    ra_ranges : `list` [`tuple` [`float`, `float`]] or `None`
        Right ascension ranges of the box, one or two of them. `None`
        means the circle reaches a pole or is so wide that every right
        ascension must be searched.
    """
    radius = min(radius_degrees, 180.0) + _BOX_MARGIN_DEGREES
    dec_range = (max(dec_degrees - radius, -90.0), min(dec_degrees + radius, 90.0))
    if dec_degrees + radius >= 90.0 or dec_degrees - radius <= -90.0:
        return dec_range, None

    # For a circle that does not reach a pole, the widest it gets in right
    # ascension is asin(sin(radius) / cos(dec)). The formula only works
    # while that ratio is below 1, which the pole check above guarantees.
    half_width_degrees = math.degrees(
        math.asin(math.sin(math.radians(radius)) / math.cos(math.radians(dec_degrees)))
    )
    if half_width_degrees >= 180.0:
        return dec_range, None

    ra_low = ra_degrees - half_width_degrees
    ra_high = ra_degrees + half_width_degrees
    if ra_low < 0.0:
        return dec_range, [(ra_low + _FULL_CIRCLE_DEGREES, _FULL_CIRCLE_DEGREES), (0.0, ra_high)]
    if ra_high >= _FULL_CIRCLE_DEGREES:
        return dec_range, [(ra_low, _FULL_CIRCLE_DEGREES), (0.0, ra_high - _FULL_CIRCLE_DEGREES)]
    return dec_range, [(ra_low, ra_high)]


def _angular_separation_degrees(
    ra_degrees: float, dec_degrees: float, other_ra_degrees: np.ndarray, other_dec_degrees: np.ndarray
) -> np.ndarray:
    """Measure the angle on the sky from one point to many points.

    Uses the haversine formula, which stays accurate for very small angles
    where the simpler cosine formula loses digits.

    Parameters
    ----------
    ra_degrees, dec_degrees : `float`
        The single point, in degrees.
    other_ra_degrees, other_dec_degrees : `numpy.ndarray`
        The many points, in degrees.

    Returns
    -------
    separation_degrees : `numpy.ndarray`
        The angle from the single point to each of the many points.
    """
    ra_radians = math.radians(ra_degrees)
    dec_radians = math.radians(dec_degrees)
    other_ra_radians = np.radians(other_ra_degrees)
    other_dec_radians = np.radians(other_dec_degrees)
    half_dec_difference = np.sin((other_dec_radians - dec_radians) / 2.0)
    half_ra_difference = np.sin((other_ra_radians - ra_radians) / 2.0)
    haversine = (
        half_dec_difference**2 + math.cos(dec_radians) * np.cos(other_dec_radians) * half_ra_difference**2
    )
    return np.degrees(2.0 * np.arcsin(np.sqrt(np.clip(haversine, 0.0, 1.0))))


_KNOWN_MAGNITUDE_SQL = (
    "(typeof(magnitude) IN ('real', 'integer') AND magnitude >= ? AND magnitude != 0 AND magnitude < 1e308)"
)
"""SQL for "the magnitude is a real catalog magnitude" (finite, at least the
brightest catalog magnitude, not zero). Takes the brightest magnitude once."""

_UNRESOLVED_DETECTION_SQL = (
    "NOT (length(rtrim(id, '0123456789')) < length(id) AND substr(rtrim(id, '0123456789'), -6) = ':Star_')"
)
"""SQL for "the id is not a single-frame photometry detection"."""

_STAR_ROW_COLUMNS = [
    "id",
    "name",
    "ra",
    "dec",
    "target_id",
    "has_spectra",
    "has_photometry",
    "magnitude",
    "spectral_type",
    "variable",
    "emission",
]
"""The indexed columns `CatalogAccess.query_star_rows` filters, orders and
reads. ``data_json`` is never among them: the two names it gives a page are
read after the page is cut (`CatalogAccess._add_other_names`)."""


def _useful_order_sql(target_id: str | None) -> tuple[str, list[Any]]:
    """Build the SQL ``ORDER BY`` text of the "useful" star order.

    Parameters
    ----------
    target_id : `str` or `None`
        The target the listing is scoped to; `None` when it has none, so no
        star counts as the target's own star.

    Returns
    -------
    order_sql : `str`
        The text: the target's own star first (its name or id equals the
        target id, ignoring case), then stars with a spectrum, then real
        catalog names, then the brightest catalog magnitude, then id.
    values : `list`
        The values for the ``?`` marks of the text, in order.
    """
    from astrometricslib.models.stellar_source import BRIGHTEST_CATALOG_MAGNITUDE

    # The prefix and the magnitude limit are fixed constants of this
    # library, so they are written into the text.
    known_in_order = _KNOWN_MAGNITUDE_SQL.replace("?", repr(float(BRIGHTEST_CATALOG_MAGNITUDE)))
    own_star_sql = ""
    values: list[Any] = []
    if target_id:
        own_star_sql = "(NOT (lower(COALESCE(name, '')) = lower(?) OR lower(id) = lower(?))), "
        values = [target_id, target_id]
    order_sql = (
        own_star_sql + "(COALESCE(has_spectra, 0) = 0), "
        f"(substr(id, 1, {len(POSITION_ONLY_STAR_ID_PREFIX)}) = '{POSITION_ONLY_STAR_ID_PREFIX}'), "
        f"(NOT {known_in_order}), "
        f"CASE WHEN {known_in_order} THEN magnitude ELSE 0.0 END, id"
    )
    return order_sql, values


def _summary_from_row(row: dict[str, Any]) -> StarSummary:
    """Build a star summary from one row of the summary columns.

    Returns
    -------
    summary : `StarSummary`
        The star's short form.
    """
    return StarSummary(
        id=row["id"],
        name=row["name"] or "",
        right_ascension=row["ra"],
        declination=row["dec"],
        target_ids=_split_target_ids(row["target_id"]),
        has_spectra=bool(row["has_spectra"]),
        has_photometry=bool(row["has_photometry"]),
        magnitude=_coerce_float(row["magnitude"]),
        spectral_type=row["spectral_type"] or "",
    )


_DATASET_VERSION_KINDS = {
    "target_catalog": TARGETS_KIND,
    "target_record": TARGETS_KIND,
    "stellar_catalog": STARS_KIND,
}
"""The write counter (see `data_versions`) counting each dataset type."""


class AbstractCatalogAccess(ABC):
    """The blueprint for how data is loaded and saved."""

    @abstractmethod
    def get(self, dataset_type: str, selector: dict[str, Any]) -> Any:
        """Load a specific piece of data.

        Parameters
        ----------
        dataset_type : `str`
            What kind of data to load (like "target_catalog" or "raw_frame").
        selector : `dict`
            Information to help find the exact piece of data.

        Returns
        -------
        dataset : `Any`
            The loaded data.
        """
        pass

    @abstractmethod
    def put(self, obj: Any, dataset_type: str, selector: dict[str, Any]) -> None:
        """Save a piece of data.

        Parameters
        ----------
        obj : `Any`
            The data to save.
        dataset_type : `str`
            What kind of data this is.
        selector : `dict`
            Information to help store the data in the right place.
        """
        pass

    @abstractmethod
    def exists(self, dataset_type: str, selector: dict[str, Any]) -> bool:
        """Check if a specific piece of data exists without loading it.

        Parameters
        ----------
        dataset_type : `str`
            What kind of data to check for.
        selector : `dict`
            Information identifying the data.

        Returns
        -------
        exists : `bool`
            True if the data exists, False if not.
        """
        pass

    @abstractmethod
    def get_local_path(self, dataset_type: str, selector: dict[str, Any]) -> str:
        """Get the actual file path on the hard drive for this data.

        Parameters
        ----------
        dataset_type : `str`
            What kind of data to find the path for.
        selector : `dict`
            Information identifying the data.

        Returns
        -------
        path : `str`
            The full file path.
        """
        pass

    def query_star_rows(
        self,
        *,
        target_id: str | None = None,
        text: str | None = None,
        class_letters: Sequence[str] | None = None,
        variable: bool | None = None,
        emission: bool | None = None,
        feature: str | None = None,
        has_photometry: bool | None = None,
        has_spectra: bool | None = None,
        magnitude_max: float | None = None,
        circle: tuple[float, float, float] | None = None,
        order: str = "id",
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[int, list[dict[str, Any]]] | None:
        """Answer the public star query from the indexed columns alone.

        The default cannot, and returns `None`.

        Parameters
        ----------
        target_id : `str`, optional
            Only stars of this target.
        text : `str`, optional
            Only stars whose id or name contains this text, ignoring case.
        class_letters : `~collections.abc.Sequence` [`str`], optional
            Only stars whose measured type starts with one of these letters.
        variable, emission : `bool`, optional
            Only stars that are (or are not) variable or emission-line stars.
        feature : `str`, optional
            Only stars whose best spectrum shows this line as detected or
            possible: a short name from ``STAR_FEATURE_NAMES`` in
            ``library_tables`` (the ``star_features`` table).
        has_photometry, has_spectra : `bool`, optional
            Only stars with (or without) that data.
        magnitude_max : `float`, optional
            Only stars with a real catalog magnitude at or below this.
        circle : `tuple` [`float`, `float`, `float`], optional
            Right ascension, declination and radius, in degrees.
        order : `str`, optional
            ``"id"`` or ``"useful"``.
        limit : `int`, optional
            Most rows in the page; 0 returns none, only the count.
        offset : `int`, optional
            Rows to skip before the page.

        Returns
        -------
        answer : `tuple` [`int`, `list` [`dict`]] or `None`
            How many stars match and the page's rows, or `None` when this
            storage cannot answer.
        """
        return None

    @abstractmethod
    def list_star_summaries(
        self, target_id: str | None = None, limit: int | None = None
    ) -> list[StarSummary]:
        """List stars in short form, without loading their full records.

        Parameters
        ----------
        target_id : `str`, optional
            Only stars belonging to this target. Every star when
            omitted.
        limit : `int`, optional
            At most this many stars. Every match when omitted.

        Returns
        -------
        summaries : `list` [`StarSummary`]
            One summary per matching star.
        """
        pass

    @abstractmethod
    def list_stars_in_region(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_range: tuple[float, float] | None = None,
    ) -> list[StarSummary]:
        """List the stars inside a circle on the sky, in short form.

        Parameters
        ----------
        ra_degrees : `float`
            Right ascension of the circle's center, in degrees.
        dec_degrees : `float`
            Declination of the circle's center, in degrees.
        radius_degrees : `float`
            Radius of the circle, in degrees.
        magnitude_range : `tuple` [`float`, `float`], optional
            Lowest and highest magnitude to keep, ends included. Stars
            with no saved magnitude are left out. Every star is kept when
            omitted.

        Returns
        -------
        summaries : `list` [`StarSummary`]
            One summary, with brightness and spectral type filled in, per
            star whose position is inside the circle.
        """
        pass

    @abstractmethod
    def list_position_only_stars(self, target_id: str | None = None) -> list[StarPosition]:
        """List the stars known only by position, with their coordinates.

        Only stars whose id carries `POSITION_ONLY_STAR_ID_PREFIX` and
        that have usable coordinates are returned -- the ones that can
        be matched to each other by position.

        Parameters
        ----------
        target_id : `str`, optional
            Only stars belonging to this target. Every star when
            omitted.

        Returns
        -------
        positions : `list` [`StarPosition`]
            One entry per position-only star.
        """
        pass

    # The methods below are ordinary (not abstract) so that a simple
    # stand-in for a database, such as the ones tests use, keeps working
    # without writing them. These versions read the whole catalog through
    # `get` and so are slow on a real library; `CatalogAccess` replaces every
    # one of them with a query that touches only the rows it needs.

    def get_by_ids(self, dataset_type: str, ids: list[str]) -> list[Any]:
        """Load only the records with the given ids.

        Parameters
        ----------
        dataset_type : `str`
            The kind of data to load (like "stellar_catalog").
        ids : `list` [`str`]
            The ids to look for.

        Returns
        -------
        records : `list`
            The records that were found, in no particular order.
        """
        wanted_ids = set(ids)
        return [record for record in self.get(dataset_type, {}) if record.id in wanted_ids]

    def remove_stale_spectra(self, saved_stars: list[Any]) -> int:
        """Remove spectrum rows a run did not save again (library use only).

        Parameters
        ----------
        saved_stars : `list` [`StellarObject`]
            The stars the run saved, with the spectra it wrote. Only the
            stacks of those spectra are cleaned; other stacks stay.

        Returns
        -------
        removed : `int`
            How many spectrum rows were removed. The spectrum files stay.
        """
        return self._stars().remove_stale_spectra(saved_stars)

    def count_light_curve_stars(self, target_id: str, job_id: str) -> int | None:
        """Count a target's stars with light-curve points made by one job.

        Parameters
        ----------
        target_id : `str`
            The target.
        job_id : `str`
            The job.

        Returns
        -------
        count : `int` or `None`
            The number of stars, or `None` when this storage cannot answer.
        """
        return None

    def count_light_curve_stars_of_older_runs(
        self, target_id: str, pipeline_version: str, job_id: str
    ) -> int:
        """Count a target's stars with points of an older photometry method.

        A point is older when it was not made by `job_id` and the job that
        made it recorded no photometry result of `pipeline_version`.

        Parameters
        ----------
        target_id : `str`
            The target whose frames the points are on.
        pipeline_version : `str`
            The photometry pipeline version of this run.
        job_id : `str`
            This run's job, empty when it has none.

        Returns
        -------
        count : `int`
            The number of stars, 0 when this storage cannot answer.
        """
        return 0

    def count_spectra_of_job(self, job_id: str) -> int | None:
        """Count the saved spectra that one job made.

        Parameters
        ----------
        job_id : `str`
            The job.

        Returns
        -------
        count : `int` or `None`
            The number of spectra, or `None` when this storage cannot answer.
        """
        return None

    def delete_light_curve_rows(self, star_id: str, target_id: str, frame_paths: Sequence[str]) -> int:
        """Remove a star's light-curve points of some frames of a target.

        Parameters
        ----------
        star_id : `str`
            The star.
        target_id : `str`
            The target the frames belong to.
        frame_paths : `~collections.abc.Sequence` [`str`]
            The frames' paths.

        Returns
        -------
        removed : `int`
            How many points were removed.
        """
        raise NotImplementedError("This catalog access does not store light-curve rows.")

    def write_stack_detections(self, stack: StackReference, table: Any) -> int:
        """Replace the detection rows of one stack (library use only).

        Parameters
        ----------
        stack : `StackReference`
            The stack the detections belong to.
        table : `astropy.table.QTable`
            One row per detected star (see `StarStore.write_stack_detections`).
            The stars must already be saved.

        Returns
        -------
        row_count : `int`
            The number of rows written.
        """
        raise NotImplementedError("This catalog access does not store stack detections.")

    def write_light_curve_rows(
        self,
        star_id: str,
        columns: Any,
        *,
        light_curve_meta: dict[str, Any] | None = None,
        replaced_frames: Sequence[tuple[str, str]] = (),
    ) -> int:
        """Write light-curve rows of one saved star (library use only).

        Parameters
        ----------
        star_id : `str`
            The star's id. The star must already be saved.
        columns : `~collections.abc.Mapping` or `astropy.timeseries.TimeSeries`
            The rows by column name (see `StarStore.write_light_curve_rows`).
        light_curve_meta : `dict`, optional
            New table metadata to keep with the star.
        replaced_frames : `~collections.abc.Sequence` [`tuple`], optional
            ``(target_id, frame_path)`` of frames measured again, whose
            earlier rows go in the same transaction.

        Returns
        -------
        row_count : `int`
            The number of rows written.
        """
        raise NotImplementedError("This catalog access does not store light-curve rows.")

    def list_star_ids(self) -> list[str]:
        """List the id of every star in the catalog.

        Returns
        -------
        star_ids : `list` [`str`]
            One id per star.
        """
        return [summary.id for summary in self.list_star_summaries()]

    def read_star_radii(self, ids: list[str]) -> dict[str, float | None]:
        """Read the saved star radius (``radius_px``) of some stars.

        Parameters
        ----------
        ids : `list` [`str`]
            The star ids to look for.

        Returns
        -------
        radii : `dict` [`str`, `float` or `None`]
            Each star found with `None`: a stand-in keeps no stack detections,
            so it holds no radius.
        """
        return {record.id: None for record in self.get_by_ids("stellar_catalog", ids)}

    def best_class_probabilities(self, ids: list[str]) -> dict[str, float | None]:
        """Give the probability of each star's measured spectral class.

        The value is read from the star's best spectrum, the same one that
        gives the star's ``spectral_type`` column, so the two always agree.
        The database looks the stars up by their keys, so a page of stars
        costs a few milliseconds.

        Parameters
        ----------
        ids : `list` [`str`]
            The star ids to look up.

        Returns
        -------
        probabilities : `dict` [`str`, `float` or `None`]
            The probability (0 to 1) of each star found; `None` when the star
            has no spectrum or its best spectrum has no probability.
        """
        probabilities: dict[str, float | None] = {}
        if not ids or not os.path.exists(self._database_path()):
            return probabilities
        self._stars().ensure_ready()
        connection = open_library_database(self._database_path(), read_only=True)
        try:
            rows = connection.execute(BEST_CLASS_PROBABILITY_QUERY, (json.dumps(list(ids)),))
            for row_id, probability in rows:
                probabilities[row_id] = None if probability is None else float(probability)
        finally:
            connection.close()
        return probabilities

    def existing_star_ids(self, ids: list[str]) -> set[str]:
        """Say which of the given star ids are in the catalog.

        Parameters
        ----------
        ids : `list` [`str`]
            The star ids to look for.

        Returns
        -------
        found_ids : `set` [`str`]
            The subset of `ids` that has a star record.
        """
        return set(ids) & set(self.list_star_ids())

    def find_star_ids_by_name(self, name: str) -> list[str]:
        """Find the ids of stars whose id or name equals `name`, ignoring case.

        Parameters
        ----------
        name : `str`
            The id or name to look for.

        Returns
        -------
        star_ids : `list` [`str`]
            The ids of every matching star.
        """
        if not name:
            return []
        wanted_name = name.lower()
        matching_ids = [
            summary.id
            for summary in self.list_star_summaries()
            if summary.id == name or (summary.name and summary.name.lower() == wanted_name)
        ]
        if matching_ids:
            return matching_ids
        return [
            record.id
            for record in self.get_by_ids("stellar_catalog", self.list_star_ids())
            if record.catalog is not None
            and any(alias.lower() == wanted_name for alias in record.catalog.aliases)
        ]


def holds_measurements(stellar_object: Any) -> bool:
    """Tell whether a star record holds a measurement of a run.

    A star holds a measurement when it has light-curve rows or a spectrum
    (loaded, or stored in the library for a star whose parts are not loaded
    yet). Photometry and spectroscopy use this to save only the stars they
    measured. It does not limit what the library keeps: every detected star
    is a star record.

    Parameters
    ----------
    stellar_object : `StellarObject` or `None`
        The record to test.

    Returns
    -------
    holds : `bool`
        `True` when the record has a light curve or a spectrum.
    """
    if stellar_object is None:
        return False
    return stellar_object._holds_part("light_curve") or stellar_object._holds_part("spectra")


class CatalogAccess(AbstractCatalogAccess):
    """Loads and saves data using this computer's own disk.

    Handles both database records (like the star catalog) and image
    files (like FITS frames). Code that asks for data goes through here
    and never has to know which of the two it is getting, or where on
    disk it sits.
    """

    def __init__(self, config: Any = None) -> None:
        """Set up the CatalogAccess.

        Parameters
        ----------
        config : `AppConfiguration`, optional
            The application settings. If not provided, it will use the
            default settings.
        """
        if config is None:
            from astrometricslib.foundation.config import get_configuration

            config = get_configuration()
        self.config = config
        self._generic = self._build_generic_butler(config)

    def get_dataset_version(self, dataset_type: str) -> int | None:
        """Report how many writes `dataset_type` has had, by any program.

        A caller that wants to know whether a dataset has changed since it
        last looked -- e.g. a cache deciding whether to redo an expensive
        scan -- can keep the number it saw last time and compare it to this
        one, instead of re-reading the whole dataset or guessing from a
        timer. Every `put`, `merge_and_record`, and `delete_by_ids` call on
        `dataset_type` counts as one write.

        The count is kept in the library database next to the data (see
        `astrometricslib.foundation.storage.data_versions`), so it also sees a
        write made by a different program, such as a maintenance script, and
        it keeps counting across restarts. A write made by raw SQL that does
        not count itself is not seen.

        Parameters
        ----------
        dataset_type : `str`
            The kind of data to check (e.g. "stellar_catalog").

        Returns
        -------
        version : `int` or `None`
            The number of writes counted for `dataset_type`. It is 0 for a
            dataset that has not been written. `None` when the database
            cannot be read at the moment: the version is unknown, and the
            caller must not keep an answer that depends on it.
        """
        kind = _DATASET_VERSION_KINDS.get(dataset_type)
        if kind is None:
            return 0
        versions = read_data_versions(os.path.join(str(self.config.get_library_path()), "astrometrics.db"))
        if versions is None:
            return None
        return versions.get(kind, 0)

    def get_document_signs(self, dataset_type: str) -> dict[str, tuple[int, str]] | None:
        """Give a short value for each stored record that changes with it.

        A caller that holds the records already can compare these values with
        the ones it saw last time and read again only the records whose value
        changed. Only the targets have such values (see
        `astrometricslib.foundation.storage.data_versions.get_target_document_signs`).

        Parameters
        ----------
        dataset_type : `str`
            The kind of data (only ``"target_catalog"`` is supported).

        Returns
        -------
        signs : `dict` [`str`, `tuple` [`int`, `str`]] or `None`
            For each record id, ``(revision, str(revision))``, in
            the order a full read of the table gives the records. `None` when
            the kind has no such values or the database could not be read;
            the caller must then read every record.
        """
        if dataset_type != "target_catalog":
            return None
        return get_target_document_signs(self.config)

    @staticmethod
    def _build_generic_butler(config: Any) -> _GenericButler:
        """Build the query helper for the star table's columns.

        The star rows are written only by `StarStore`. The generic butler
        answers the queries that read the star table's own columns (listing,
        counting, searching), which never parse a record.

        Parameters
        ----------
        config : `AppConfiguration`
            The application settings.

        Returns
        -------
        butler : `Butler`
            The query helper.
        """
        from astrometricslib.models.stellar_source import StellarObject

        return _GenericButler(
            config,
            db_name="astrometrics.db",
            specs={
                "stellar_catalog": DatasetSpec(
                    table_name="stellar_objects",
                    data_version_kind=STARS_KIND,
                    model_class=StellarObject,
                    extra_column_types={
                        "target_id": "TEXT",
                        "name": "TEXT",
                        "ra": "REAL",
                        "dec": "REAL",
                        "magnitude": "REAL",
                        "has_spectra": "INTEGER",
                        "has_photometry": "INTEGER",
                        "spectral_type": "TEXT",
                        "variable": "INTEGER",
                        "emission": "INTEGER",
                    },
                ),
            },
        )

    def _database_path(self) -> str:
        """Give the library database file.

        Returns
        -------
        path : `str`
            ``astrometrics.db`` in the library folder.
        """
        return os.path.join(str(self.config.get_library_path()), "astrometrics.db")

    def _stacks_path(self) -> str | None:
        """Give the stacks folder, where spectrum files live.

        Returns
        -------
        path : `str` or `None`
            The folder, or `None` when the settings name none.
        """
        getter = getattr(self.config, "get_stacks_path", None)
        if getter is None:
            return None
        try:
            return str(getter())
        except OSError, ValueError, TypeError, AttributeError:
            return None

    def _targets(self) -> TargetStore:
        """Give the store of targets, frames and stacks.

        Returns
        -------
        store : `TargetStore`
            The store for this library's database.
        """
        return TargetStore(self._database_path())

    def _stars(self) -> StarStore:
        """Give the store of stars, light curves and spectra.

        Returns
        -------
        store : `StarStore`
            The store for this library's database and stacks folder.
        """
        return StarStore(self._database_path(), self._stacks_path())

    def _star_rows(self) -> _GenericButler:
        """Give the star-column query helper, after checking the layout.

        Returns
        -------
        butler : `Butler`
            The query helper. The database is checked to be in the version 2
            layout first (a new library gets its tables), so the helper never
            creates a table of its own.
        """
        if os.path.exists(self._database_path()):
            self._stars().ensure_ready()
        return self._generic

    def get(self, dataset_type: str, selector: dict[str, Any]) -> Any:
        """Load data from the database or hard drive.

        Parameters
        ----------
        dataset_type : `str`
            What to load. Options include "target_catalog", "stellar_catalog",
            "raw_frame", or "stacked_image".
        selector : `dict`
            Information identifying exactly what to load.

        Returns
        -------
        dataset : `Any`
            The requested data.

        Raises
        ------
        InvalidArgumentError
            If a data type it doesn't recognize is requested.
        """
        if dataset_type == "target_catalog":
            return self._targets().load()
        elif dataset_type == "stellar_catalog":
            # Reads every star from the database into new objects each time,
            # and keeps none of them. It used to keep the list in a cache
            # here, but every write emptied that cache, each `CatalogAccess`
            # had its own, and `put` filled it with whatever list it was
            # handed -- so a busy backend held several full copies (about
            # 2.8 GB each on a 274,000-star library) and was killed for
            # running out of memory. The database is the one copy of the
            # catalog. Ask for only what is needed: `list_star_summaries`,
            # `list_stars_in_region`, `get_by_ids`, `list_star_ids` and
            # `existing_star_ids`.
            return self._stars().get_all()

        elif dataset_type == "raw_frame" or dataset_type == "stacked_image":
            path = self.get_local_path(dataset_type, selector)
            from astrometricslib._internal.drivers.image import AstrometricsImage

            return AstrometricsImage(path)
        else:
            raise InvalidArgumentError(f"Unknown dataset type: {dataset_type}")

    def put(self, obj: Any, dataset_type: str, selector: dict[str, Any]) -> None:
        """Save data to the database or hard drive.

        Parameters
        ----------
        obj : `Any`
            The data to save.
        dataset_type : `str`
            What kind of data this is (e.g., "target_catalog").
        selector : `dict`
            Information on where to store the data (currently unused here).

        Raises
        ------
        InvalidArgumentError
            If an unsupported data type is being saved.
        """
        if dataset_type == "target_catalog":
            self._targets().replace_all(obj)
        elif dataset_type == "target_record":
            # Only what changed since the target was read is written, so a
            # stale copy does not undo another program's changes.
            self._targets().save([obj])
        elif dataset_type == "stellar_catalog":
            self._stars().replace_all(obj)
        else:
            raise InvalidArgumentError(f"Write operation not supported on dataset type: {dataset_type}")

    def merge_and_record(
        self,
        dataset_type: str,
        objects: list[Any],
        merge_function: Callable[[Any | None, Any], Any],
    ) -> None:
        """Update existing records safely without overwriting other changes.

        This loads the current data, applies your changes using a
        `merge_function`, and saves it back. It locks the database so
        two programs don't accidentally overwrite each other.

        Parameters
        ----------
        dataset_type : `str`
            The kind of data to update (e.g., "stellar_catalog").
        objects : `list`
            The new data to add or update.
        merge_function : `Callable`
            A function that knows how to combine the old data with the new
            data. It may give `None` to save nothing for a record.

        Raises
        ------
        InvalidArgumentError
            If the dataset type isn't supported for merging.

        Notes
        -----
        A detected star is a star record, so every merged record is saved. The
        merge rule may still give `None` to leave a saved row as it is.
        """
        if dataset_type not in ("stellar_catalog", "target_catalog"):
            raise InvalidArgumentError(f"merge_and_record is not supported for dataset type: {dataset_type}")

        if not objects:
            return
        if dataset_type == "stellar_catalog":
            self._stars().save(objects, merge_function)
            note_saved_stars(star.id for star in objects)
        else:
            self._targets().save(objects, merge_function)

    def write_stack_detections(self, stack: StackReference, table: Any) -> int:
        """Replace the detection rows of one stack (library use only).

        Parameters
        ----------
        stack : `StackReference`
            The stack the detections belong to.
        table : `astropy.table.QTable`
            One row per detected star (see `StarStore.write_stack_detections`).
            The stars must already be saved.

        Returns
        -------
        row_count : `int`
            The number of rows written.
        """
        return self._stars().write_stack_detections(stack, table)

    def write_light_curve_rows(
        self,
        star_id: str,
        columns: Any,
        *,
        light_curve_meta: dict[str, Any] | None = None,
        replaced_frames: Sequence[tuple[str, str]] = (),
    ) -> int:
        """Write light-curve rows of one saved star (library use only).

        Parameters
        ----------
        star_id : `str`
            The star's id. The star must already be saved.
        columns : `~collections.abc.Mapping` or `astropy.timeseries.TimeSeries`
            The rows by column name (see `StarStore.write_light_curve_rows`).
        light_curve_meta : `dict`, optional
            New table metadata to keep with the star.

        Returns
        -------
        row_count : `int`
            The number of rows written.
        """
        return self._stars().write_light_curve_rows(
            star_id, columns, light_curve_meta=light_curve_meta, replaced_frames=replaced_frames
        )

    def count_light_curve_stars(self, target_id: str, job_id: str) -> int:
        """Count a target's stars with light-curve points made by one job.

        See `AbstractCatalogAccess.count_light_curve_stars`.

        Returns
        -------
        count : `int`
            The number of stars.
        """
        # CROSS JOIN keeps SQLite on the target's stars, not on every point.
        return self._count(
            "SELECT COUNT(DISTINCT m.star_key) FROM star_targets t CROSS JOIN photometry_measurements m "
            "ON m.star_key = t.star_key WHERE t.target_id = ? AND m.job_id = ?",
            (target_id, job_id),
        )

    def count_light_curve_stars_of_older_runs(
        self, target_id: str, pipeline_version: str, job_id: str
    ) -> int:
        """Count a target's stars with points of an older photometry method.

        See `AbstractCatalogAccess.count_light_curve_stars_of_older_runs`.

        Returns
        -------
        count : `int`
            The number of stars.
        """
        recorded = self._count(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?", ("quality_measurements",)
        )
        if not recorded:
            return self._count(
                "SELECT COUNT(DISTINCT m.star_key) FROM targets t JOIN frames f USING (target_key) "
                "JOIN photometry_measurements m ON m.frame_key = f.frame_key "
                "WHERE t.id = ? AND COALESCE(m.job_id, '') != ?",
                (target_id, job_id),
            )
        return self._count(
            "SELECT COUNT(DISTINCT m.star_key) FROM targets t JOIN frames f USING (target_key) "
            "JOIN photometry_measurements m ON m.frame_key = f.frame_key "
            "WHERE t.id = ? AND COALESCE(m.job_id, '') != ? "
            "AND COALESCE(m.job_id, '') NOT IN (SELECT q.job_id FROM quality_measurements q "
            "WHERE q.target_id = ? AND q.pipeline_version = ? AND q.job_id IS NOT NULL "
            "AND q.metric LIKE 'photometry.%')",
            (target_id, job_id, target_id, pipeline_version),
        )

    def count_spectra_of_job(self, job_id: str) -> int:
        """Count the saved spectra that one job made.

        See `AbstractCatalogAccess.count_spectra_of_job`.

        Returns
        -------
        count : `int`
            The number of spectra.
        """
        return self._count("SELECT COUNT(*) FROM spectra WHERE generated_by_job_id = ?", (job_id,))

    def _count(self, query: str, values: tuple[str, ...]) -> int:
        """Run one counting query on the library database.

        Parameters
        ----------
        query : `str`
            A query that gives one number.
        values : `tuple` [`str`, ...]
            Its values.

        Returns
        -------
        count : `int`
            The number, 0 when there is no database yet.
        """
        if not os.path.exists(self._database_path()):
            return 0
        connection = self._stars()._connect_for_read()
        try:
            return int(connection.execute(query, values).fetchone()[0])
        finally:
            connection.close()

    def delete_light_curve_rows(self, star_id: str, target_id: str, frame_paths: Sequence[str]) -> int:
        """Remove a star's light-curve points of some frames of a target.

        The star's point count and flag are set from the rows that remain.
        See `AbstractCatalogAccess.delete_light_curve_rows`.

        Returns
        -------
        removed : `int`
            How many points were removed.
        """
        connection = self._stars()._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            found = connection.execute(
                "SELECT star_key FROM stellar_objects WHERE id = ?", (star_id,)
            ).fetchone()
            if found is None:
                connection.rollback()
                return 0
            star_key = int(found[0])
            removed = connection.execute(
                "DELETE FROM photometry_measurements WHERE star_key = ? AND frame_key IN ("
                "SELECT f.frame_key FROM frames f JOIN targets t USING (target_key) "
                "WHERE t.id = ? AND f.path IN (SELECT value FROM json_each(?)))",
                (star_key, target_id, json.dumps(sorted(frame_paths))),
            ).rowcount
            if removed:
                refresh_star_columns(connection, star_key, refresh_features=False)
                bump_data_version(connection, STARS_KIND)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        return removed

    def rename_star(self, old_id: str, new_id: str, new_name: str) -> bool:
        """Rename a saved star in place, keeping its spectra and light curve.

        Parameters
        ----------
        old_id : `str`
            The id the star is saved under now.
        new_id : `str`
            The id to save it under.
        new_name : `str`
            The display name to save with it.

        Returns
        -------
        renamed : `bool`
            `True` when the row now has `new_id`; `False` when there is no
            row under `old_id` or a row already has `new_id`.
        """
        return self._stars().rename(old_id, new_id, new_name)

    def list_star_results(self, star_id: str) -> tuple[bool, list[str | None]]:
        """List what is stored for one star, for its delete.

        Parameters
        ----------
        star_id : `str`
            The star's id.

        Returns
        -------
        has_light_curve : `bool`
            `True` when the star has light-curve points.
        spectrum_files : `list` [`str` or `None`]
            The file of each spectrum. See `StarStore.list_results`.
        """
        return self._stars().list_results(star_id)

    def list_target_star_results(self, target_id: str) -> TargetStarResults:
        """List what deleting a target with its results takes from the stars.

        Parameters
        ----------
        target_id : `str`
            The target's id.

        Returns
        -------
        results : `TargetStarResults`
            See `TargetStore.list_star_results`.
        """
        return self._targets().list_star_results(target_id)

    def delete_target_with_results(self, target_id: str) -> None:
        """Delete a target's rows with everything measured on it.

        Parameters
        ----------
        target_id : `str`
            The target's id. See `TargetStore.delete_with_results`.
        """
        self._targets().delete_with_results(target_id)

    def delete_by_ids(self, dataset_type: str, ids: list[str]) -> None:
        """Delete specific records from the database using their IDs.

        Parameters
        ----------
        dataset_type : `str`
            The kind of data to delete from.
        ids : `list` of `str`
            The specific IDs to remove.

        Raises
        ------
        InvalidArgumentError
            If the dataset type isn't supported for deleting.
        """
        if dataset_type not in ("stellar_catalog", "target_catalog"):
            raise InvalidArgumentError(f"delete_by_ids is not supported for dataset type: {dataset_type}")

        if dataset_type == "stellar_catalog":
            self._stars().delete(list(ids))
        else:
            self._targets().delete(list(ids))

    def get_by_ids(self, dataset_type: str, ids: list[str]) -> list[Any]:
        """Load only specific records from the database instead of everything.

        Parameters
        ----------
        dataset_type : `str`
            The kind of data to load.
        ids : `list` of `str`
            The specific IDs to look for.

        Returns
        -------
        rows : `list`
            The records that were found.

        Raises
        ------
        InvalidArgumentError
            If the dataset type has no records.
        """
        if dataset_type == "target_catalog":
            return self._targets().load(ids) if ids else []
        if dataset_type == "stellar_catalog":
            return self._stars().get_by_ids(ids)
        raise InvalidArgumentError(f"get_by_ids is not supported for dataset type: {dataset_type}")

    def list_star_ids(self) -> list[str]:
        """List the id of every star, reading nothing but the id column.

        Returns
        -------
        star_ids : `list` [`str`]
            One id per star.
        """
        return [row["id"] for row in self._star_rows().list_projected("stellar_catalog", ["id"])]

    def read_star_radii(self, ids: list[str]) -> dict[str, float | None]:
        """Read the saved star radius (``radius_px``) of some stars.

        The radius comes from the star's ``stack_detections`` rows, so no
        stored record is parsed. A star found in several stacks gives the
        radius of the newest one.

        Parameters
        ----------
        ids : `list` [`str`]
            The star ids to look for.

        Returns
        -------
        radii : `dict` [`str`, `float` or `None`]
            The radius in pixels of each star found, `None` when it has none.
        """
        radii: dict[str, float | None] = {}
        if not ids or not os.path.exists(self._database_path()):
            return radii
        self._stars().ensure_ready()
        connection = open_library_database(self._database_path(), read_only=True)
        try:
            # The ids go in as one JSON list, so any number of them is one
            # query with one parameter. A star found in several stacks gives
            # the radius of the newest stack (the highest stack key), which
            # comes last.
            rows = connection.execute(
                "SELECT s.id, d.radius_px FROM stellar_objects s "
                "LEFT JOIN stack_detections d ON d.star_key = s.star_key "
                "WHERE s.id IN (SELECT value FROM json_each(?)) ORDER BY d.stack_key",
                (json.dumps(list(ids)),),
            )
            for row in rows:
                if row[1] is not None or row[0] not in radii:
                    radii[row[0]] = float(row[1]) if row[1] is not None else None
        finally:
            connection.close()
        return radii

    def existing_star_ids(self, ids: list[str]) -> set[str]:
        """Say which of the given star ids are in the catalog.

        Parameters
        ----------
        ids : `list` [`str`]
            The star ids to look for.

        Returns
        -------
        found_ids : `set` [`str`]
            The subset of `ids` that has a star record.
        """
        return self._star_rows().existing_ids("stellar_catalog", ids)

    def find_star_ids_by_name(self, name: str) -> list[str]:
        """Find the ids of stars whose id or name equals `name`, ignoring case.

        The database narrows the search to names that contain `name`, and
        the exact comparison happens afterwards, so only a handful of rows
        are ever read.

        Parameters
        ----------
        name : `str`
            The id or name to look for.

        Returns
        -------
        star_ids : `list` [`str`]
            The ids of every matching star.
        """
        if not name:
            return []
        wanted_name = name.lower()
        candidate_rows = self._star_rows().list_projected(
            "stellar_catalog", ["id", "name"], like={"name": name}
        )
        matching_ids = [
            row["id"] for row in candidate_rows if row["name"] and row["name"].lower() == wanted_name
        ]
        # A star matches by its id even when its stored name differs.
        matching_ids.extend(
            found_id for found_id in self.existing_star_ids([name]) if found_id not in matching_ids
        )
        if not matching_ids:
            matching_ids = self._find_star_ids_by_alias(name)
        return matching_ids

    def _find_star_ids_by_alias(self, name: str) -> list[str]:
        """Find the ids of stars that list `name` among their aliases.

        A star saved under its Gaia number keeps its older SIMBAD id (such
        as ``HD 183912``) as an alias, so a search by that id still finds
        it. The database narrows the rows to records that contain the name;
        this reads every record's text once, so it runs only when no id or
        name matched.

        Parameters
        ----------
        name : `str`
            The name to look for.

        Returns
        -------
        star_ids : `list` [`str`]
            The ids of every star with an alias equal to `name`, ignoring
            case.
        """
        wanted_name = name.lower()
        candidate_rows = self._star_rows().list_projected(
            "stellar_catalog", ["id", "data_json"], like={"data_json": name}
        )
        matching_ids = []
        for row in candidate_rows:
            try:
                aliases = (json.loads(row["data_json"]).get("catalog") or {}).get("aliases") or []
            except TypeError, ValueError, AttributeError:
                continue
            if any(str(alias).lower() == wanted_name for alias in aliases):
                matching_ids.append(row["id"])
        return matching_ids

    def list_star_summaries(
        self, target_id: str | None = None, limit: int | None = None
    ) -> list[StarSummary]:
        """List stars in short form, without loading their full records.

        Reads only the indexed columns, so a star's stored JSON is never
        parsed. On a real 270,450-star catalog that is the difference
        between roughly 0.7 seconds and 26 seconds.

        Parameters
        ----------
        target_id : `str`, optional
            Only stars belonging to this target. Every star when
            omitted.
        limit : `int`, optional
            At most this many stars. Every match when omitted. Because
            the database narrows by substring and the exact check
            happens afterwards, a limited request can return slightly
            fewer stars than asked for.

        Returns
        -------
        summaries : `list` [`StarSummary`]
            One summary per matching star.
        """
        rows = self._star_rows().list_projected(
            "stellar_catalog",
            [
                "id",
                "name",
                "ra",
                "dec",
                "target_id",
                "has_spectra",
                "has_photometry",
                "magnitude",
                "spectral_type",
            ],
            like={"target_id": target_id} if target_id else None,
            limit=limit,
        )
        summaries = []
        for row in rows:
            target_ids = _split_target_ids(row["target_id"])
            if target_id and target_id not in target_ids:
                continue
            summaries.append(_summary_from_row(row))
        return summaries

    def query_star_rows(
        self,
        *,
        target_id: str | None = None,
        text: str | None = None,
        class_letters: Sequence[str] | None = None,
        variable: bool | None = None,
        emission: bool | None = None,
        feature: str | None = None,
        has_photometry: bool | None = None,
        has_spectra: bool | None = None,
        magnitude_max: float | None = None,
        circle: tuple[float, float, float] | None = None,
        order: str = "id",
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Answer the public star query inside the database.

        Every filter is a condition on an indexed column (the star's targets
        come from the ``star_targets`` table), so no star's stored record is
        decoded. Single-frame photometry detections are never listed. A circle
        is cut out with the declination and right-ascension index first and
        then checked exactly, so a query with a circle reads the rows of the
        box around it and no others. The count of a query without a circle
        is made by the database; the page is not read when ``limit`` is 0.
        A circle, or search text with letters that are not ASCII (SQLite
        changes the case of ASCII letters only), is checked in Python on the
        rows the other filters keep.

        Parameters
        ----------
        target_id : `str`, optional
            Only stars of this target.
        text : `str`, optional
            Only stars whose id or name contains this text, ignoring case.
        class_letters : `~collections.abc.Sequence` [`str`], optional
            Only stars whose measured spectral type starts with one of these
            capital letters.
        variable, emission : `bool`, optional
            Only stars that are (or are not) variable or emission-line stars.
        feature : `str`, optional
            Only stars whose best spectrum shows this line as detected or
            possible: a short name from ``STAR_FEATURE_NAMES`` in
            ``library_tables`` (the ``star_features`` table).
        has_photometry, has_spectra : `bool`, optional
            Only stars with (or without) that data.
        magnitude_max : `float`, optional
            Only stars with a real catalog magnitude at or below this.
        circle : `tuple` [`float`, `float`, `float`], optional
            Right ascension, declination and radius, in degrees. Stars with
            no position are left out, and so is a star exactly at 0, 0
            (the "no position" placeholder).
        order : `str`, optional
            ``"id"`` or ``"useful"`` (see `_useful_order_sql`).
        limit : `int`, optional
            Most rows in the page, or `None` for every match. 0 returns no
            rows.
        offset : `int`, optional
            Rows to skip before the page.

        Returns
        -------
        answer : `tuple` [`int`, `list` [`dict`]]
            How many stars match and the page's rows (the indexed columns,
            ``class_probability`` of the star's best spectrum, ``aliases``
            and ``gaia_source_id``).
        """
        from astrometricslib.models.stellar_source import BRIGHTEST_CATALOG_MAGNITUDE

        conditions = [_UNRESOLVED_DETECTION_SQL]
        values: list[Any] = []
        if target_id:
            conditions.append("star_key IN (SELECT star_key FROM star_targets WHERE target_id = ?)")
            values.append(target_id)
        needle = (text or "").strip().lower()
        # SQLite changes the case of ASCII letters only, so text with other
        # letters is matched in Python on the rows the other filters keep.
        python_needle = needle if needle and not needle.isascii() else ""
        if needle and not python_needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            conditions.append("(id LIKE ? ESCAPE '\\' OR COALESCE(name, '') LIKE ? ESCAPE '\\')")
            values.extend([f"%{escaped}%", f"%{escaped}%"])
        if class_letters is not None:
            marks = ",".join("?" * len(class_letters))
            conditions.append(f"spectral_type != '' AND upper(substr(spectral_type, 1, 1)) IN ({marks})")
            values.extend(class_letters)
        for column, wanted in (("variable", variable), ("emission", emission)):
            if wanted is not None:
                conditions.append(f"{column} = ?")
                values.append(int(wanted))
        if feature is not None:
            conditions.append("star_key IN (SELECT star_key FROM star_features WHERE feature = ?)")
            values.append(feature)
        for column, wanted in (("has_spectra", has_spectra), ("has_photometry", has_photometry)):
            if wanted is not None:
                conditions.append(f"(COALESCE({column}, 0) != 0) = ?")
                values.append(int(wanted))
        if magnitude_max is not None:
            conditions.append(f"{_KNOWN_MAGNITUDE_SQL} AND magnitude <= ?")
            values.extend([BRIGHTEST_CATALOG_MAGNITUDE, magnitude_max])
        if circle is not None:
            ra_degrees, dec_degrees, radius_degrees = circle
            dec_range, ra_ranges = _region_search_box(ra_degrees, dec_degrees, radius_degrees)
            conditions.append("dec BETWEEN ? AND ?")
            values.extend(dec_range)
            if ra_ranges is not None:
                conditions.append("(" + " OR ".join("ra BETWEEN ? AND ?" for _ in ra_ranges) + ")")
                for ra_range in ra_ranges:
                    values.extend(ra_range)
        where_sql = " AND ".join(conditions)
        order_sql, order_values = _useful_order_sql(target_id) if order == "useful" else ("id", [])

        rows_access = self._star_rows()
        if circle is None and not python_needle:
            if limit == 0:
                return rows_access.count_where("stellar_catalog", where_sql, values), []
            rows = rows_access.select_where(
                "stellar_catalog",
                _STAR_ROW_COLUMNS,
                where_sql,
                values + order_values,
                order_sql,
                limit,
                offset,
            )
            self._add_class_probabilities(rows)
            self._add_other_names(rows)
            if offset == 0 and (limit is None or len(rows) < limit):
                # The page already holds every match, so a second pass over
                # the table only to count them would repeat the same work.
                return len(rows), rows
            return rows_access.count_where("stellar_catalog", where_sql, values), rows

        rows = rows_access.select_where(
            "stellar_catalog", _STAR_ROW_COLUMNS, where_sql, values + order_values, order_sql
        )
        if python_needle:
            rows = [
                row
                for row in rows
                if python_needle in row["id"].lower() or python_needle in (row["name"] or "").lower()
            ]
        if circle is not None and rows:
            star_ras = np.array([row["ra"] for row in rows], dtype=float)
            star_decs = np.array([row["dec"] for row in rows], dtype=float)
            separations = _angular_separation_degrees(ra_degrees, dec_degrees, star_ras, star_decs)
            # Both coordinates being zero means "no position saved yet".
            inside = (separations <= radius_degrees) & (np.abs(star_ras) + np.abs(star_decs) > 0.0)
            rows = [row for row, is_inside in zip(rows, inside, strict=True) if is_inside]
        end = len(rows) if limit is None else offset + limit
        page = rows[offset:end]
        self._add_class_probabilities(page)
        self._add_other_names(page)
        return len(rows), page

    def _add_other_names(self, rows: list[dict[str, Any]]) -> None:
        """Add ``aliases`` and ``gaia_source_id`` to each row of a page.

        Both are read for the whole page in one query.

        Parameters
        ----------
        rows : `list` [`dict`]
            The page's rows. Each gets both keys: an empty list and `None`
            when the star's record has none.
        """
        if not rows:
            return
        connection = open_library_database(self._database_path(), read_only=True)
        try:
            found = {
                row_id: (json.loads(aliases) if aliases else [], None if gaia is None else str(gaia))
                for row_id, aliases, gaia in connection.execute(
                    OTHER_NAMES_QUERY, (json.dumps([row["id"] for row in rows]),)
                )
            }
        finally:
            connection.close()
        for row in rows:
            row["aliases"], row["gaia_source_id"] = found.get(row["id"], ([], None))

    def _add_class_probabilities(self, rows: list[dict[str, Any]]) -> None:
        """Add ``class_probability`` to each row of a page of star rows.

        Parameters
        ----------
        rows : `list` [`dict`]
            The page's rows. Each gets the key, `None` when the star has no
            probability.
        """
        probabilities = self.best_class_probabilities([row["id"] for row in rows])
        for row in rows:
            row["class_probability"] = probabilities.get(row["id"])

    def list_stars_in_region(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_range: tuple[float, float] | None = None,
    ) -> list[StarSummary]:
        """List the stars inside a circle on the sky, in short form.

        Reads only the saved columns, so a star's stored JSON is never
        parsed, and uses the declination index so stars far from the
        circle are never read at all. Loading every star in full for each
        pan or zoom of the sky map took about ten seconds on a real
        270,000-star library.

        Parameters
        ----------
        ra_degrees : `float`
            Right ascension of the circle's center, in degrees.
        dec_degrees : `float`
            Declination of the circle's center, in degrees.
        radius_degrees : `float`
            Radius of the circle, in degrees.
        magnitude_range : `tuple` [`float`, `float`], optional
            Lowest and highest magnitude to keep, ends included. Stars
            with no saved magnitude are left out. Every star is kept when
            omitted. The database applies this while it searches, so a
            wide view that only wants bright stars never reads the faint
            ones at all.

        Returns
        -------
        summaries : `list` [`StarSummary`]
            One summary, with brightness and spectral type filled in, per
            star whose position is inside the circle. Stars with no
            position are left out. A star exactly at right ascension 0 and
            declination 0 is a "no position" placeholder and is left out
            too, the same as the sky map has always done.
        """
        dec_range, ra_ranges = _region_search_box(ra_degrees, dec_degrees, radius_degrees)
        columns = [
            "id",
            "name",
            "ra",
            "dec",
            "target_id",
            "has_spectra",
            "has_photometry",
            "magnitude",
            "spectral_type",
        ]
        rows: list[dict[str, Any]] = []
        for ra_range in ra_ranges if ra_ranges is not None else [None]:
            between = {"dec": dec_range}
            if ra_range is not None:
                between["ra"] = ra_range
            if magnitude_range is not None:
                between["magnitude"] = magnitude_range
            rows.extend(self._star_rows().list_projected("stellar_catalog", columns, between=between))
        if not rows:
            return []

        star_ras = np.array([row["ra"] for row in rows], dtype=float)
        star_decs = np.array([row["dec"] for row in rows], dtype=float)
        separations = _angular_separation_degrees(ra_degrees, dec_degrees, star_ras, star_decs)
        is_inside_circle = separations <= radius_degrees

        summaries = []
        for row, star_ra, star_dec, is_inside in zip(
            rows, star_ras, star_decs, is_inside_circle, strict=True
        ):
            # Both coordinates being zero means "no position saved yet".
            has_no_position = not (star_ra or star_dec)
            if not is_inside or has_no_position:
                continue
            summaries.append(
                StarSummary(
                    id=row["id"],
                    name=row["name"] or "",
                    right_ascension=float(star_ra),
                    declination=float(star_dec),
                    target_ids=_split_target_ids(row["target_id"]),
                    has_spectra=bool(row["has_spectra"]),
                    has_photometry=bool(row["has_photometry"]),
                    magnitude=row["magnitude"],
                    spectral_type=row["spectral_type"] or "",
                )
            )
        return summaries

    def list_position_only_stars(self, target_id: str | None = None) -> list[StarPosition]:
        """List the stars known only by position, with their coordinates.

        Parameters
        ----------
        target_id : `str`, optional
            Only stars belonging to this target. Every star when
            omitted.

        Returns
        -------
        positions : `list` [`StarPosition`]
            One entry per position-only star that has usable
            coordinates.
        """
        rows = self._star_rows().list_projected(
            "stellar_catalog",
            ["id", "ra", "dec", "target_id"],
            like={"target_id": target_id} if target_id else None,
        )
        positions = []
        for row in rows:
            if not row["id"].startswith(POSITION_ONLY_STAR_ID_PREFIX):
                continue
            if row["ra"] is None or row["dec"] is None:
                continue
            target_ids = _split_target_ids(row["target_id"])
            if target_id and target_id not in target_ids:
                continue
            positions.append(
                StarPosition(
                    id=row["id"],
                    right_ascension=row["ra"],
                    declination=row["dec"],
                    target_ids=target_ids,
                )
            )
        return positions

    def exists(self, dataset_type: str, selector: dict[str, Any]) -> bool:
        """Check if a file exists on the hard drive.

        Parameters
        ----------
        dataset_type : `str`
            What kind of file it is.
        selector : `dict`
            Information to build the file path.

        Returns
        -------
        exists : `bool`
            True if the file is found, False otherwise.
        """
        try:
            path = self.get_local_path(dataset_type, selector)
            return os.path.exists(path)
        except InvalidArgumentError, AttributeError, TypeError:
            # The data type has no known path, or the selector's target is
            # not text.
            return False

    def get_local_path(self, dataset_type: str, selector: dict[str, Any]) -> str:
        """Figure out where a file should be saved on the hard drive.

        Parameters
        ----------
        dataset_type : `str`
            What kind of file (e.g., "stacked_image" or "raw_frame").
        selector : `dict`
            Information about the target and what kind of frame it is.

        Returns
        -------
        path : `str`
            The full file path.

        Raises
        ------
        InvalidArgumentError
            If it doesn't know how to build a path for that data type.
        """
        if selector.get("path"):
            return selector["path"]

        target = selector.get("target", "Unknown")
        role = selector.get("role", "LIGHT").upper()

        if dataset_type == "stacked_image":
            safe_target = target.replace(" ", "_")
            return os.path.join(
                self.config.get_stacks_path(), "lights", target, f"{safe_target}_Stacked.fits"
            )
        elif dataset_type == "raw_frame":
            # Just fallback to frames root lights mapping
            return os.path.join(self.config.get_frames_path(), role.lower() + "s", target)
        else:
            raise InvalidArgumentError(
                f"Local path resolution not supported for dataset type: {dataset_type}"
            )
