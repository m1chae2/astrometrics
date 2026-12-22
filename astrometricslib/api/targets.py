"""Main interface for the targets in the catalog.

`TargetCatalog` is `Astrometrics.targets`. It creates, reads, changes and
deletes targets and turns a name into a sky position. Its `frames` child
(`TargetFrames`) works on a target's frame records. The catalog keeps the
targets in memory and works out which ones changed, so a save writes only
those. Each method is a thin wrapper of
one owner function in `astrometricslib.pipelines.shared`, which it names.
"""

import logging
from collections.abc import Callable
from typing import Any, Literal

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.api._target_frames import TargetFrames
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.jobs.runner import background_job
from astrometricslib.models.catalog_queries import TargetRecordVersions
from astrometricslib.models.delete_result import DeleteResult
from astrometricslib.models.field_centers import ImagedFieldCenters
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.resolution import Resolution
from astrometricslib.models.star_catalog import StarSummary
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.shared.frame_scanning import classify_and_sort_fits_files
from astrometricslib.pipelines.shared.target_sessions import derive_target_sessions

logger = logging.getLogger(__name__)

__all__ = [
    "TargetCatalog",
    "TargetFrames",
    "classify_and_sort_fits_files",
    "derive_target_sessions",
    "frame_is_spectral",
]


class TargetCatalog:
    """Create, read, change and delete targets.

    A target is a place on the sky that the observatory images. It anchors
    all the data about that place: the raw frames, the stacks and the
    analysis results. Use `get` or `resolve` to turn a name into a `Target`,
    `query` to list targets, and `frames` to work on a target's frames.
    Methods that act on a target take the `Target` itself.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the frames folder and the
        configured cameras.
    storage : `AbstractCatalogAccess`
        The database the target catalog is read from and saved to.
    drivers : `Drivers`, optional
        The outside services to use. `create` and `resolve` ask the SIMBAD
        driver for a position. The built-in driver
        is used when omitted.
    """

    def __init__(
        self,
        config: AppConfiguration,
        storage: AbstractCatalogAccess,
        *,
        drivers: Drivers | None = None,
    ) -> None:
        self._config = config
        self._drivers = drivers or Drivers()
        self._catalog_access = storage
        from astrometricslib.pipelines.shared import target_records

        # The write counter is read before the targets, so a write made while
        # they are read is noticed by the next refresh.
        version = target_records._stored_targets_version(self)
        self._targets: list = storage.get("target_catalog", {}) or []
        self._touched_target_ids: set = set()
        self._saved_fingerprints: dict[str, str] = {}
        target_records.remember_stored_state(self, self._targets)
        target_records.record_listed_state(self, version)
        self._calibration_library: Callable[[], Any] = lambda: None
        """Gives the calibration library, whose bias frames a measurement of
        new frames needs. `Astrometrics` sets it."""
        self.frames = TargetFrames(self)
        """A target's frame records (`TargetFrames`)."""

    # -- Create, read, change, delete ---------------------------------------

    def get(self, target_id: str) -> Target | None:
        """Find one target by its id, allowing small differences in spelling.

        The target is brought up to date with storage first, so a target
        that another program added or changed is seen. Only that target's
        row is read, and nothing is read when nothing was written since the
        last read. Unsaved edits to the held target are kept.

        Owner: astrometricslib.pipelines.shared.target_records.find_target

        Parameters
        ----------
        target_id : `str`
            The target's id. Underscores, spaces and capital letters may
            differ from the stored id.

        Returns
        -------
        target : `Target` or `None`
            The matching target, or `None` if there is none.

        Notes
        -----
        Raises `InvalidArgumentError` if ``target_id`` is not a non-empty
        string.
        """
        from astrometricslib.pipelines.shared.target_records import find_target

        return find_target(self, target_id)

    def create(self, name: str, *, sky: SkyCoord | None = None) -> Target:
        """Create a target with its position, find its frames, and save it.

        The position is looked up in the offline catalogs first, and then in
        SIMBAD, so the call can use the network. A name nobody knows still
        makes a target, with no position; so do planets, the Moon, the Sun,
        comets and asteroids, which move across the sky. The frames folders
        are scanned for folders named after the target, so frames that are
        already on disk are listed straight away.

        Owner:
            astrometricslib.pipelines.shared.target_records.create_new_target

        Parameters
        ----------
        name : `str`
            The new target's id, such as ``"M 57"`` or ``"Vega"``.
        sky : `~astropy.coordinates.SkyCoord`, optional
            The position. It skips the lookup.

        Returns
        -------
        target : `Target`
            The new target. ``target.sky`` is `None` when no position was
            found.

        Notes
        -----
        Raises `ConflictError` if the library has a target of that name (read
        it with `get`), and `InvalidArgumentError` if ``name`` is empty or
        ``sky`` is not one position.
        """
        from astrometricslib.pipelines.shared.target_records import create_new_target

        return create_new_target(self, name, sky, lambda: self._drivers.simbad_or_default(user_request=True))

    def update(self, target: Target, **changes: Any) -> Target:
        """Change fields of a target, save it, and return it.

        With no changes, it saves the
        target as it is, for example after a pipeline run changed it. A new
        ``sky`` given by a person is trusted, so it clears ``sky_unverified``.

        Owner: astrometricslib.pipelines.shared.target_records.update_target

        Parameters
        ----------
        target : `Target`
            The target to change.
        **changes : `Any`
            Field name -> new value, such as ``name="Ring Nebula"``.

        Returns
        -------
        target : `Target`
            The changed target.

        Notes
        -----
        Raises `InvalidArgumentError` if a name is not a field of `Target`, or
        a value does not fit.
        Raises `NotFoundError` if the catalog does not hold the target.
        """
        from astrometricslib.pipelines.shared.target_records import update_target

        return update_target(self, target, changes)

    def delete(self, target: Target, *, token: str | None = None) -> DeleteResult:
        """Delete a target with its stacks, pictures and analysis results.

        Its frames are never deleted: they stay on disk, and reading the
        folders again (``frames.reindex``) brings the target back without its
        results. A target that has a stack, a picture or a star result is not
        deleted at once: the first call lists what would go and gives a
        token, and the call with that token deletes it. A star that belongs
        to another target too stays, without what was measured on this one.

        Owner: astrometricslib.pipelines.shared.target_deletion.delete_target

        Parameters
        ----------
        target : `Target`
            The target to delete.
        token : `str`, optional
            The token of the list the first call gave.

        Returns
        -------
        result : `DeleteResult`
            ``outcome`` (``"needs_token"`` or ``"deleted"``), ``items`` (what
            would go, or went), ``token``, ``failed`` (the files that could
            not be deleted; the target then stays, and the same call finishes
            the work) and ``job``.

        Notes
        -----
        Raises `NotFoundError` if the library does not hold the target.
        Raises `ConflictError`, and deletes nothing, if the list changed since
        the token was given, a job of the target is running, or a file on the
        list turns out to be a frame.
        """
        from astrometricslib.pipelines.shared.target_deletion import delete_target

        return delete_target(self, target, token=token)

    def resolve(self, name: str) -> Resolution | None:
        """Find where a named object is: a target, a star, or SIMBAD.

        Looks among the library's targets (id or common name) first, then
        its stars, and asks the SIMBAD catalog only when the library does
        not know the name, so the call can use the network.

        Owner: astrometricslib.pipelines.shared.name_resolution.resolve_name

        Parameters
        ----------
        name : `str`
            A target id or common name, a star name, or a catalog name.

        Returns
        -------
        resolution : `Resolution` or `None`
            The position (ICRS degrees) and who knew the name, with the
            library's `Target` or star when it knew it. `None` when no one
            knows the name, or SIMBAD cannot be reached (a warning is
            logged).
        """
        from astrometricslib.pipelines.shared.name_resolution import resolve_name

        simbad = self._drivers.simbad_or_default(user_request=True)
        return resolve_name(self, self._catalog_access, name, simbad)

    # -- Lists --------------------------------------------------------------

    def query(
        self,
        *,
        text: str | None = None,
        configuration: ObservatoryConfiguration | None = None,
        near: SkyCoord | Target | StellarObject | StarSummary | None = None,
        radius: u.Quantity | None = None,
        has_frames: bool | None = None,
        order_by: Literal["newest", "name", "separation"] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[Target]:
        """List the targets that match every filter given.

        Reads what other programs saved first. Nothing is changed. A target
        holds its frames, so a page of targets can be large; ask for the
        frames of one target with ``frames.query``.

        Owner: astrometricslib.pipelines.shared.target_overview.query_targets

        Parameters
        ----------
        text : `str`, optional
            Only targets whose id or common name contains this text,
            ignoring case.
        configuration : `ObservatoryConfiguration`, optional
            Only targets with light frames taken with this equipment.
        near : `SkyCoord`, `Target` or star, optional
            The center of a circle on the sky: a position, or a target or
            star that has one. Give ``radius`` too. Targets with no position
            are left out.
        radius : `~astropy.units.Quantity`, optional
            The circle's radius, an angle such as ``2 * u.deg``. Give
            ``near`` too.
        has_frames : `bool`, optional
            Only targets that do (or do not) have frames. Left out, every
            target counts, also one with no frames yet.
        order_by : `str`, optional
            ``"newest"`` (by the last light frame taken), ``"name"`` or
            ``"separation"`` (nearest the circle's center first). Left out,
            the stored order.
        limit : `int` or `None`, optional
            The most targets to return. `None` (the default) returns every
            match, and 0 only counts them.
        offset : `int`, optional
            How many matches to skip first. Defaults to 0.

        Returns
        -------
        targets : `Page` [`Target`]
            The matching targets.

        Notes
        -----
        Raises `InvalidArgumentError` if only one of ``near`` and ``radius``
        is given, ``order_by="separation"`` has no circle, a choice is
        unknown, or ``limit`` or ``offset`` is out of range.
        """
        from astrometricslib.pipelines.shared.target_overview import query_targets

        return query_targets(
            self._look_at_every_target(),
            self._config,
            text=text,
            configuration=configuration,
            near=near,
            radius=radius,
            has_frames=has_frames,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    def _download_star_tiles(self, target: Target) -> None:
        """Start fetching the star tiles around a target that got its position.

        The target code in `pipelines/shared` calls this, because it may not
        import the astrometry pipeline itself.

        Parameters
        ----------
        target : `Target`
            The target.
        """
        from astrometricslib.pipelines.astrometry.utilities import tile_download

        tile_download.start_tile_download(self._config, target)

    def get_data_version(self, target: Target) -> str:
        """Give a short text that changes when one target's own data change.

        Owner:
            astrometricslib.pipelines.shared.data_version_texts.get_target_data_version

        The target's own data are its stored record (frames and stacks), its
        stored quality measurements and its calibration records. A result
        about the target can keep its answer while this text stays the same.
        Data of other targets do not change it. The text is opaque: compare it
        with an earlier one. For the whole library, see
        `astrometricslib.drivers.read_data_versions`.

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        version : `str`
            The text.
        """
        from astrometricslib.pipelines.shared.data_version_texts import get_target_data_version

        return get_target_data_version(self._config, target)

    def get_record_versions(self) -> TargetRecordVersions:
        """Give a short text for each target that changes when its record does.

        Owner:
            astrometricslib.pipelines.shared.data_version_texts.get_target_record_versions

        It reads every stored target record once and decodes none, so a
        result built from every target's frames can read again only the
        targets whose record changed. A stored quality measurement does not
        change a record's text. Each text is opaque: compare it with an
        earlier one.

        Returns
        -------
        versions : `TargetRecordVersions`
            ``versions``: each stored target's id and its text.
        """
        from astrometricslib.pipelines.shared.data_version_texts import get_target_record_versions

        return get_target_record_versions(self._config)

    @background_job("diagnostics", grace_period_seconds=20.0)
    def measure_field_centers(self, max_frames_per_target: int = 12) -> ImagedFieldCenters:
        """List the distinct sky positions the library has imaged.

        Reads the position from the FITS header of the first few frames of
        every target. On a large library kept on a slow drive this takes
        about half a minute.

        Owner:
            astrometricslib.pipelines.astrometry.utilities.catalog_seeding.measure_field_centers

        Parameters
        ----------
        max_frames_per_target : `int`, optional
            How many frames of each target to read. Defaults to 12.

        Returns
        -------
        centers : `ImagedFieldCenters`
            One entry per distinct position, with its coordinates and the
            targets that share it.
        """
        from astrometricslib.pipelines.astrometry.utilities.catalog_seeding import measure_field_centers

        # A read, not a pipeline run: it records no job of its own.
        return measure_field_centers(
            self._look_at_every_target(), max_frames_per_target=max_frames_per_target
        )

    # -- Private ------------------------------------------------------------

    def _save(self) -> None:
        """Write every target that changed back to storage."""
        from astrometricslib.pipelines.shared import target_records

        target_records.save_targets(self)

    def _look_at_every_target(self) -> list[Target]:
        """Read every target without marking any as changed.

        Returns
        -------
        targets : `list` [`Target`]
            Every target, after reading what other programs saved. Looking
            is not editing, so none is saved later because of this read.
        """
        from astrometricslib.pipelines.shared import target_records

        return target_records.look_at_targets(self)
