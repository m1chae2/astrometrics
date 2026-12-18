"""Purpose: Read, count and change the stars of the library's star catalog.

Description: `StellarCatalog` is the public door to the star catalog. Each of
its methods is a thin wrapper of one function here, which does the work
against the catalog storage (`AbstractCatalogAccess`):

* `get_star` finds one star by id, allowing small spelling differences. The
  star carries its own spectra (`StellarObject.spectra`).
* `query_star_summaries` is the public `StellarCatalog.query`: it lists the
  stars that match some filters (a target, a patch of sky, a search text,
  a measured class, our variable and emission findings, the data they hold,
  a magnitude limit) as a `Page` of `StarSummary` rows, read from indexed
  columns without decoding any star record.
* `count_stars_by_class`, `count_stars_by_target` and
  `get_star_catalog_statistics` count stars without reading their records.
* `update_star` and `delete_star` change the catalog, and
  `find_or_create_star` finds the star at a sky position or gives a new,
  unsaved one there.

A star's light curve is the bulk of its record, so it is read only when the
caller asks for it (``include=["light_curves"]``). The filters run on the
indexed summary columns, and no star record is read for a listing. Library
code that needs whole stars lists their ids with `query_star_summaries` and
reads them with `read_stars`.
"""

import threading
import weakref
from collections.abc import Collection, Iterable
from typing import Any

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import UNRESOLVED_DETECTION_ID
from astrometricslib._internal.drivers.library_tables import STAR_FEATURE_FILTER_NAMES, split_target_ids
from astrometricslib.foundation.arguments import check_choice, check_include, check_limit
from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.models.catalog_queries import TargetStarCount
from astrometricslib.models.page import Page
from astrometricslib.models.star_catalog import SpectralClassCount, StarCatalogStatistics, StarSummary
from astrometricslib.models.stellar_source import (
    StellarObject,
    has_catalog_magnitude,
)
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.star_analysis import (
    SPECTRAL_CLASS_ALIASES,
    SPECTRAL_CLASS_LABELS,
    spectral_class_letter,
)

__all__ = [
    "STAR_INCLUDE_PARTS",
    "count_stars_by_class",
    "count_stars_by_target",
    "delete_star",
    "find_or_create_star",
    "find_star",
    "get_star",
    "get_star_catalog_statistics",
    "is_unresolved_detection",
    "query_star_summaries",
    "read_stars",
    "target_filter_id",
    "update_star",
]

STAR_INCLUDE_PARTS = ("light_curves",)
"""The heavy parts a star read can add with ``include=``."""


def is_unresolved_detection(star_id: str) -> bool:
    """Tell whether a star id belongs to a single-frame photometry detection.

    Parameters
    ----------
    star_id : `str`
        The star's id.

    Returns
    -------
    bool
        `True` when the id ends in ``":Star_<n>"``, the form photometry
        gives a point source it found in one frame. A curated catalog id
        such as ``"HD 1234"`` or ``"Star_12"`` gives `False`.
    """
    return bool(UNRESOLVED_DETECTION_ID.search(star_id))


_STAR_ID_INDEX_LOCK = threading.Lock()
_STAR_ID_INDEXES: weakref.WeakKeyDictionary[Any, tuple[int, dict[str, str]]] = weakref.WeakKeyDictionary()
"""For each catalog storage: the star catalog's write count and the map from
a spelling-free id to the first stored id that has it."""


def _spelling_free(star_id: str) -> str:
    """Strip an id to what `find_star` compares.

    That is the id without spaces, underscores or capital letters.

    Parameters
    ----------
    star_id : `str`
        A star id.

    Returns
    -------
    key : `str`
        The id in lower case without spaces and underscores.
    """
    return star_id.lower().replace(" ", "").replace("_", "")


def _spelling_free_index(storage: Any) -> dict[str, str]:
    """Give the map from spelling-free id to stored id.

    The map is rebuilt only after a write to the star catalog.

    Reading every star id takes about half a second in a library of a few
    hundred thousand stars, and the Planetarium asks for one star every ten
    seconds. The map is kept per storage, together with the star catalog's
    write count (`get_dataset_version`), and is rebuilt when that count has
    changed. A storage that cannot report the count gets a fresh map every
    time, so it never answers from stale data.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.

    Returns
    -------
    index : `dict` [`str`, `str`]
        The first stored id for each spelling-free id, in the storage's order.
    """
    get_version = getattr(storage, "get_dataset_version", None)
    version = get_version("stellar_catalog") if callable(get_version) else None
    if not isinstance(version, int):
        version = None
    with _STAR_ID_INDEX_LOCK:
        cached = _STAR_ID_INDEXES.get(storage) if version is not None else None
        if cached is not None and cached[0] == version:
            return cached[1]
    index: dict[str, str] = {}
    for candidate_id in storage.list_star_ids():
        index.setdefault(_spelling_free(candidate_id), candidate_id)
    if version is not None:
        with _STAR_ID_INDEX_LOCK:
            try:
                _STAR_ID_INDEXES[storage] = (version, index)
            except TypeError:  # a storage that cannot be weakly referenced is not cached
                pass
    return index


def _stored_star_id(storage: Any, star_id: str) -> str | None:
    """Find the stored id that a given id names.

    An exact id is tried first, which is fast. If that fails, the ids are
    compared ignoring spaces, underscores and capital letters, using a map
    of the ids that is kept until the star catalog is next written to (see
    `_spelling_free_index`). Only the id column is read.

    Returns
    -------
    stored_id : `str` or `None`
        The stored id, or `None` when no star has it.
    """
    if storage.existing_star_ids([star_id]):
        return star_id
    return _spelling_free_index(storage).get(_spelling_free(star_id))


def read_stars(storage: Any, star_ids: list[str]) -> list[StellarObject]:
    """Read some stars by their exact ids, in the order given.

    A star's light curve and spectra load on first use, so a star read here
    costs little until one of them is read.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    star_ids : `list` [`str`]
        The stored ids.

    Returns
    -------
    stars : `list` [`StellarObject`]
        The stars found, in the order of ``star_ids``. An id with no star is
        skipped.
    """
    if not star_ids:
        return []
    by_id = {star.id: star for star in storage.get_by_ids("stellar_catalog", star_ids)}
    return [by_id[star_id] for star_id in star_ids if star_id in by_id]


def find_star(storage: Any, star_id: str) -> StellarObject | None:
    """Find one star by id, with its light curve, allowing spelling slips.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    star_id : `str`
        The id to look for.

    Returns
    -------
    star : `StellarObject` or `None`
        The whole star, or `None` if there is none.
    """
    exact = storage.get_by_ids("stellar_catalog", [star_id])
    if exact:
        return exact[0]
    candidate_id = _spelling_free_index(storage).get(_spelling_free(star_id))
    if candidate_id is None:
        return None
    matches = storage.get_by_ids("stellar_catalog", [candidate_id])
    return matches[0] if matches else None


def get_star(
    storage: Any, star_id: str, *, include: Iterable[str] | None = None, required: bool = False
) -> StellarObject | None:
    """Find one star by its id, allowing small differences in spelling.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    star_id : `str`
        The star's id. Spaces, underscores and capital letters may differ
        from the stored id.
    include : `Iterable` [`str`] or `None`, optional
        Heavy parts to read too: ``"light_curves"``.
    required : `bool`, optional
        Raise instead of returning `None` when no star has the id.

    Returns
    -------
    star : `StellarObject` or `None`
        The star, or `None` when none has the id and ``required`` is
        `False`.

    Raises
    ------
    InvalidArgumentError
        If ``star_id`` is empty or an include part is unknown.
    NotFoundError
        If ``required`` is `True` and no star has the id.
    """
    check_include(include, STAR_INCLUDE_PARTS)
    if not isinstance(star_id, str) or not star_id.strip():
        raise InvalidArgumentError("star_id must be a non-empty star id.", details={"star_id": star_id})
    stored_id = _stored_star_id(storage, star_id)
    found = read_stars(storage, [stored_id]) if stored_id else []
    if not found:
        if required:
            raise NotFoundError(f"No star with id {star_id!r} in the library.", details={"star_id": star_id})
        return None
    star = found[0]
    # `get` fills every part of the record (a query leaves the light curve
    # and the spectra to load on first use).
    _ = (star.light_curve, star.spectra)
    return star


SUMMARY_ORDERS = ("id", "useful")
"""The orders `query_star_summaries` can sort stars in."""


def _near_position(near: Any) -> tuple[float, float]:
    """Read the center of a sky circle from a position or an object with one.

    Parameters
    ----------
    near : `~astropy.coordinates.SkyCoord` or `object`
        A position, or something that has one: a `Target` (``ra_deg`` and
        ``dec_deg``), or a star or star summary (``sky``).

    Returns
    -------
    ra_deg, dec_deg : `float`
        The center in ICRS degrees.

    Raises
    ------
    InvalidArgumentError
        If ``near`` is not a single position.
    """
    sky = near if isinstance(near, SkyCoord) else getattr(near, "sky", None)
    if isinstance(sky, SkyCoord):
        if not sky.isscalar:
            raise InvalidArgumentError("near must be one position, not an array of positions.")
        icrs = sky.icrs
        return float(icrs.ra.deg), float(icrs.dec.deg)
    if hasattr(near, "ra_deg") and hasattr(near, "dec_deg"):
        return float(near.ra_deg), float(near.dec_deg)
    raise InvalidArgumentError(
        "near must be a SkyCoord, or a target or star that has a position.", details={"near": repr(near)[:80]}
    )


def _class_letters(spectral_class: str) -> list[str]:
    """List the first letters of the types that belong to a class.

    Parameters
    ----------
    spectral_class : `str`
        A class letter, or a full type such as ``"G2V"``.

    Returns
    -------
    letters : `list` [`str`]
        The class letter and the older letters that stand for it (R and N
        for carbon stars).

    Raises
    ------
    InvalidArgumentError
        If the text names no class the catalog groups by.
    """
    letter = spectral_class_letter(spectral_class)
    if not letter:
        raise InvalidArgumentError(
            f"spectral_class must start with one of: {', '.join(SPECTRAL_CLASS_LABELS)}.",
            details={"spectral_class": spectral_class},
        )
    return [letter, *(old for old, new in SPECTRAL_CLASS_ALIASES.items() if new == letter)]


def _feature_name(feature: str) -> str:
    """Check a spectral line name and give it in its short form.

    Parameters
    ----------
    feature : `str`
        A line name from `STAR_FEATURE_FILTER_NAMES`; case is ignored.

    Returns
    -------
    name : `str`
        The short name as stored.

    Raises
    ------
    InvalidArgumentError
        If the name is not one of the known lines. The message lists them.
    """
    wanted = str(feature).strip().casefold()
    for name in STAR_FEATURE_FILTER_NAMES:
        if name.casefold() == wanted:
            return name
    raise InvalidArgumentError(
        f"feature must be one of {', '.join(repr(name) for name in STAR_FEATURE_FILTER_NAMES)}.",
        details={"feature": repr(feature)[:80]},
    )


def _star_summary(row: dict[str, Any]) -> StarSummary:
    """Build a star summary from one row of the indexed columns.

    Parameters
    ----------
    row : `dict` [`str`, `Any`]
        The row `query_star_rows` gives.

    Returns
    -------
    summary : `StarSummary`
        The summary. A magnitude that is not a real catalog magnitude is
        `None`.
    """
    magnitude = row["magnitude"]
    return StarSummary.model_construct(
        id=row["id"],
        name=row["name"] or "",
        ra_deg=row["ra"],
        dec_deg=row["dec"],
        magnitude=magnitude if has_catalog_magnitude(magnitude) else None,
        spectral_class=spectral_class_letter(row["spectral_type"] or "") or None,
        class_probability=row.get("class_probability"),
        variable=bool(row["variable"]),
        emission=bool(row["emission"]),
        has_photometry=bool(row["has_photometry"]),
        has_spectra=bool(row["has_spectra"]),
        target_ids=split_target_ids(row["target_id"]),
    )


def query_star_summaries(
    storage: Any,
    *,
    target_id: str | None = None,
    near: Any = None,
    radius: Any = None,
    text: str | None = None,
    spectral_class: str | None = None,
    variable: bool | None = None,
    emission: bool | None = None,
    feature: str | None = None,
    has_photometry: bool | None = None,
    has_spectra: bool | None = None,
    magnitude_max: float | None = None,
    order_by: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[StarSummary]:
    """List the stars that match some filters, as summaries.

    The database applies every filter, counts the matches and cuts the page,
    from indexed columns only, so no star record is decoded. Single-frame
    photometry detections are never listed.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    target_id : `str`, optional
        Only the stars of this target.
    near : `~astropy.coordinates.SkyCoord` or `object`, optional
        The center of a circle on the sky (see `_near_position`).
    radius : `~astropy.units.Quantity`, optional
        The circle's radius, an angle. Given with ``near``.
    text : `str`, optional
        Only stars whose id or name contains this text, ignoring case.
    spectral_class : `str`, optional
        Only stars whose best spectrum gave this class letter.
    variable, emission : `bool`, optional
        Only stars our photometry found variable, or whose best spectrum
        shows the star's own emission (`False` keeps the rest).
    feature : `str`, optional
        Only stars whose best spectrum (the highest signal-to-noise ratio)
        shows this spectral line as detected or possible. One of
        `STAR_FEATURE_FILTER_NAMES`, such as ``"H-alpha"``; case is ignored.
    has_photometry, has_spectra : `bool`, optional
        Only stars with (or without) a light curve, or a spectrum.
    magnitude_max : `float`, optional
        Only stars with a real catalog magnitude at or below this.
    order_by : `str`, optional
        ``"id"`` (the default) or ``"useful"``.
    limit : `int` or `None`, optional
        Most summaries to return; 0 returns none but still counts. `None`
        returns every match.
    offset : `int`, optional
        How many matches to skip.

    Returns
    -------
    page : `Page` [`StarSummary`]
        The summaries of the page, with ``total`` and ``next_offset``.

    Raises
    ------
    InvalidArgumentError
        If only one of ``near`` and ``radius`` is given, the radius is not
        an angle above 0, the class, line or order is unknown, or ``limit``
        or ``offset`` is out of range.
    """
    if (near is None) != (radius is None):
        raise InvalidArgumentError("A sky circle needs near and radius together.")
    circle = None
    if near is not None:
        try:
            radius_deg = float(u.Quantity(radius).to_value(u.deg))
        except (TypeError, ValueError, u.UnitConversionError) as error:
            raise InvalidArgumentError(
                "radius must be an angle such as 2 * u.deg.", details={"radius": repr(radius)[:80]}
            ) from error
        if not radius_deg > 0:
            raise InvalidArgumentError("radius must be above 0.", details={"radius": repr(radius)[:80]})
        circle = (*_near_position(near), radius_deg)
    order = order_by or "id"
    check_choice("order_by", order, SUMMARY_ORDERS)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    letters = None if spectral_class is None else _class_letters(spectral_class)
    line = None if feature is None else _feature_name(feature)
    answer = storage.query_star_rows(
        target_id=target_id,
        text=text,
        class_letters=letters,
        variable=variable,
        emission=emission,
        feature=line,
        has_photometry=has_photometry,
        has_spectra=has_spectra,
        magnitude_max=magnitude_max,
        circle=circle,
        order=order,
        limit=limit,
        offset=offset,
    )
    if answer is None:
        raise InvalidArgumentError("This catalog storage cannot answer a star query.")
    total, rows = answer
    end = offset + len(rows)
    return Page[StarSummary](
        items=tuple(_star_summary(row) for row in rows), total=total, next_offset=end if end < total else None
    )


def count_stars_by_class(
    storage: Any, *, target_id: str | None = None, include_unresolved: bool = False
) -> Page[SpectralClassCount]:
    """Count the library's stars by the spectral class our own spectra gave.

    One grouped count over the stars' indexed columns; no star record is
    read.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    target_id : `str`, optional
        Count only the stars of this target.
    include_unresolved : `bool`, optional
        Also count single-frame detections. Defaults to `False`.

    Returns
    -------
    classes : `Page` [`SpectralClassCount`]
        One entry per class present, in class order (O, B, A, F, G, K, M, C,
        W). Stars with no classified spectrum are not counted.
    """
    counts: dict[str, int] = {}
    for group in storage.count_star_groups(include_unresolved):
        if target_id is not None and target_id not in group.target_ids:
            continue
        letter = spectral_class_letter(group.spectral_type)
        if letter:
            counts[letter] = counts.get(letter, 0) + group.count
    return Page[SpectralClassCount].of([
        SpectralClassCount(spectral_class=letter, label=SPECTRAL_CLASS_LABELS[letter], count=counts[letter])
        for letter in SPECTRAL_CLASS_LABELS
        if letter in counts
    ])


def count_stars_by_target(storage: Any, *, include_unresolved: bool = False) -> Page[TargetStarCount]:
    """Count each target's stars and say what data they have.

    One grouped count over the stars' indexed columns, so a target list can
    show a star count and spectra and photometry marks for every target
    at once.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    include_unresolved : `bool`, optional
        Also count single-frame detections. Defaults to `False`.

    Returns
    -------
    counts : `Page` [`TargetStarCount`]
        One entry per target id that at least one star belongs to, in
        target id order.
    """
    tallies: dict[str, list[Any]] = {}
    for group in storage.count_star_groups(include_unresolved):
        for target_id in group.target_ids:
            tally = tallies.setdefault(target_id, [0, False, False])
            tally[0] += group.count
            tally[1] = tally[1] or group.has_spectra
            tally[2] = tally[2] or group.has_photometry
    return Page[TargetStarCount].of([
        TargetStarCount(target_id=target_id, star_count=count, has_spectra=spectra, has_photometry=photometry)
        for target_id, (count, spectra, photometry) in sorted(tallies.items())
    ])


def get_star_catalog_statistics(storage: Any) -> StarCatalogStatistics:
    """Count how much data the star catalog holds.

    The counts come from the indexed summary columns, so no full star record
    is loaded. Every record is counted, single-frame detections included.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.

    Returns
    -------
    statistics : `StarCatalogStatistics`
        The counts and the coverage percentages.
    """
    summaries = storage.list_star_summaries()
    total = len(summaries)
    with_names = len([s for s in summaries if s.name and "Star_" not in s.id])
    with_spectral = len([s for s in summaries if s.spectral_type and s.spectral_type != "Unknown"])
    # None means "not known yet"; 0.0 is a real measured magnitude.
    with_magnitude = len([s for s in summaries if s.magnitude is not None])
    return StarCatalogStatistics(
        total_objects=total,
        identified_objects=with_names,
        with_spectral_type=with_spectral,
        with_magnitude=with_magnitude,
        spectral_coverage_pct=round((with_spectral / total * 100), 2) if total > 0 else 0.0,
        photometric_coverage_pct=round((with_magnitude / total * 100), 2) if total > 0 else 0.0,
    )


def _check_fields(changes: Collection[str], refused: Collection[str] = ()) -> None:
    """Refuse change names that are not star fields.

    Raises
    ------
    InvalidArgumentError
        If a name is not a `StellarObject` field, or is one of ``refused``.
    """
    unknown = sorted(set(changes) - set(StellarObject.model_fields))
    if unknown:
        raise InvalidArgumentError(
            f"Unknown star field(s): {', '.join(unknown)}.", details={"unknown": unknown}
        )
    not_allowed = sorted(set(changes) & set(refused))
    if not_allowed:
        raise InvalidArgumentError(
            f"These star fields cannot be changed this way: {', '.join(not_allowed)}.",
            details={"refused": not_allowed},
        )


def update_star(storage: Any, star: StellarObject, **changes: Any) -> StellarObject:
    """Change some of a stored star's fields and save it.

    The stored record is read again, with its light curve, and the changes
    are made to it, so a star read without its light curve can be updated
    safely. The star given is not changed.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    star : `StellarObject`
        The star, as `get_star` or `read_stars` gave it.
    **changes
        New values, by `StellarObject` field name (``target_ids``, not
        ``targetIds``). The id cannot change.

    Returns
    -------
    star : `StellarObject`
        The saved star, with its light curve. When the change leaves it with
        no measurement, the catalog drops it and the changed star is
        returned unsaved.

    Raises
    ------
    NotFoundError
        If the star is not in the catalog.

    Notes
    -----
    Raises `InvalidArgumentError` if a name is not a star field, or is
    ``id``. Nothing is changed then.
    """
    _check_fields(changes, refused=("id",))
    stored = read_stars(storage, [star.id])
    if not stored:
        raise NotFoundError(f"No star with id {star.id!r} in the catalog.", details={"star_id": star.id})
    changed = stored[0].model_copy(deep=True)
    for key, value in changes.items():
        setattr(changed, key, value)

    def _apply_changes(current: StellarObject | None, updated: StellarObject) -> StellarObject:
        """Write the changed fields onto the stored star.

        Returns
        -------
        star : `StellarObject`
            The stored star (or the new one) with the changes.
        """
        target_obj = current if current is not None else updated
        for key, value in changes.items():
            setattr(target_obj, key, value)
        return target_obj

    storage.merge_and_record("stellar_catalog", [changed], _apply_changes)
    saved = read_stars(storage, [star.id])
    return saved[0] if saved else changed


def delete_star(storage: Any, star: StellarObject) -> None:
    """Delete a star from the catalog.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    star : `StellarObject`
        The star to delete.

    Raises
    ------
    NotFoundError
        If the star is not in the catalog.
    """
    if not storage.existing_star_ids([star.id]):
        raise NotFoundError(f"No star with id {star.id!r} in the catalog.", details={"star_id": star.id})
    storage.delete_by_ids("stellar_catalog", [star.id])


def _find_nearest(
    storage: Any, ra_deg: float, dec_deg: float, tolerance_arcsec: float
) -> StellarObject | None:
    """Find the star nearest a spot on the sky, within a tolerance.

    Only stars near the spot are read, through the declination index.

    Returns
    -------
    star : `StellarObject` or `None`
        The nearest star inside the tolerance, with its light curve, or
        `None`.
    """
    spot = SkyCoord(ra=ra_deg, dec=dec_deg, unit=(u.deg, u.deg))
    nearest_id: str | None = None
    nearest_separation = tolerance_arcsec
    for candidate in storage.list_stars_in_region(ra_deg, dec_deg, tolerance_arcsec / 3600.0):
        # A stored 0.0 means "position never set", not the point (0, 0) on
        # the sky, so those stars are never matched.
        if not candidate.right_ascension or not candidate.declination:
            continue
        try:
            place = SkyCoord(
                ra=float(candidate.right_ascension), dec=float(candidate.declination), unit=(u.deg, u.deg)
            )
        except ValueError, TypeError:
            continue
        separation = spot.separation(place).arcsecond
        if separation < nearest_separation:
            nearest_id, nearest_separation = candidate.id, separation
    if nearest_id is None:
        return None
    matches = storage.get_by_ids("stellar_catalog", [nearest_id])
    return matches[0] if matches else None


def _save_changes(storage: Any, star: StellarObject, changes: dict[str, Any]) -> StellarObject:
    """Apply changes to a star `find_or_create_star` found, saving if stored.

    Returns
    -------
    star : `StellarObject`
        The saved star, or the star changed in memory when it is not stored
        (it holds no measurement).
    """
    try:
        return update_star(storage, star, **changes)
    except NotFoundError:
        for field_name, value in changes.items():
            setattr(star, field_name, value)
        return star


def find_or_create_star(
    storage: Any,
    ra_deg: float,
    dec_deg: float,
    name: str | None = None,
    target_id: str | None = None,
    tolerance_arcsec: float | None = None,
) -> StellarObject:
    """Find the star at a spot on the sky, or make a new one there.

    A star with the given name is the same star wherever it sits. Otherwise
    a star within ``tolerance_arcsec`` is the same star. Whichever saved
    star is used gets the target it does not have yet. When neither exists,
    a new star is returned but not saved; the caller saves it once it has
    measured it. Its ``sky`` is the position given. The catalog values
    (spectral type, magnitude) come only from a catalog match, so the call
    takes none.

    Parameters
    ----------
    storage : `AbstractCatalogAccess`
        The catalog storage.
    ra_deg, dec_deg : `float`
        The position, in degrees.
    name : `str` or `None`, optional
        The star's catalog name. Also becomes the id of a new star.
    target_id : `str` or `None`, optional
        Target to add to the star's list of targets.
    tolerance_arcsec : `float` or `None`, optional
        How close in position counts as the same star, in arcseconds. By
        default the library's registered same-star distance (2
        arcseconds), the one every other star-recording step uses.

    Returns
    -------
    star : `StellarObject`
        The star that was found or created.
    """
    if tolerance_arcsec is None:
        from astrometricslib.foundation.parameters import resolve
        from astrometricslib.pipelines.shared.catalog_star_identity import SAME_STAR_POSITION_TOLERANCE_ARCSEC

        tolerance_arcsec = float(resolve(SAME_STAR_POSITION_TOLERANCE_ARCSEC).value)

    def missing_fields(star: StellarObject) -> dict[str, Any]:
        """List the fields this call adds to an existing star.

        Returns
        -------
        updates : `dict` [`str`, `Any`]
            The target the star lacks.
        """
        updates: dict[str, Any] = {}
        if target_id and target_id not in star.target_ids:
            updates["target_ids"] = [*list(star.target_ids), target_id]
        return updates

    # 1. A star with this exact id is the same star, wherever it sits.
    if name:
        matches = storage.get_by_ids("stellar_catalog", [name])
        if matches:
            existing = matches[0]
            updates = missing_fields(existing)
            return _save_changes(storage, existing, updates) if updates else existing

    # 2. Otherwise a star at the same spot is the same star.
    nearby = _find_nearest(storage, ra_deg, dec_deg, tolerance_arcsec)
    if nearby is not None:
        updates = {}
        if name and (not nearby.name or "Star_" in nearby.id) and not find_star(storage, name):
            # A field detection that a catalog has now named takes the
            # catalog name, unless that name is already another star.
            updates["name"] = name
            if "Star_" in nearby.id:
                # Move the whole record to its new id, keeping its light
                # curve and spectra, then remove the old one.
                old_id = nearby.id
                renamed = nearby.model_copy(deep=True)
                renamed.id = name
                storage.merge_and_record("stellar_catalog", [renamed], lambda _existing, updated: updated)
                if storage.existing_star_ids([old_id]):
                    storage.delete_by_ids("stellar_catalog", [old_id])
                nearby = renamed
        updates.update(missing_fields(nearby))
        return _save_changes(storage, nearby, updates) if updates else nearby

    # 3. Nothing there yet: record a new star.
    if name:
        new_star_id = name
    else:
        base_id = f"Star_{len(storage.list_star_ids()) + 1}"
        new_star_id = base_id
        counter = 1
        while find_star(storage, new_star_id):
            new_star_id = f"{base_id}_{counter}"
            counter += 1

    # A new star is returned without saving: the caller has not measured it.
    return StellarObject(
        id=new_star_id,
        name=name or new_star_id,
        sky=SkyCoord(ra_deg * u.deg, dec_deg * u.deg, frame="icrs"),
        target_ids=[target_id] if target_id else [],
    )


def target_filter_id(target: Target | None) -> str | None:
    """Give the target id a star filter compares, for a `Target` or `None`.

    Parameters
    ----------
    target : `Target` or `None`
        The target.

    Returns
    -------
    target_id : `str` or `None`
        The target's id, or `None` for no target.

    Raises
    ------
    InvalidArgumentError
        If ``target`` is not a `Target`.
    """
    if target is None:
        return None
    if not isinstance(target, Target):
        raise InvalidArgumentError(
            "target must be a Target; read one with astrometrics.targets.get(...).",
            details={"target": repr(target)[:80]},
        )
    return target.id
