"""Purpose: Review the star shapes of a target against the equipment's history.

Description: Reads the stored star-shape measurements of a target's frames
(and its stack, when the stack has them) and the frames the stacker set aside
as trailed, works out the equipment's own roundness limit for frames and the
library's stack baseline, and hands them to
`analytics.star_shape_review.judge_star_shape`. Nothing here writes.

The review is asked for on every visit to the Image Processing screen, so
its slow parts are kept in the context's `star_shape_cache` (a
`VersionedCache`) until the data behind them change:

* the target's stored star-shape numbers, until the science library's data
  version of the target's quality rows changes
  (``quality.records.get_data_version``). They are then read again; the
  science library reads only the rows written since its last read;
* the frame roundness limit, until the data it is worked out from change
  (`roundness_limit_data_version`): the session and guiding records, the
  equipment, site and configuration, and the measured frames of the nights
  it uses. A frame that is indexed but not yet measured does not rebuild it.
  The frames' part of that version is kept too (`kept_roundness_signature`),
  so while no frame row and no frame changes, no frame row is read.
  Live guiding samples are counted only in coarse steps, as for a target
  report, so live guiding does not rebuild it on every call;
* the stack baseline, until any stack-level quality row changes (the
  science library's opaque ``quality.stacks.get_data_version``).

The set-aside listing is not kept here; it is read once per review.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import TYPE_CHECKING

from astrometricslib import Target
from astrometricslib.arguments import FrameChoice, Page, observing_night_id
from astrometricslib.exceptions import FITS_READ_ERRORS, AstrometricsError, InvalidArgumentError
from wayfindinglib.analytics.capture_history import roundness_baseline_signature
from wayfindinglib.analytics.data_versions import library_data_version, report_context_version
from wayfindinglib.analytics.night_index import NightFrame, build_night_index
from wayfindinglib.analytics.star_definitions import PRESENT_STAR_DEFINITION
from wayfindinglib.analytics.star_shape_review import (
    ROUNDNESS_LIMIT_NAME,
    StoredShapeRows,
    judge_star_shape,
    read_stack_roundness_low_limit,
    read_star_shape_rows,
    read_stored_shape_rows,
)
from wayfindinglib.models.session.star_shape_review import StarShapeReview
from wayfindinglib.tasks.control_tasks import night_analysis

if TYPE_CHECKING:
    from collections.abc import Hashable

    from wayfindinglib.api.observatory.context import ControlContext

logger = logging.getLogger(__name__)


def frame_paths_of(frames: FrameChoice | None) -> list[str] | None:
    """Turn a frame choice into the paths of its frames.

    Parameters
    ----------
    frames : `FrameChoice` or `None`
        A page or list of frame records, or a list of paths.

    Returns
    -------
    paths : `list` [`str`] or `None`
        The frames' paths, or `None` for no choice (every frame).

    Raises
    ------
    InvalidArgumentError
        If `frames` is a page cut short by its ``limit``.
    """
    if frames is None:
        return None
    if isinstance(frames, Page) and not frames.is_complete:
        raise InvalidArgumentError("frames is a page cut short by limit; ask for every matching frame.")
    return [str(getattr(frame, "path", frame)) for frame in frames]


def get_star_shape_review(
    context: ControlContext,
    target: Target,
    night: str | None = None,
    frames: FrameChoice | None = None,
) -> StarShapeReview:
    """Judge how round the stars of a target are, and what the stretch means.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the science library and the recorded sessions.
    target : `Target`
        The target.
    night : `str`, optional
        Judge only this observing night's frames. The roundness limit then
        uses only earlier nights, so a bad night cannot make itself normal.
    frames : `FrameChoice`, optional
        Judge only these frames.

    Returns
    -------
    review : `StarShapeReview`
        The verdicts, the set-aside frames, the typical elongation and the
        per-frame series.
    """
    frame_paths = frame_paths_of(frames)
    stored = kept_shape_rows(context, target.id)
    rows, stack, set_aside = read_star_shape_rows(
        context.astrometrics, target, night, frame_paths, stored=stored
    )
    limit = kept_roundness_limit(context, night, stored.definition_version) if rows else None
    stack_limit = None
    if stack is not None and stack.elongation is not None:
        stack_limit = kept_stack_roundness_low_limit(context, stack.path, stored.stack_definition_version)
    scope = "frame_list" if frame_paths is not None else ("night" if night is not None else None)
    return judge_star_shape(
        target.id,
        rows,
        stack,
        limit,
        scope,
        set_aside=set_aside,
        stack_roundness_low_limit=stack_limit,
    )


def kept_shape_rows(context: ControlContext, target_id: str) -> StoredShapeRows:
    """Give a target's stored star-shape numbers, read again only on change.

    The numbers are kept with the science library's opaque data version of
    the target's quality rows (``quality.records.get_data_version``), so a
    new frame of another target, or a change to the target's document alone,
    reads nothing. When the version changes (a frame of the target was
    measured, measured again or deleted), the numbers are read again. The
    science library reads only the rows written since its last read, so
    the answer is the same as a full read.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the science library and the cache.
    target_id : `str`
        The target's id.

    Returns
    -------
    stored : `StoredShapeRows`
        The numbers. The same object is handed to every caller while the
        target's quality rows stay the same; it is not changed by anyone.
    """

    def read_version() -> str | None:
        """Read the data version of the target's quality rows.

        Returns
        -------
        version : `str` or `None`
            The science library's opaque version, or `None` when it could
            not be read (the numbers are then read and not kept).
        """
        try:
            return context.astrometrics.quality.records.get_data_version(target=Target(id=target_id))
        except AstrometricsError as error:
            logger.warning("Could not read the data version of %s: %s", target_id, error)
            return None

    return context.star_shape_cache.get_or_build(
        ("star_shape_rows", target_id),
        read_version,
        lambda: read_stored_shape_rows(context.astrometrics, target_id),
        copy_result=False,
    )


def roundness_limit_data_version(context: ControlContext, night: str | None) -> Hashable | None:
    """Work out the version of the data the frame roundness limit uses.

    The limit is the low limit of the nights' median roundness of
    this equipment's frames (`collect_capture_baseline_values`). It reads:

    * the light frames of the active telescope and camera, with their stored
      star width and elongation rows. Only the nights before `night` count,
      or every night when `night` is `None`. So with a night, a frame taken
      that night or later does not change the limit; without one, tonight's
      frames do, once tonight has enough measured frames;
    * the guide cadence, the median over every recorded night of this
      equipment's guiding, because only frames longer than a few guide
      cycles count. This reads the Ekos session records, the guiding runs
      and the guiding samples, including tonight's live ones;
    * the active equipment and site, and the configuration.

    Live samples can therefore move the limit, but only through tonight's
    share of the median cadence, and only when it moves the shortest
    counted exposure past a frame's exposure time. Rebuilding on every
    sample (every few seconds) would rebuild the whole envelope on every
    call during a night. So the records are watched as a target report
    watches them (`report_context_version`): every Ekos session record,
    guiding run, site record, guide log sync, equipment and configuration
    change counts exactly, and live samples count only in steps of
    ``REPORT_COARSE_STEP`` (about 3.7 hours of guiding). That is
    the most a kept limit can lag behind the live samples; a guiding run
    being saved or a log sync ends the lag at once.

    The frames are watched exactly, but only those that can change a
    night's median roundness (`roundness_baseline_signature`): frames that
    are not spectral and have both a usable star width and a usable
    elongation, of nights with at least the minimum number of them, each
    with its night, exposure time and elongation. The frames come from the
    index of the nights (`build_night_index`, which keeps each target's
    frames until its document changes) and the kept measurements of every
    frame (`night_analysis.kept_frame_measurements`). The signature itself
    is kept until the frames or the measurements' data version change
    (`kept_roundness_signature`), so an unchanged library reads no frame
    rows here. So a frame that has
    just been indexed and not yet measured leaves the version as it is;
    its width and elongation rows, or a change of exposure time, spectral
    flag or night of a measured frame, change it. A frame that is removed
    or set aside leaves the target's frame list and changes it too.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the configuration, the record store and the science library.
    night : `str` or `None`
        The night the limit is for, as in `kept_roundness_limit`.

    Returns
    -------
    version : `~collections.abc.Hashable` or `None`
        Equal for two calls only when none of those inputs changed (apart
        from live samples within one coarse step). `None` when it cannot be
        worked out, so the limit is not kept.
    """
    records = report_context_version(context.config, context.butler)
    index = build_night_index(context, observing_night_id(time.time()) if night is None else night)
    if records is None or index is None:
        return None
    frames = index.frames if night is None else index.finished_frames
    try:
        signature = kept_roundness_signature(context, night, frames)
    except (AstrometricsError, sqlite3.Error, *FITS_READ_ERRORS) as error:
        logger.warning("Could not read the frames' stored measurements: %s", error)
        return None
    return (records, night, signature)


def kept_roundness_signature(
    context: ControlContext, night: str | None, frames: tuple[NightFrame, ...]
) -> Hashable:
    """Give the roundness signature, worked out again only on change.

    The signature (`roundness_baseline_signature`) is made from the frames
    and the stored measurements of every frame. Getting those measurements
    can mean reading every frame row of the library (about 0.75 s on the
    real library), for example the first time, or after the shared review
    cache dropped them. So the signature is kept in the context's
    `star_shape_cache` with a key made of two parts:

    * the science library's opaque data version of the stored frame
      measurements (`night_analysis.frame_measurement_version`), a few
      short queries that read no frame rows. Equal versions mean the
      measurements are the same, as `night_analysis.kept_frame_measurements`
      also assumes;
    * the frames themselves. The night index hands over the same frame
      objects while the targets' documents stay the same, so comparing them
      is quick.

    While both stay the same, the kept signature is given and no frame row
    is read. When either changes, the signature is worked out again from
    the kept measurements (the science library then reads only the rows
    written since its last read). So the answer always equals a fresh
    `roundness_baseline_signature`, and two calls give equal signatures
    exactly when fresh ones would be equal.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the configuration, the science library and the caches.
    night : `str` or `None`
        Leave out this night and later ones, as in
        `roundness_baseline_signature`.
    frames : `tuple` [`NightFrame`, ...]
        The frames the limit uses, from the night index.

    Returns
    -------
    signature : `~collections.abc.Hashable`
        See `roundness_baseline_signature`.

    Notes
    -----
    When the stored measurements must be read and cannot be, the library's
    error (`AstrometricsError`, `sqlite3.Error` or a file error) comes
    through to the caller, and nothing is kept. When the data version
    cannot be read, the signature is worked out from the measurements and
    not kept, as before this cache existed.
    """
    measurement_version = night_analysis.frame_measurement_version(context)

    def build() -> Hashable:
        """Work out the signature from the kept frame measurements.

        Returns
        -------
        signature : `~collections.abc.Hashable`
            See `roundness_baseline_signature`.
        """
        stored = night_analysis.kept_frame_measurements(context, measurement_version)
        return roundness_baseline_signature(frames, stored, night)

    version = None if measurement_version is None else (measurement_version, frames)
    return context.star_shape_cache.get_or_build(
        ("roundness_signature", night), version, build, copy_result=False
    )


def kept_roundness_limit(
    context: ControlContext, night: str | None, definition_version: int = PRESENT_STAR_DEFINITION
) -> float | None:
    """Give the frame roundness limit, worked out again only on change.

    The limit is one value of the performance envelope, which takes
    about a second to build. It is kept with `roundness_limit_data_version`,
    which follows only what the limit is worked out from, so live guiding
    samples and new frames of nights it does not use leave it as it is.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the active equipment, the recorded data and the cache.
    night : `str` or `None`
        Use only the nights before this one.
    definition_version : `int`, optional
        How the judged frames' stars were measured.

    Returns
    -------
    limit : `float` or `None`
        The limit, or `None` when no equipment is active, the history is too
        short, or it was measured in another way than the judged frames.
    """

    def build() -> tuple[float | None, int]:
        """Work out the envelope and read the limit from it.

        Returns
        -------
        limit : `float` or `None`
            The limit.
        version : `int`
            How the stars behind it were measured.
        """
        contexts, runs = night_analysis.recorded_sessions(context)
        envelope = night_analysis.performance_envelope(context, None, night, contexts, runs, {})
        if envelope is None:
            return None, PRESENT_STAR_DEFINITION
        return envelope.value(ROUNDNESS_LIMIT_NAME), envelope._star_definition_version

    limit, version = context.star_shape_cache.get_or_build(
        ("star_roundness_limit", night), lambda: roundness_limit_data_version(context, night), build
    )
    return limit if version == definition_version else None


def kept_stack_roundness_low_limit(
    context: ControlContext, stack_subject: str, definition_version: int = PRESENT_STAR_DEFINITION
) -> float | None:
    """Give the stack baseline, worked out again only on change.

    The baseline reads the stored elongation of every library stack, so it
    is kept until any stack-level quality row changes
    (``quality.stacks.get_data_version``). A new frame does not change it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the science library, the configuration and the cache.
    stack_subject : `str`
        The stack being judged, which must not set its own limit.
    definition_version : `int`, optional
        How that stack's elongation was measured.

    Returns
    -------
    limit : `float` or `None`
        See `read_stack_roundness_low_limit`.
    """
    return context.star_shape_cache.get_or_build(
        ("stack_roundness_low_limit", stack_subject, definition_version),
        lambda: library_data_version(
            lambda: context.astrometrics.quality.stacks.get_data_version(), "the stack data"
        ),
        lambda: read_stack_roundness_low_limit(context.astrometrics, stack_subject, definition_version),
    )
