"""Purpose: The stored measurements of one frame that the sky model needs.

Description: `frame_observations_from_measurements` turns the rows of the
measurement store into one `FrameObservation` for each frame: the capture
setting it was taken with, where and when it was taken, and how bright its sky
was. `equipment_key` names the equipment of a setting, whatever its exposure.

Everything here is pure: the caller reads the rows and passes them in.
"""

from collections import defaultdict
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from statistics import median

from astrometricslib import CaptureSetting
from astrometricslib.reports import QualityMeasurement, SubjectLevel

__all__ = [
    "SKY_RATE_METRIC",
    "SKY_RATE_VERSION",
    "FrameObservation",
    "equipment_key",
    "frame_observations_from_measurements",
    "setting_of_each_frame",
]

SKY_RATE_METRIC = "frame.sky_rate_e_per_s_per_px"
"""The sky background of a frame."""

SKY_RATE_VERSION = 3
"""The definition version of that metric this library was written for. A row
of another version is not used."""


@dataclass(frozen=True)
class FrameObservation:
    """What is known about one frame.

    Parameters
    ----------
    frame_id : `str`
        The frame's id in the measurement store.
    capture_setting : `CaptureSetting`
        The equipment and exposure settings of the frame.
    night_id : `str` or `None`, optional
        The observing night the frame belongs to.
    epoch_seconds : `float` or `None`, optional
        The middle of the exposure, in seconds since the Unix epoch.
    ra_deg, dec_deg : `float` or `None`, optional
        Where the frame points (ICRS), in degrees.
    sky_rate_e_per_s_per_px : `float` or `None`, optional
        The sky background, in electrons per second per pixel.
    """

    frame_id: str
    capture_setting: CaptureSetting
    night_id: str | None = None
    epoch_seconds: float | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    sky_rate_e_per_s_per_px: float | None = None


def equipment_key(setting: CaptureSetting) -> str:
    """Name the equipment of a capture setting.

    The key holds the camera, telescope, filter, gain setting, offset and
    binning. It does not hold the exposure time, because the sky rate per
    second does not depend on it.

    Parameters
    ----------
    setting : `CaptureSetting`
        A capture setting.

    Returns
    -------
    key : `str`
        For example ``"ASI533MM|RC8|L|gain100|offset10|bin1"``. A missing
        part is written as ``"?"``.
    """
    parts = (
        ("", setting.telescope),
        ("", setting.filter_name),
        ("gain", setting.gain),
        ("offset", setting.offset),
        ("bin", setting.binning),
    )
    return "|".join([
        setting.camera,
        *("?" if value is None else f"{prefix}{value}" for prefix, value in parts),
    ])


def setting_of_each_frame(
    measurements: Iterable[QualityMeasurement], capture_settings: Container[int]
) -> dict[str, int]:
    """Find the capture setting each frame was taken with.

    The row of the frame's own sky measurement says it. A frame without one
    gets the setting of its first other row.

    Parameters
    ----------
    measurements : `~collections.abc.Iterable` [`QualityMeasurement`]
        Rows from the measurement store.
    capture_settings : `~collections.abc.Container` [`int`]
        The ids of the known settings. Any other id is left out.

    Returns
    -------
    setting_by_frame : `dict` [`str`, `int`]
        The id of the setting, by frame id.
    """
    found: dict[str, int] = {}
    for row in measurements:
        setting_id = row.subject.capture_setting_id
        if (
            row.subject.level != SubjectLevel.FRAME
            or setting_id is None
            or setting_id not in capture_settings
        ):
            continue
        if row.metric == SKY_RATE_METRIC:
            found[row.subject.subject_id] = setting_id
        else:
            found.setdefault(row.subject.subject_id, setting_id)
    return found


def frame_observations_from_measurements(
    measurements: Sequence[QualityMeasurement],
    capture_settings: Mapping[int, CaptureSetting],
    epochs: Mapping[str, float],
    directions: Mapping[str, tuple[float, float]],
) -> list[FrameObservation]:
    """Turn stored frame measurements into one observation for each frame.

    The newest sky rate is used. A color frame has one for each of its planes,
    and gets their median.

    Parameters
    ----------
    measurements : `~collections.abc.Sequence` [`QualityMeasurement`]
        Rows from the measurement store. A frame is listed when one of its
        rows names a known capture setting.
    capture_settings : `~collections.abc.Mapping` [`int`, `CaptureSetting`]
        The capture settings by id.
    epochs : `~collections.abc.Mapping` [`str`, `float`]
        The middle of each frame's exposure, by frame id.
    directions : `~collections.abc.Mapping` [`str`, `tuple`]
        The right ascension and declination each frame points at, in degrees.

    Returns
    -------
    observations : `list` [`FrameObservation`]
        One for each frame, in frame-id order.
    """
    nights: dict[str, str | None] = {}
    newest: dict[tuple[str, str | None], QualityMeasurement] = {}
    for row in measurements:
        subject = row.subject
        if subject.level != SubjectLevel.FRAME:
            continue
        nights.setdefault(subject.subject_id, subject.observing_night_id)
        if row.metric == SKY_RATE_METRIC:
            key = (subject.subject_id, subject.channel)
            if key not in newest or _age(row) >= _age(newest[key]):
                newest[key] = row
    skies: dict[str, list[float]] = defaultdict(list)
    for (frame_id, _channel), row in newest.items():
        if row.definition_version == SKY_RATE_VERSION and row.value is not None:
            skies[frame_id].append(row.value)
    observations = []
    for frame_id, setting_id in sorted(setting_of_each_frame(measurements, capture_settings).items()):
        ra_deg, dec_deg = directions.get(frame_id, (None, None))
        observations.append(
            FrameObservation(
                frame_id=frame_id,
                capture_setting=capture_settings[setting_id],
                night_id=nights[frame_id],
                epoch_seconds=epochs.get(frame_id),
                ra_deg=ra_deg,
                dec_deg=dec_deg,
                sky_rate_e_per_s_per_px=median(skies[frame_id]) if frame_id in skies else None,
            )
        )
    return observations


def _age(row: QualityMeasurement) -> tuple[datetime, int]:
    """Give the key that sorts rows from the oldest to the newest.

    Returns
    -------
    age : `tuple` [`datetime.datetime`, `int`]
        When the row was measured, and its id.
    """
    return row.measured_at, row.row_id or 0
