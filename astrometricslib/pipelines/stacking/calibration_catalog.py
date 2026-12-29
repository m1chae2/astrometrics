"""Purpose: The reads behind the calibration sub-API.

Description: The public read methods of `CalibrationCatalog` and of its
`frames` child are thin wrappers. Each one calls one function here, which
works on the library's index of calibration frames (`CalibrationLibrary`):

* `query_calibration_sets`: the dark, bias and flat sets the library holds,
  how many frames each has and how good it is.
* `query_calibration_frames`: the files of those sets.
* `match_calibration`: groups light frames by setting and runs the
  stacker's own dark, bias and flat selection for each group.

No function here opens a frame. A set is judged from the numbers that
`calibration_changes.py` stored when the frames were added, so a query is
quick. The calls that change the library are in that module too.
"""

import logging
import os
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any

from astrometricslib._internal.drivers.calibration_library import (
    CalibrationLibrary,
    DarkOrBiasGroup,
    FlatGroup,
    format_binning,
)
from astrometricslib._internal.drivers.camera_profile_store import camera_identity, resolve_camera_profile
from astrometricslib.foundation.arguments import check_choice, check_limit
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.versioned_cache import VersionedCache
from astrometricslib.models.calibration_inventory import (
    CalibrationFrame,
    CalibrationMatch,
    CalibrationSet,
    FlatSetAssessment,
)
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.quality.capture_setting import CaptureSetting
from astrometricslib.models.quality.measurement import SubjectLevel
from astrometricslib.models.stellar_source import CalibrationGroupMatch
from astrometricslib.models.target import FrameCapture, FrameExclusion, FrameRecord
from astrometricslib.pipelines.shared.frame_choice import FrameChoice, frames_from_choice
from astrometricslib.pipelines.shared.quality.frame_selection import filter_matches
from astrometricslib.pipelines.shared.quality.metrics import CALIBRATION_FRAME_METRICS, FRAME_METRICS
from astrometricslib.pipelines.stacking.frame_queries import FRAME_STATUSES
from astrometricslib.pipelines.stacking.pre_processing.calibration_assessment import (
    MEASURE_AGAIN,
    combine_status,
    flat_set_checks,
    summarize_checks,
    unmeasured_flat_checks,
)
from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import assessment_basis
from astrometricslib.utilities.iso_text import setting_number

__all__ = [
    "CALIBRATION_KINDS",
    "calibration_frames",
    "match_calibration",
    "query_calibration_frames",
    "query_calibration_sets",
    "stored_flat_assessment",
]

CALIBRATION_KINDS: tuple[str, ...] = ("dark", "bias", "flat")
"""The kinds of calibration frame, in the order every answer lists them."""

# The definition version of each metric a calibration judgement reads. A stored
# row of another version is not used, so a redefined metric is never mixed
# with the old numbers.
_CURRENT_VERSIONS = {
    spec.name: spec.definition_version for spec in (*FRAME_METRICS, *CALIBRATION_FRAME_METRICS)
}

logger = logging.getLogger(__name__)

type _Group = DarkOrBiasGroup | FlatGroup


def _groups_of(library: CalibrationLibrary, kind: str) -> list[_Group]:
    """List the sets of one kind as the index files them.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    kind : {"dark", "bias", "flat"}
        The kind.

    Returns
    -------
    groups : `list` [`DarkOrBiasGroup` or `FlatGroup`]
        The sets, in the order the index holds them. Whether the files still
        exist is not looked up.
    """
    if kind == "flat":
        return list(library.list_flat_groups(validate_paths=False))
    return list(library.list_calibration_sets(kind, validate_paths=False))


def _chosen_groups(
    library: CalibrationLibrary,
    config: AppConfiguration | None,
    kind: str | None,
    configuration: ObservatoryConfiguration | None,
) -> Iterator[tuple[str, int, _Group]]:
    """Go through the sets of a kind that belong to some equipment.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration` or `None`
        The settings that hold the camera profiles, so a camera matches in
        any spelling its profile lists.
    kind : `str` or `None`
        Only this kind.
    configuration : `ObservatoryConfiguration` or `None`
        Only the sets of its camera, and for flats of its telescope.

    Yields
    ------
    kind, position, group : `tuple`
        The kind, the set's place among all sets of that kind, and the set.
    """
    wanted = None
    if configuration is not None:
        camera = configuration.camera
        wanted = {camera_identity(name, config) for name in (camera.name, *camera.aliases)}
    for label in CALIBRATION_KINDS:
        if kind not in (None, label):
            continue
        for position, group in enumerate(_groups_of(library, label)):
            if configuration is not None and wanted is not None:
                if camera_identity(group.camera, config) not in wanted:
                    continue
                if (
                    isinstance(group, FlatGroup)
                    and group.telescope.casefold() != configuration.telescope.name.casefold()
                ):
                    continue
            yield label, position, group


def _identity(kind: str, group: _Group) -> dict[str, Any]:
    """Write a set's kind and settings under the names of `CalibrationSet`.

    Parameters
    ----------
    kind : `str`
        The kind.
    group : `DarkOrBiasGroup` or `FlatGroup`
        The set.

    Returns
    -------
    identity : `dict` [`str`, `Any`]
        The kind, the camera and the settings.
    """
    across, _, down = group.binning.partition("x")
    identity: dict[str, Any] = {
        "kind": kind,
        "camera": group.camera,
        "gain": group.gain,
        "offset": group.offset,
        "binning": int(across) if across == down else None,
    }
    if isinstance(group, FlatGroup):
        identity |= {"telescope": group.telescope, "filter": _filter_of(group)}
    else:
        identity |= {"exposure_s": group.exposure_s, "sensor_temperature_c": group.temperature_c}
    return identity


def _filter_of(group: FlatGroup) -> FilterType | None:
    """Read the filter a flat set is filed under.

    Parameters
    ----------
    group : `FlatGroup`
        The set.

    Returns
    -------
    filter : `FilterType` or `None`
        The filter, or `None` when the name is not one the library knows.
    """
    try:
        return FilterType(group.filter)
    except ValueError:
        return FilterType.__members__.get(group.filter)


def query_calibration_sets(
    library: CalibrationLibrary,
    config: AppConfiguration,
    kind: str | None = None,
    *,
    configuration: ObservatoryConfiguration | None = None,
    limit: int | None = None,
    offset: int = 0,
    cache: VersionedCache,
) -> Page[CalibrationSet]:
    """List the calibration sets, how many frames each has and how good it is.

    A dark or bias set is judged from the numbers stored for each of its
    frames, against limits taken from the equipment: the camera profile's read
    noise and bias level, and the bias frames of the same setting. A flat set
    is judged from the numbers stored for the whole set. A check that has no
    reference, or whose numbers are not stored, is ``not_checked`` with the
    reason. No frame is opened and nothing is written.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings: the camera profiles and the fewest frames of a master.
    kind : {"dark", "bias", "flat"}, optional
        Only this kind. `None` lists all three, darks first.
    configuration : `ObservatoryConfiguration`, optional
        Only the sets of its camera, and for flats of its telescope.
    limit : `int`, optional
        Most sets to return. `None` returns every match, and 0 only counts.
    offset : `int`, optional
        How many matches to skip first.
    cache : `VersionedCache`
        Keeps the dark and bias judgements until their inputs change.

    Returns
    -------
    page : `Page` [`CalibrationSet`]
        The sets.

    Notes
    -----
    Raises `InvalidArgumentError` if the kind is unknown or the paging is
    not valid.
    """
    if kind is not None:
        check_choice("kind", kind, CALIBRATION_KINDS)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    page = Page.of(list(_chosen_groups(library, config, kind, configuration)), offset=offset, limit=limit)
    judged = {label: _judged_sets(library, config, label, cache) for label in {item[0] for item in page}}
    return Page(
        items=tuple(judged[label][position] for label, position, _ in page),
        total=page.total,
        next_offset=page.next_offset,
    )


def _judged_sets(
    library: CalibrationLibrary, config: AppConfiguration, kind: str, cache: VersionedCache
) -> list[CalibrationSet]:
    """Judge every set of one kind.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    kind : {"dark", "bias", "flat"}
        The kind.
    cache : `VersionedCache`
        Keeps the dark and bias judgements. It belongs to one catalog, so one
        library, and the kind alone is the key.

    Returns
    -------
    sets : `list` [`CalibrationSet`]
        The sets, in the order of `_groups_of`.
    """
    groups = _groups_of(library, kind)
    if kind == "flat":
        minimum_frames = config.get_minimum_calibration_frames()
        return [_judge_flat_set(library, group, minimum_frames) for group in groups]
    return cache.get_or_build(
        ("sets", kind),
        lambda: _judgement_version(library, config, kind, groups),
        lambda: _judge_dark_or_bias_sets(library, config, kind, groups),
    )


def stored_flat_assessment(
    library: CalibrationLibrary, group: FlatGroup
) -> tuple[FlatSetAssessment | None, str]:
    """Read what was measured on a set of flats, if it still holds.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    group : `FlatGroup`
        The set.

    Returns
    -------
    assessment : `FlatSetAssessment` or `None`
        The stored numbers, or `None`.
    reason : `str`
        Why there are none. Empty when there are.
    """
    stored = library.flat_measurements.get(group.key)
    if stored is None:
        return None, f"none of the {len(group.paths)} flat frame(s) has been measured yet; {MEASURE_AGAIN}"
    if set(stored["frames"]) != set(group.paths):
        return None, f"frames were added or removed since these flats were measured; {MEASURE_AGAIN}"
    if stored["basis"] != assessment_basis(group.camera):
        return None, f"a limit or the camera profile changed since these flats were measured; {MEASURE_AGAIN}"
    return FlatSetAssessment.model_validate(stored["assessment"]), ""


def _judge_flat_set(library: CalibrationLibrary, group: FlatGroup, minimum_frames: int) -> CalibrationSet:
    """Judge one flat set from its stored numbers.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    group : `FlatGroup`
        The set.
    minimum_frames : `int`
        The configured fewest frames a master may be built from.

    Returns
    -------
    calibration_set : `CalibrationSet`
        The set.
    """
    frame_count = len(group.paths)
    assessment, missing = stored_flat_assessment(library, group)
    if assessment is None:
        checks = unmeasured_flat_checks(frame_count, minimum_frames, missing)
        status = combine_status(checks)
        return CalibrationSet(
            frame_count=frame_count,
            unique_frame_count=frame_count,
            status="not_checked" if status == "good" else status,
            reason=missing if status == "good" else summarize_checks(checks),
            checks=checks,
            **_identity("flat", group),
        )
    checks = flat_set_checks(assessment, minimum_frames)
    return CalibrationSet(
        frame_count=frame_count,
        unique_frame_count=assessment.frame_count,
        measured_frame_count=frame_count,
        status=combine_status(checks),
        reason=summarize_checks(checks),
        checks=checks,
        smoothing_sigma_pixels=assessment.smoothing_sigma_pixels,
        **_identity("flat", group),
    )


def _judgement_version(
    library: CalibrationLibrary, config: AppConfiguration, kind: str, groups: list[Any]
) -> tuple[Any, ...]:
    """Work out a sign for the judgement of the dark or bias sets.

    The sign changes whenever the judgement would. Every run that measures
    calibration frames, in this process or another, ends by saving the
    calibration index, so the index file's time stands for the stored
    numbers. The sign also holds the sets, the bias sets that serve as
    reference, the camera profiles and the configured fewest frames.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    kind : {"dark", "bias"}
        The kind of the sets.
    groups : `list` [`DarkOrBiasGroup`]
        The sets to judge.

    Returns
    -------
    version : `tuple`
        A hashable sign.
    """
    try:
        state = os.stat(config.get_library_file_path("calibration_frames.json"))
        saved = (state.st_mtime_ns, state.st_size)
    except OSError:
        saved = None
    bias_groups = _groups_of(library, "bias") if kind == "dark" else []
    return (
        saved,
        config.get_minimum_calibration_frames(),
        tuple(
            (*sorted(_identity(label, group).items(), key=lambda item: item[0]), tuple(group.paths))
            for label, some in ((kind, groups), ("bias", bias_groups))
            for group in some
        ),
        tuple(repr(resolve_camera_profile(name, config)) for name in sorted({g.camera for g in groups})),
    )


def _judge_dark_or_bias_sets(
    library: CalibrationLibrary, config: AppConfiguration, kind: str, groups: list[Any]
) -> list[CalibrationSet]:
    """Judge the dark or bias sets from the stored numbers.

    Nothing is measured here: a frame with no stored numbers makes its
    checks ``not_checked`` with the reason.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration`
        The settings.
    kind : {"dark", "bias"}
        The kind of the sets.
    groups : `list` [`DarkOrBiasGroup`]
        The sets to judge.

    Returns
    -------
    sets : `list` [`CalibrationSet`]
        One record per set, in the same order.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
    from astrometricslib.pipelines.shared.quality.calibration_frame_measurement import calibration_subject_id
    from astrometricslib.pipelines.stacking.pre_processing.calibration_assessment import (
        assess_dark_or_bias_frames,
        build_bias_reference,
        frame_facts_from_rows,
        set_of_judgement,
    )

    if not groups:
        return []
    store = QualityStore(quality_database_path(config))
    bias_groups = _groups_of(library, "bias") if kind == "dark" else []
    subject_paths = {
        calibration_subject_id(path, "bias"): path for item in bias_groups for path in item.paths
    }
    subject_paths.update({calibration_subject_id(path, kind): path for item in groups for path in item.paths})
    # Only the frames of these sets are read, not every dark and bias frame
    # of every camera (about 20 000 rows on a large library).
    rows = [
        row
        for row in store.query(level=SubjectLevel.FRAME, subject_ids=sorted(subject_paths))
        if row.definition_version == _CURRENT_VERSIONS.get(row.metric)
    ]
    facts = frame_facts_from_rows(rows, subject_paths)
    minimum_frames = config.get_minimum_calibration_frames()
    sets = []
    for group in groups:
        reference = None
        if kind == "dark":
            reference = build_bias_reference([
                facts[path]
                for bias_group in bias_groups
                if isinstance(bias_group, DarkOrBiasGroup) and bias_group.has_setting_of(group)
                for path in bias_group.paths
                if path in facts
            ])
        judgement = assess_dark_or_bias_frames(
            kind,
            group.paths,
            facts,
            minimum_frames=minimum_frames,
            profile=resolve_camera_profile(group.camera, config),
            setting=(group.gain, group.offset, group.binning),
            exposure_s=group.exposure_s,
            reference=reference,
        )
        sets.append(set_of_judgement(judgement, **_identity(kind, group)))
    return sets


def calibration_frames(
    library: CalibrationLibrary,
    config: AppConfiguration | None,
    kind: str | None = None,
    configuration: ObservatoryConfiguration | None = None,
) -> list[CalibrationFrame]:
    """List the files of the calibration sets, each file once.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration` or `None`
        The settings that hold the camera profiles.
    kind : `str`, optional
        Only this kind.
    configuration : `ObservatoryConfiguration`, optional
        Only the frames of its camera, and for flats of its telescope.

    Returns
    -------
    frames : `list` [`CalibrationFrame`]
        The frames, set by set. A dark the defect check leaves out of the
        master holds its reason in ``exclusion``.
    """
    frames: dict[str, CalibrationFrame] = {}
    for label, _, group in _chosen_groups(library, config, kind, configuration):
        identity = _identity(label, group)
        settings = {name: value for name, value in identity.items() if name not in ("kind", "telescope")}
        settings["filter"] = settings.get("filter") or FilterType.NONE
        capture = FrameCapture(**{
            **settings,
            "gain": setting_number(group.gain),
            "offset": setting_number(group.offset),
        })
        for path in group.paths:
            verdict = library.dark_defect_verdicts.get(path, {}) if label == "dark" else {}
            exclusion = None
            if verdict.get("verdict") == "omit":
                exclusion = FrameExclusion(
                    kind="defect", reason=verdict.get("reason", ""), original_path=path
                )
            taken = library.frame_time(path)
            started_at = None if taken is None else datetime.fromtimestamp(taken, UTC)
            frames.setdefault(
                path,
                CalibrationFrame(
                    path=path,
                    kind=label,
                    capture=capture.model_copy(update={"started_at": started_at}),
                    exclusion=exclusion,
                ),
            )
    return list(frames.values())


def query_calibration_frames(
    library: CalibrationLibrary,
    config: AppConfiguration | None,
    kind: str | None = None,
    *,
    configuration: ObservatoryConfiguration | None = None,
    filter: FilterType | str | None = None,
    status: str = "included",
    limit: int | None = None,
    offset: int = 0,
) -> Page[CalibrationFrame]:
    """List dark, bias and flat files of the library.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    config : `AppConfiguration` or `None`
        The settings that hold the camera profiles.
    kind : {"dark", "bias", "flat"}, optional
        Only this kind.
    configuration : `ObservatoryConfiguration`, optional
        Only the frames of its camera, and for flats of its telescope.
    filter : `FilterType` or `str`, optional
        Only flats taken through this filter, ignoring case.
    status : {"included", "excluded"}, optional
        The frames the stacker uses, or the ones it leaves out.
    limit : `int`, optional
        Most frames to return. `None` returns every match, and 0 only counts.
    offset : `int`, optional
        How many matches to skip first.

    Returns
    -------
    page : `Page` [`CalibrationFrame`]
        The frames.

    Notes
    -----
    Raises `InvalidArgumentError` if a choice is unknown or the paging is not
    valid.
    """
    if kind is not None:
        check_choice("kind", kind, CALIBRATION_KINDS)
    check_choice("status", status, FRAME_STATUSES)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    frames = [
        frame
        for frame in calibration_frames(library, config, kind, configuration)
        if frame.status == status
        and (filter is None or (frame.kind == "flat" and filter_matches(frame.capture.filter, filter)))
    ]
    return Page.of(frames, offset=offset, limit=limit)


def _selection_to_match(selection: Any, kind: str, setting_text: str) -> CalibrationGroupMatch:
    """Turn one calibration selection into the match record a screen shows.

    Parameters
    ----------
    selection : `CalibrationSelection`
        What the library chose for the lights (frames and flags).
    kind : `str`
        ``"dark"``, ``"bias"`` or ``"flat"``.
    setting_text : `str`
        The light settings in words, such as ``"gain 100, offset 10"``.

    Returns
    -------
    match : `CalibrationGroupMatch`
        The count, the files, the fallbacks and the problem. A blocking flag
        or an empty choice gives a ``problem``.
    """
    count = len(selection.frames)
    blocking = list(selection.blocking_flags)
    problem = ""
    if blocking:
        problem = "; ".join(blocking)
    elif count == 0:
        problem = f"no {kind} frames at {setting_text}"
    return CalibrationGroupMatch(
        count=count,
        fallbacks=[] if problem else list(selection.flags),
        problem=problem,
        files=list(selection.frames),
    )


def _match_settings(
    library: CalibrationLibrary, settings: Sequence[CaptureSetting]
) -> list[CalibrationMatch]:
    """Say which calibration the stacker would use for pictures not yet taken.

    Returns
    -------
    matches : `list` [`CalibrationMatch`]
        One entry for each setting, in the order given, with no frames. A mark
        on a single dark is not a fallback here: it says nothing about whether
        the library covers the setting.
    """
    from astrometricslib._internal.drivers.batch_calibration import (
        UNKNOWN_GAIN,
        UNKNOWN_NAME,
        choose_for_settings,
    )

    answers: dict[CaptureSetting, CalibrationMatch] = {}
    for setting in settings:
        if setting in answers:
            continue
        filter_type = FrameRecord.model_validate({
            "path": "",
            "capture": {"filter": setting.filter_name or "NONE"},
        }).capture.filter
        binning = format_binning(setting.binning) if setting.binning else format_binning()
        exposure_s = setting.exposure_s or 0.0
        chosen = choose_for_settings(
            library,
            camera=setting.camera,
            telescope=setting.telescope,
            filter_type=filter_type,
            gain=setting.gain,
            offset=setting.offset,
            exposure_s=exposure_s,
            temperature_c=setting.temperature_c,
            binning=binning,
            light_label="the planned pictures",
            flag_log_level=logging.DEBUG,
            note_dark_marks=False,
        )
        setting_text = f"gain {chosen.gain}, offset {chosen.offset}, binning {chosen.binning}"
        answers[setting] = CalibrationMatch(
            camera=setting.camera or UNKNOWN_NAME,
            focal_length_mm=None if setting.focal_length_mm is None else round(setting.focal_length_mm),
            filter_name="None"
            if filter_type is FilterType.NONE
            else getattr(filter_type, "name", filter_type),
            gain=UNKNOWN_GAIN if setting.gain is None else str(setting.gain),
            offset=str(setting.offset or 0),
            binning=chosen.binning,
            exposure_s=exposure_s,
            frame_count=0,
            dark=_selection_to_match(chosen.dark, "dark", f"{exposure_s:g} s, {setting_text}"),
            bias=_selection_to_match(chosen.bias, "bias", setting_text),
            flat=_selection_to_match(chosen.flat, "flat", f"filter {chosen.filter_name}, {setting_text}"),
        )
    return [answers[setting] for setting in settings]


def match_calibration(
    library: CalibrationLibrary, frames: FrameChoice | Sequence[CaptureSetting]
) -> list[CalibrationMatch]:
    """Group light frames and say which calibration the stacker would use.

    The light frames are grouped by camera, optic, filter, gain, offset and
    exposure. For each group the library runs the same dark, flat and bias
    selection that the stacking stage runs (``choose_batch_calibration``),
    with the same inputs, so no matching rule is repeated here. A group says
    why when nothing matches (for example "no bias frames at gain 100,
    offset 10, binning 1x1"). Frames that are not light frames are left out.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    frames : `FrameChoice` or `~collections.abc.Sequence` [`CaptureSetting`]
        The frames: the page `targets.frames.query` returns or a list of
        frame records. A list of capture settings asks about pictures not yet
        taken; the answer then has one group for each, in the order given,
        with a ``frame_count`` of 0.

    Returns
    -------
    groups : `list` [`CalibrationMatch`]
        One entry per group, sorted by filter, gain, offset, exposure and
        optic.

    Notes
    -----
    Raises `InvalidArgumentError` if ``frames`` is a page cut short or
    holds paths (a path does not say which target it belongs to; give frame
    records).
    """
    from astrometricslib._internal.drivers.batch_calibration import (
        UNKNOWN_GAIN,
        UNKNOWN_NAME,
        choose_batch_calibration,
    )

    if isinstance(frames, Sequence) and frames and all(isinstance(item, CaptureSetting) for item in frames):
        return _match_settings(library, frames)
    records = frames_from_choice(frames)
    groups: dict[tuple[str, str, str, str, float, int | None], list[FrameRecord]] = {}
    for frame in records:
        capture = frame.capture
        filter_text = "None" if capture.filter is FilterType.NONE else capture.filter.name
        optic = None if capture.focal_length_mm is None else round(capture.focal_length_mm)
        key = (
            capture.camera or UNKNOWN_NAME,
            filter_text,
            UNKNOWN_GAIN if capture.gain is None else str(capture.gain),
            # An offset that is not known counts as 0, as in the choice below.
            str(capture.offset or 0),
            capture.exposure_s or 0.0,
            optic,
        )
        groups.setdefault(key, []).append(frame)

    matches = []
    for key in sorted(groups, key=lambda item: (item[1], item[2], item[3], item[4], item[5] or 0)):
        camera, filter_text, gain, offset, exposure_s, optic = key
        # This only shows the choice, and returns its fallbacks to the caller,
        # so the flag sentences are not logged as warnings on every call.
        chosen = choose_batch_calibration(library, groups[key], [], flag_log_level=logging.DEBUG)
        setting_text = f"gain {chosen.gain}, offset {chosen.offset}, binning {chosen.binning}"
        matches.append(
            CalibrationMatch(
                camera=camera,
                focal_length_mm=optic,
                filter_name=filter_text,
                gain=gain,
                offset=offset,
                binning=chosen.binning,
                exposure_s=exposure_s,
                frame_count=len(groups[key]),
                dark=_selection_to_match(chosen.dark, "dark", f"{exposure_s:g} s, {setting_text}"),
                bias=_selection_to_match(chosen.bias, "bias", setting_text),
                flat=_selection_to_match(chosen.flat, "flat", f"filter {chosen.filter_name}, {setting_text}"),
            )
        )
    return matches
