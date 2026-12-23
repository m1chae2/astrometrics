r"""One-time fill of two quality values of the frames already in the library.

A frame's ``quality`` now also says how bright the sky was (``sky_glow``) and
how faint a star the frame can catch (``sensitivity_mag``). New measurements
write both. This script gives the older frames theirs from the measurements
the library already stored. No image is read and nothing is measured. Run it at
a time you choose, with the app and every other script that uses the library
stopped.

What it does, in order:

1. Counts the frames that get each value, and the ones that cannot.
2. Copies the database to the local backup folder
   (``~/.cache/astrometrics/backup``; nothing uploads it).
3. Writes the values, one target at a time. If it stops in between, run it
   again: a frame that has a value keeps it.

The stored brightness limit is counted in camera counts, so it is turned into
electrons with the gain in the camera's profile. A frame whose camera setting
has no gain there gets no ``sensitivity_mag`` until photometry runs again.

Check first, then apply::

    python -m astrometricslib.scripts.fill_frame_quality

    python -m astrometricslib.scripts.fill_frame_quality --apply

To go back, keep the app stopped and copy ``astrometrics.db`` from the backup
folder over the library's. The script prints the folder.
"""

import argparse
import logging
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from astrometricslib import Astrometrics, configure_logging, get_configuration
from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.local_database import backup_database_into_folder
from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.jobs import registered_job
from astrometricslib.models.quality.measurement import MeasurementStatus, QualityMeasurement, SubjectLevel
from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.photometry.metrics import PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG
from astrometricslib.pipelines.photometry.post_processing.record_zero_point import sensitivity_mag
from astrometricslib.pipelines.shared.quality.metric_registry import get_metric_registry
from astrometricslib.pipelines.shared.quality.metrics import FRAME_SKY_RATE_E_PER_S_PER_PX
from astrometricslib.pipelines.shared.target_records import save_run_target
from astrometricslib.utilities.frame_identity import frame_subject_id
from astrometricslib.utilities.robust_statistics import median_or_none


@dataclass
class FillCounts:
    """How many frames get each value, and why the others do not.

    Attributes
    ----------
    frames : `int`
        Every frame of the library's targets.
    sky_glow : `int`
        The frames that get a sky glow.
    sensitivity : `int`
        The frames that get a sensitivity.
    without_gain : `int`
        The frames with a stored zero point, but no known camera gain.
    """

    frames: int = 0
    sky_glow: int = 0
    sensitivity: int = 0
    without_gain: int = 0


def read_stored_values(store: QualityStore, metric: str) -> dict[str, list[QualityMeasurement]]:
    """Read the newest rows of one frame metric that hold a usable value.

    Parameters
    ----------
    store : `QualityStore`
        The stored measurements.
    metric : `str`
        The metric's name.

    Returns
    -------
    rows : `dict` [`str`, `list` [`QualityMeasurement`]]
        The rows by the frame's subject id: several for a frame measured in
        each color. Rows of an earlier definition are left out.
    """
    version = get_metric_registry().get(metric).definition_version
    found: dict[str, list[QualityMeasurement]] = defaultdict(list)
    for row in store.query(metric=metric, level=SubjectLevel.FRAME, library_only=True):
        if row.value is not None and row.definition_version == version:
            found[row.subject.subject_id].append(row)
    return found


def fill_frames(
    target_id: str,
    frames: Sequence[FrameRecord],
    sky_rows: Mapping[str, Sequence[QualityMeasurement]],
    zero_point_rows: Mapping[str, Sequence[QualityMeasurement]],
    counts: FillCounts,
) -> bool:
    """Put the stored values on the records of one target's frames.

    Parameters
    ----------
    target_id : `str`
        The target.
    frames : `Sequence` [`FrameRecord`]
        Its frames. They are changed in place, but not saved.
    sky_rows, zero_point_rows : `Mapping`
        The stored rows, from `read_stored_values`.
    counts : `FillCounts`
        The counts, which this adds to.

    Returns
    -------
    changed : `bool`
        Whether any frame got a value.
    """
    changed = False
    for frame in frames:
        counts.frames += 1
        subject_id = frame_subject_id(frame.path, target_id)
        quality, capture = frame.quality, frame.capture
        if quality.sky_glow is None and subject_id in sky_rows:
            quality.sky_glow = median_or_none(row.value for row in sky_rows[subject_id])
            counts.sky_glow += 1
            changed = True
        zero_point = next(iter(zero_point_rows.get(subject_id, ())), None)
        if quality.sensitivity_mag is not None or zero_point is None or zero_point.value is None:
            continue
        noise = resolve_camera_profile(capture.camera).sensor_noise_for(
            capture.gain, capture.offset, capture.binning, clipped_at_zero=False
        )
        gain = None if noise is None or noise.gain_e_per_adu is None else noise.gain_e_per_adu.value
        # An assumed zero point is one whose run did not know the gain.
        if gain is None or zero_point.status is MeasurementStatus.ASSUMED:
            counts.without_gain += 1
            continue
        quality.sensitivity_mag = sensitivity_mag(zero_point.value, gain)
        counts.sensitivity += 1
        changed = True
    return changed


def main(argv: list[str] | None = None) -> int:
    """Count the frames, or fill them.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success, ``1`` when the fill was refused or failed.
    """
    parser = argparse.ArgumentParser(
        prog="fill_frame_quality", description="Give older frames their sky glow and sensitivity."
    )
    parser.add_argument("--apply", action="store_true", help="Write the values. Without this only count.")
    parser.add_argument(
        "--backup-root", default=None, help="Where to put the backup (default: the local backup folder)."
    )
    arguments = parser.parse_args(argv)
    configure_logging("fill_frame_quality", level=logging.WARNING, log_dir="")

    config = get_configuration()
    database = quality_database_path(config)
    print(f"Database: {database}")

    def fill(*, save: bool) -> FillCounts:
        """Go through every target.

        Returns
        -------
        counts : `FillCounts`
            The counts of the whole library.
        """
        astrometrics = Astrometrics(config)
        store = QualityStore.from_configuration(config)
        sky_rows = read_stored_values(store, FRAME_SKY_RATE_E_PER_S_PER_PX)
        zero_point_rows = read_stored_values(store, PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG)
        counts = FillCounts()
        for target in astrometrics.targets.query().items:
            changed = fill_frames(target.id, target.frames, sky_rows, zero_point_rows, counts)
            if changed and save:
                save_run_target(astrometrics.targets, target)
        return counts

    try:
        if arguments.apply:
            # The job claims the library, so this stops here while the app or
            # another job runs.
            with registered_job(job_type="quality", target_id="frames"):
                print(f"Backup: {backup_database_into_folder(database, arguments.backup_root, 'frame-quality')}")
                counts = fill(save=True)
        else:
            counts = fill(save=False)
    except (AstrometricsError, OSError, sqlite3.Error) as error:
        print(f"The fill was not finished: {error}", file=sys.stderr)
        return 1
    verb = "got" if arguments.apply else "would get"
    print(f"Frames: {counts.frames}")
    print(f"  {verb} a sky glow: {counts.sky_glow}")
    print(f"  {verb} a sensitivity: {counts.sensitivity}")
    print(f"  no sensitivity, because the camera's gain is not known: {counts.without_gain}")
    if not arguments.apply:
        print("Nothing was changed. Stop the app, then run again with --apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
