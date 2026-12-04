r"""Fill in the filters of the configurations and of the saved stacks.

A stack records the filter its frames were shot through (``filter``), and an
observatory configuration lists every filter its setup can shoot through
(``filters``, each with a ``grating`` flag). Both are new. This script fills
them from the frames of every target, in three parts:

1. Each stored configuration gets the filters its frames carry, named as the
   frames' FITS headers record them. A filter is a grating when its frames are
   spectral. Filters a configuration already lists are kept.
2. Each saved stack entry with no filter gets the filter of its frames. A
   spectral stack takes the grating its spectral frames carry. An image
   stack takes the filter named in its file name, or the one filter its
   frames have.
3. A target with a spectral stack (``spectral_stacking.stacked_image``) but no
   entry for it in ``stacks`` gets the entry, made like the stacking run makes
   one, with the setup and filter of its spectral frames.

A stack that no rule settles is listed and left as it is. A second run
changes nothing. Each changed target is saved through ``targets.update`` and
each configuration through ``observatories.configurations.update``.

Check first, then apply::

    python -m astrometricslib.scripts.backfill_stack_filters --dry-run

    python -m astrometricslib.scripts.backfill_stack_filters

Point ``ASTROMETRICS_CONFIG_PATH`` at another settings file to work on a copy
of the library.
"""

import argparse
import logging
import os
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from astrometricslib import Astrometrics, configure_logging
from astrometricslib._internal.drivers.observatory_configuration_store import ObservatoryConfigurationStore
from astrometricslib.foundation.config import get_configuration
from astrometricslib.models.observatory_configuration import Filter, ObservatoryConfiguration
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.pipelines.shared.equipment import find_stack_configuration_id
from astrometricslib.pipelines.shared.filter_selection import frame_filter_name
from astrometricslib.pipelines.shared.frame_grouping import frame_configuration_key
from astrometricslib.pipelines.shared.stack_entries import stack_entry_for_path
from astrometricslib.utilities.frame_identity import frame_is_spectral

logger = logging.getLogger(__name__)

# The short names the stacking run puts in a stack's file name.
_FILE_TAGS = {
    "LUMINANCE": "L",
    "RED": "R",
    "GREEN": "G",
    "BLUE": "B",
    "STAR ANALYZER 200": "SPEC",
    "SPECTROSCOPY": "SPEC",
}


@dataclass
class ConfigurationChange:
    """The filters one configuration gets.

    Attributes
    ----------
    configuration : `ObservatoryConfiguration`
        The stored configuration, as read.
    added : `list` [`Filter`]
        The filters to add to the ones it lists.
    """

    configuration: ObservatoryConfiguration
    added: list[Filter]


@dataclass
class TargetPlan:
    """What the backfill decided for one target.

    Attributes
    ----------
    target_id : `str`
        The target's id.
    stack_filters : `list` [`tuple`]
        One ``(stack, filter name, reason)`` for each entry that gets a filter.
    new_entries : `list` [`tuple`]
        One ``(entry, reason)`` for each spectral stack that gets an entry.
    unresolved : `list` [`str`]
        One sentence for each stack that no rule settled.
    """

    target_id: str
    stack_filters: list[tuple[StackConfigurationResult, str, str]] = field(default_factory=list)
    new_entries: list[tuple[StackConfigurationResult, str]] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        """Say whether the plan changes the target.

        Returns
        -------
        changed : `bool`
            `True` when a stack gets a filter or an entry.
        """
        return bool(self.stack_filters or self.new_entries)


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser, with the ``--dry-run`` option.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="List what would be set and save nothing.")
    return parser


def _file_tag(filter_name: str) -> str:
    """Give the short name a stack's file name uses for a filter.

    Parameters
    ----------
    filter_name : `str`
        The filter's name.

    Returns
    -------
    tag : `str`
        ``L``, ``R``, ``G``, ``B`` or ``SPEC`` for the usual filters, else the
        name in capitals.
    """
    return _FILE_TAGS.get(filter_name.upper(), filter_name.upper())


def _frame_groups(
    target: Target, configurations: Iterable[ObservatoryConfiguration], config: Any
) -> dict[str | None, list[FrameRecord]]:
    """Sort a target's light frames by the configuration they were shot with.

    Parameters
    ----------
    target : `Target`
        The target.
    configurations : `iterable` [`ObservatoryConfiguration`]
        The stored configurations.
    config : `AppConfiguration`
        The settings that hold the camera profiles.

    Returns
    -------
    groups : `dict` [`str` or `None`, `list` [`FrameRecord`]]
        The configuration id (`None` when none fits) mapped to its frames.
    """
    stored = list(configurations)
    by_equipment: dict[tuple[str, int], list[FrameRecord]] = defaultdict(list)
    for frame in target.frames or []:
        if str(frame.role).upper() != "LIGHT":
            continue
        by_equipment[frame.camera or "", round(frame.focal_length_mm or 0)].append(frame)
    groups: dict[str | None, list[FrameRecord]] = defaultdict(list)
    for (camera, focal_length), frames in by_equipment.items():
        configuration_id, _ = find_stack_configuration_id(
            frames, camera, focal_length or None, stored, config
        )
        groups[configuration_id].extend(frames)
    return dict(groups)


def collect_filters(
    targets: Iterable[Target], configurations: Iterable[ObservatoryConfiguration], config: Any = None
) -> dict[str, dict[str, bool]]:
    """Find the filters the frames of every target carry, by configuration.

    Parameters
    ----------
    targets : `iterable` [`Target`]
        The targets.
    configurations : `iterable` [`ObservatoryConfiguration`]
        The stored configurations.
    config : `AppConfiguration`, optional
        The settings that hold the camera profiles.

    Returns
    -------
    filters : `dict` [`str`, `dict` [`str`, `bool`]]
        For each configuration id, each filter name mapped to whether it is a
        grating (its frames are spectral).
    """
    stored = list(configurations)
    found: dict[str, dict[str, bool]] = defaultdict(dict)
    for target in targets:
        for configuration_id, frames in _frame_groups(target, stored, config).items():
            if configuration_id is None:
                continue
            for frame in frames:
                name = frame_filter_name(frame)
                if name:
                    found[configuration_id][name] = found[configuration_id].get(
                        name, False
                    ) or frame_is_spectral(frame)
    return dict(found)


def decide_configurations(
    configurations: Iterable[ObservatoryConfiguration], found: dict[str, dict[str, bool]]
) -> list[ConfigurationChange]:
    """Decide which filters each configuration gets.

    Parameters
    ----------
    configurations : `iterable` [`ObservatoryConfiguration`]
        The stored configurations.
    found : `dict`
        What `collect_filters` returns.

    Returns
    -------
    changes : `list` [`ConfigurationChange`]
        One change for each configuration that lacks a filter its frames carry.
        The new filters are listed images first, gratings last, each by name.
    """
    changes = []
    for configuration in configurations:
        listed = {known.name for known in configuration.filters}
        new = [
            Filter(name=name, grating=grating)
            for name, grating in sorted(
                found.get(configuration.id, {}).items(), key=lambda item: (item[1], item[0])
            )
            if name not in listed
        ]
        if new:
            changes.append(ConfigurationChange(configuration, new))
    return changes


def _stack_frames(
    stack: StackConfigurationResult, groups: dict[str | None, list[FrameRecord]], spectral: bool
) -> list[FrameRecord]:
    """Pick the frames a saved stack was most likely made from.

    Parameters
    ----------
    stack : `StackConfigurationResult`
        The stack entry.
    groups : `dict`
        What `_frame_groups` returns for the target.
    spectral : `bool`
        `True` for a spectral stack.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The light frames of the stack's setup and kind.
    """
    pool = groups.get(stack.configuration_id, []) if stack.configuration_id else []
    if not pool:
        pool = [frame for frames in groups.values() for frame in frames]
    return [
        frame
        for frame in pool
        if frame_is_spectral(frame) == spectral and frame_configuration_key(frame) == stack.configuration_key
    ]


def decide_target(
    target: Target, configurations: Iterable[ObservatoryConfiguration], config: Any = None
) -> TargetPlan:
    """Decide the filters of a target's stacks, and the entries it lacks.

    Parameters
    ----------
    target : `Target`
        The target. It is not changed.
    configurations : `iterable` [`ObservatoryConfiguration`]
        The stored configurations.
    config : `AppConfiguration`, optional
        The settings that hold the camera profiles.

    Returns
    -------
    plan : `TargetPlan`
        The filters to set and the entries to add.
    """
    stored = list(configurations)
    plan = TargetPlan(target.id)
    groups = _frame_groups(target, stored, config)
    spectral_path = target.spectral_stacking.stacked_image
    for stack in target.stacks:
        if stack.filter:
            continue
        spectral = bool(spectral_path) and _same_file(stack.stacked_image, spectral_path)
        spectral = spectral or "_SPEC_" in os.path.basename(stack.stacked_image).upper()
        frames = _stack_frames(stack, groups, spectral)
        names = sorted({frame_filter_name(frame) for frame in frames} - {""})
        tag_matches = [
            name for name in names if f"_{_file_tag(name)}_" in os.path.basename(stack.stacked_image).upper()
        ]
        if len(tag_matches) == 1:
            plan.stack_filters.append((stack, tag_matches[0], "the filter named in its file name"))
        elif len(names) == 1:
            plan.stack_filters.append((stack, names[0], "the one filter its frames have"))
        else:
            plan.unresolved.append(
                f"{stack.configuration_key} {os.path.basename(stack.stacked_image)}: "
                f"its frames have {len(names)} filters ({', '.join(names) or 'none'}) "
                f"and its file name names none"
            )
    if spectral_path and stack_entry_for_path(target, spectral_path) is None:
        _plan_spectral_entry(target, groups, stored, config, plan)
    return plan


def _same_file(first: str, second: str) -> bool:
    """Say whether two paths name the same file.

    Parameters
    ----------
    first, second : `str`
        The paths.

    Returns
    -------
    same : `bool`
        `True` when their real paths are equal and not empty.
    """
    return bool(first) and bool(second) and os.path.realpath(first) == os.path.realpath(second)


def _plan_spectral_entry(
    target: Target,
    groups: dict[str | None, list[FrameRecord]],
    configurations: list[ObservatoryConfiguration],
    config: Any,
    plan: TargetPlan,
) -> None:
    """Plan the entry of a target's spectral stack that has none.

    Parameters
    ----------
    target : `Target`
        The target, whose ``spectral_stacking.stacked_image`` has no entry.
    groups : `dict`
        What `_frame_groups` returns for the target.
    configurations : `list` [`ObservatoryConfiguration`]
        The stored configurations.
    config : `AppConfiguration`
        The settings that hold the camera profiles.
    plan : `TargetPlan`
        The plan to add the entry (or the reason there is none) to.
    """
    path = target.spectral_stacking.stacked_image
    frames = [frame for group in groups.values() for frame in group if frame_is_spectral(frame)]
    keys = sorted({key for key in map(frame_configuration_key, frames) if key})
    stem = os.path.basename(path).removesuffix(".fits")
    tagged = [key for key in keys if "".join(c if c.isalnum() else "_" for c in key).strip("_") in stem]
    if len(keys) == 1:
        key = keys[0]
    elif len(tagged) == 1:
        key = tagged[0]
    else:
        plan.unresolved.append(
            f"spectral stack {os.path.basename(path)}: its spectral frames come from {len(keys)} setups "
            f"({', '.join(keys) or 'none'})"
        )
        return
    chosen = [frame for frame in frames if frame_configuration_key(frame) == key]
    names = sorted({frame_filter_name(frame) for frame in chosen} - {""})
    camera = chosen[0].camera or ""
    focal_length = next((frame.focal_length_mm for frame in chosen if frame.focal_length_mm), None)
    configuration_id, _ = find_stack_configuration_id(chosen, camera, focal_length, configurations, config)
    summary = target.spectral_stacking.quality_summary
    metrics = getattr(summary, "stacking_metrics", None)
    stacked = getattr(metrics, "frames_stacked", None)
    entry = StackConfigurationResult(
        configuration_key=key,
        configuration_id=configuration_id,
        camera=camera,
        focal_length_mm=focal_length,
        frames_stacked=int(stacked) if stacked else len(chosen),
        filter=names[0] if len(names) == 1 else "",
        stacked_image=path,
    )
    entry.quality.stacking = summary
    plan.new_entries.append((entry, f"from its {len(chosen)} spectral frame(s) of {key}"))


def apply_plan(target: Target, plan: TargetPlan) -> int:
    """Set the planned filters and add the planned entries to a target.

    Parameters
    ----------
    target : `Target`
        The target to change.
    plan : `TargetPlan`
        The target's plan.

    Returns
    -------
    changed : `int`
        How many stack entries got a filter or were added.
    """
    for stack, filter_name, _ in plan.stack_filters:
        stack.filter = filter_name
    for entry, _ in plan.new_entries:
        target.stacks.append(entry)
    return len(plan.stack_filters) + len(plan.new_entries)


def main(argv: list[str] | None = None) -> int:
    """Run the backfill.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    exit_code : `int`
        0 when every stack was settled (or would be), 1 when some could not be.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("backfill_stack_filters", level=logging.WARNING, log_dir="")
    astrometrics = Astrometrics()
    config = get_configuration()
    configurations = ObservatoryConfigurationStore(config).all()
    targets = list(astrometrics.targets.query(include_empty=True).items)
    would = "would " if arguments.dry_run else ""
    print(f"{len(configurations)} stored configuration(s), {len(targets)} target(s).")

    changes = decide_configurations(configurations, collect_filters(targets, configurations, config))
    for change in changes:
        listing = ", ".join(f"{new.name}{' (grating)' if new.grating else ''}" for new in change.added)
        print(f"{would}add filters to configuration '{change.configuration.name}': {listing}")
        if not arguments.dry_run:
            kept = tuple(change.configuration.filters)
            astrometrics.observatories.configurations.update(
                change.configuration, filters=(*kept, *change.added)
            )

    stacks_changed = 0
    unresolved = 0
    for target in targets:
        plan = decide_target(target, configurations, config)
        for stack, filter_name, reason in plan.stack_filters:
            print(
                f"{would}set filter '{filter_name}': {target.id} {stack.configuration_key} "
                f"{os.path.basename(stack.stacked_image)} ({reason})"
            )
        for entry, reason in plan.new_entries:
            print(
                f"{would}add spectral stack entry: {target.id} {entry.configuration_key} "
                f"filter '{entry.filter}' {os.path.basename(entry.stacked_image)} ({reason})"
            )
        for sentence in plan.unresolved:
            unresolved += 1
            print(f"cannot settle: {target.id} {sentence}")
        if arguments.dry_run:
            stacks_changed += len(plan.stack_filters) + len(plan.new_entries)
        elif plan.changed:
            stacks_changed += apply_plan(target, plan)
            astrometrics.targets.update(target)
    print(
        f"Summary: {len(changes)} configuration(s) {'would get' if arguments.dry_run else 'got'} filters, "
        f"{stacks_changed} stack(s) {'would change' if arguments.dry_run else 'changed'}, "
        f"{unresolved} could not be settled."
    )
    return 1 if unresolved else 0


if __name__ == "__main__":
    sys.exit(main())
