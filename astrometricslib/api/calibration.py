"""The calibration sub-API: dark, bias and flat frames.

`CalibrationCatalog` (`astrometrics.calibration`) keeps track of the dark,
bias and flat frames that remove a camera's noise from the raw frames. It
lists the sets the library holds and how good each one is (`query`), says
which sets the stacker would use for some light frames (`match`) and measures
a camera setting's gain and read noise. Its `frames` child
(`CalibrationFrames`) lists, adds, reads again, deletes and puts back the
files. Each method is a thin wrapper: its docstring names the owner function
in `astrometricslib.pipelines.stacking` that does the work.
"""

import os
from collections.abc import Sequence
from typing import Any, Literal

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.jobs.runner import background_job
from astrometricslib.foundation.versioned_cache import VersionedCache
from astrometricslib.models.calibration_inventory import CalibrationFrame, CalibrationMatch, CalibrationSet
from astrometricslib.models.delete_result import DeleteResult
from astrometricslib.models.observatory_configuration import Camera, ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.quality.capture_setting import CaptureSetting
from astrometricslib.models.reindex_report import ReindexReport
from astrometricslib.models.sensor_noise_measurement import SensorNoiseMeasurement
from astrometricslib.pipelines.shared.frame_choice import FrameChoice

__all__ = ["CalibrationCatalog", "CalibrationFrames"]

_CalibrationKind = Literal["dark", "bias", "flat"]


class CalibrationFrames:
    """The files of the calibration library.

    Parameters
    ----------
    catalog : `CalibrationCatalog`
        The calibration sub-API this child belongs to. It holds the index.
    """

    def __init__(self, catalog: CalibrationCatalog) -> None:
        self._catalog = catalog

    def query(
        self,
        kind: _CalibrationKind | None = None,
        *,
        configuration: ObservatoryConfiguration | None = None,
        filter: FilterType | str | None = None,
        status: Literal["included", "excluded"] = "included",
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[CalibrationFrame]:
        """List dark, bias and flat files, set by set. No file is opened.

        Owner:
            astrometricslib.pipelines.stacking.calibration_catalog.query_calibration_frames

        Parameters
        ----------
        kind : {"dark", "bias", "flat"}, optional
            Only this kind. `None` lists all three.
        configuration : `ObservatoryConfiguration`, optional
            Only frames of its camera, and for flats of its telescope.
        filter : `FilterType` or `str`, optional
            Only flats taken through this filter, such as ``"L"``, ignoring
            case.
        status : `str`, optional
            ``"included"`` (the default), the frames the stacker uses, or
            ``"excluded"``, the darks a check leaves out because of a defect
            such as a particle track. An excluded dark says why in its
            ``exclusion``. Its file stays where it is.
        limit : `int` or `None`, optional
            The most frames to return. `None` (the default) returns every
            match, and 0 only counts them.
        offset : `int`, optional
            How many matches to skip first. Defaults to 0.

        Returns
        -------
        frames : `Page` [`CalibrationFrame`]
            The frames, each with its ``path``, ``kind``, ``capture`` (the
            camera settings), ``status`` and ``exclusion``.
        """
        from astrometricslib.pipelines.stacking.calibration_catalog import query_calibration_frames

        return query_calibration_frames(
            self._catalog._calibration_library,
            self._catalog._config,
            kind,
            configuration=configuration,
            filter=filter,
            status=status,
            limit=limit,
            offset=offset,
        )

    def add(
        self,
        paths: Sequence[str | os.PathLike[str]],
        *,
        configuration: ObservatoryConfiguration | None = None,
    ) -> Page[CalibrationFrame]:
        """Move new calibration files into the library and measure them.

        A file is sorted by its header into the calibration folders and moved,
        not copied. A light frame stays where it is (`targets.frames.add`
        moves those), and so does a file that cannot be read or whose name is
        taken by another frame. The sets that gained frames are then
        measured: about half a second for each dark or bias, and longer for a
        set of flats. A frame that cannot be measured is in the library all
        the same.

        Owner:
            astrometricslib.pipelines.stacking.calibration_changes.add_calibration_frames

        Parameters
        ----------
        paths : `Sequence` [`str` or `Path`]
            Folders to search, or FITS files.
        configuration : `ObservatoryConfiguration`, optional
            The equipment the frames were taken with; its telescope names a
            flat's library folder. `None` uses the active telescope of the
            settings.

        Returns
        -------
        frames : `Page` [`CalibrationFrame`]
            The frames the library gained.

        Notes
        -----
        Raises `InvalidArgumentError` if ``paths`` is one string, and
        `NotFoundError` if a path does not exist.
        """
        from astrometricslib.pipelines.stacking.calibration_changes import add_calibration_frames

        return add_calibration_frames(
            self._catalog._calibration_library, self._catalog._config, paths, configuration=configuration
        )

    def reindex(self, kind: _CalibrationKind | None = None, *, prune_missing: bool = False) -> ReindexReport:
        """Read the calibration folders again, then measure what is new.

        A frame or a flat set whose files have not changed since it was
        measured is skipped, so a second run is quick. The first run over a
        large library takes about half a second for each dark or bias.

        Owner:
            astrometricslib.pipelines.stacking.calibration_changes.reindex_calibration_frames

        Parameters
        ----------
        kind : {"dark", "bias", "flat"}, optional
            Only this kind. `None` reads all three.
        prune_missing : `bool`, optional
            Also drop the entries of files that no longer exist. Defaults to
            `False`. No file is ever removed.

        Returns
        -------
        report : `ReindexReport`
            ``added`` and ``removed`` hold frame paths, ``updated`` the frames
            that were already listed and are now measured, and ``job`` the
            job that recorded the work.
        """
        from astrometricslib.pipelines.stacking.calibration_changes import reindex_calibration_frames

        return reindex_calibration_frames(
            self._catalog._calibration_library, self._catalog._config, kind, prune_missing=prune_missing
        )

    def delete(self, frames: Sequence[CalibrationFrame], *, token: str | None = None) -> DeleteResult:
        """Delete calibration files, their entries and their stored numbers.

        It always asks first: the first call deletes nothing, lists the files
        and gives a token, and the call with that token deletes them. This is
        the only call that removes a calibration frame, and it cannot be
        undone. Stacks are never touched.

        Owner:
            astrometricslib.pipelines.stacking.calibration_changes.delete_calibration_frames

        Parameters
        ----------
        frames : `Sequence` [`CalibrationFrame`]
            The frames, included or excluded, as `query` gives them.
        token : `str`, optional
            The token of the list the first call gave.

        Returns
        -------
        result : `DeleteResult`
            ``outcome`` (``"needs_token"`` or ``"deleted"``), ``items`` (the
            files), ``token``, ``failed`` (each file that could not be
            removed, with the reason) and ``job``. A file that was already
            gone counts as deleted.

        Notes
        -----
        Raises `InvalidArgumentError` if ``frames`` holds something other
        than frames of the calibration library, and `ConflictError` if a file
        changed since the token was given. Nothing is deleted then.
        """
        from astrometricslib.pipelines.stacking.calibration_changes import delete_calibration_frames

        return delete_calibration_frames(
            self._catalog._calibration_library, self._catalog._config, frames, token=token
        )

    def restore(self, frames: Sequence[CalibrationFrame]) -> Page[CalibrationFrame]:
        """Use darks again that a check left out, for good.

        No later check leaves them out again. A stack that uses one warns
        about its defect.

        Owner:
            astrometricslib.pipelines.stacking.calibration_changes.restore_calibration_frames

        Parameters
        ----------
        frames : `Sequence` [`CalibrationFrame`]
            Excluded frames, as ``query(status="excluded")`` gives them.

        Returns
        -------
        restored : `Page` [`CalibrationFrame`]
            The records of the frames, now included.

        Notes
        -----
        Raises `NotFoundError` if a frame is not an excluded frame of the
        library. Nothing changes then.
        """
        from astrometricslib.pipelines.stacking.calibration_changes import restore_calibration_frames

        return restore_calibration_frames(self._catalog._calibration_library, self._catalog._config, frames)


class CalibrationCatalog:
    """The library of calibration frames: darks, biases and flats.

    Cameras add noise to every picture. Calibration frames are pictures
    taken with the lens cap on (darks and biases) or of an evenly lit
    surface (flats). They map that noise so the stacker can remove it. This
    class keeps track of those files so they can be applied to real frames.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the calibration index file.
    storage : `AbstractCatalogAccess`
        The database the library reads and writes.

    Attributes
    ----------
    frames : `CalibrationFrames`
        Lists, adds, reads again, deletes and puts back the files.
    """

    def __init__(self, config: AppConfiguration, storage: AbstractCatalogAccess) -> None:
        self._config = config
        self._storage = storage
        self._library: Any = None
        self._judged_sets = VersionedCache()
        self.frames = CalibrationFrames(self)

    @property
    def _calibration_library(self) -> Any:
        """The calibration-data model, built the first time it is used.

        Returns
        -------
        library : `CalibrationLibrary`
            The underlying calibration library model.
        """
        if self._library is None:
            from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary

            self._library = CalibrationLibrary(app_config=self._config)
        return self._library

    def _save(self) -> None:
        """Write the calibration index to its JSON file on disk."""
        self._calibration_library.save_library()

    def query(
        self,
        kind: _CalibrationKind | None = None,
        *,
        configuration: ObservatoryConfiguration | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[CalibrationSet]:
        """List the calibration sets, with their frame counts and status.

        A set is the frames of one kind at one setting, from which the stacker
        builds one master frame. It is judged from stored numbers and today's
        limits, so no file is opened. A set that is not measured yet has the
        status ``"not_checked"``; `frames.reindex` measures it. Nothing is
        written.

        Owner:
            astrometricslib.pipelines.stacking.calibration_catalog.query_calibration_sets

        Parameters
        ----------
        kind : {"dark", "bias", "flat"}, optional
            Only this kind. `None` lists all three, darks first.
        configuration : `ObservatoryConfiguration`, optional
            Only the sets of its camera, and for flats of its telescope.
        limit : `int` or `None`, optional
            The most sets to return. `None` (the default) returns every
            match, and 0 only counts them.
        offset : `int`, optional
            How many matches to skip first. Defaults to 0.

        Returns
        -------
        sets : `Page` [`CalibrationSet`]
            Each set's settings, ``frame_count``, ``status`` (``"good"``,
            ``"warning"`` or ``"not_checked"``) and ``reason``. An unknown
            kind raises `InvalidArgumentError`.
        """
        from astrometricslib.pipelines.stacking.calibration_catalog import query_calibration_sets

        return query_calibration_sets(
            self._calibration_library,
            self._config,
            kind,
            configuration=configuration,
            limit=limit,
            offset=offset,
            cache=self._judged_sets,
        )

    def match(self, frames: FrameChoice | Sequence[CaptureSetting]) -> list[CalibrationMatch]:
        """Group light frames by setting and say which calibration fits them.

        Owner:
            astrometricslib.pipelines.stacking.calibration_catalog.match_calibration

        The frames are grouped by camera, optic, filter, gain, offset and
        exposure. For each group the library runs the dark, bias and flat
        selection that the stacker runs, so a match here is a match when
        stacking. A group says why when nothing matches. Nothing is written.

        Give capture settings to ask about pictures not yet taken. A set the
        stacker would use only with a warning (another gain, offset or
        temperature) has its warning in the ``fallbacks`` of that kind, such
        as ``group.dark.fallbacks``.

        Parameters
        ----------
        frames : `FrameChoice` or `list` [`CaptureSetting`]
            The page `targets.frames.query` returns, or a list of frame
            records. Frames that are not light frames are left out. Or the
            settings of pictures not yet taken: ``camera``, ``telescope``,
            ``filter_name`` (`None` for no filter), ``exposure_s``, ``gain``,
            ``offset`` (`None` counts as 0), ``binning`` and
            ``temperature_c``.

        Returns
        -------
        groups : `list` [`CalibrationMatch`]
            One entry per group of frames. For settings, one entry each in
            the order given, with a ``frame_count`` of 0. A page cut short, or
            a list of paths, raises `InvalidArgumentError`. ``group.dark``,
            ``group.bias`` and ``group.flat`` each have a ``count``, the
            ``files`` chosen, the ``fallbacks`` and, when nothing fits, the
            ``problem``.
        """
        from astrometricslib.pipelines.stacking.calibration_catalog import match_calibration

        return match_calibration(self._calibration_library, frames)

    @background_job("diagnostics", grace_period_seconds=20.0)
    def measure_sensor_noise(
        self, camera: Camera, setting: CaptureSetting | None = None
    ) -> SensorNoiseMeasurement:
        """Measure a camera setting's gain and read noise. Nothing is written.

        Owner:
            astrometricslib.pipelines.stacking.sensor_noise_run.measure_camera_sensor_noise

        The gain (electrons per ADU, where ADU is one step of the stored
        pixel value) comes from pairs of flat frames, and the read noise
        from pairs of bias frames, all taken at exactly this setting. If it
        cannot be made (too few pairs, or the frames do not share one
        setting, exposure or temperature), the result has status
        ``not_measured`` and a reason.

        Parameters
        ----------
        camera : `Camera`
            The camera whose frames to use.
        setting : `CaptureSetting`, optional
            The gain, offset and binning to measure; its temperature (within
            1 degree C), exposure, telescope and filter narrow the frames.
            Its camera must name the same camera. A gain, offset or binning
            left out is filled when the library holds exactly one setting of
            the camera that fits. A left-out binning is otherwise ``1x1``; a
            left-out gain or offset otherwise raises `InvalidArgumentError`,
            which lists the settings the library holds.

        Returns
        -------
        measurement : `SensorNoiseMeasurement`
            The gain, read noise, spreads, counts and a source sentence for
            the profile, or the reason nothing was measured.
        """
        from astrometricslib.pipelines.stacking.sensor_noise_run import measure_camera_sensor_noise

        return measure_camera_sensor_noise(self._calibration_library, self._config, camera, setting)
