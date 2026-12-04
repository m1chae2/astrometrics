r"""Fill in the configuration of stacks saved before they recorded one.

Every saved stack entry (``target.stacks``) names the observatory
configuration it was made with (``configuration_id``). Stacks saved before
frames carried a configuration id have none. This script fills it in, for
each stack entry that has none, in this order:

1. When the stack's frames all point at one configuration, that one is used.
   The stack's frames are the target's frames with the same camera and focal
   length key, imaging frames for ``stacking`` and spectral frames for
   ``spectral_stacking``.
2. Otherwise the stored configuration with the stack's camera (any spelling
   the camera profiles know) and focal length, to the millimeter, is used,
   when exactly one has them.

A stack that no rule settles is listed and left as it is. A stack that
already has an id is never changed. Each changed target is saved through
``targets.update``. The script reads the stored configurations but creates
none, so run the app (or ``observatories.configurations.scan``) first if a
setup has no configuration yet. A second run changes nothing.

Check first, then apply::

    python -m astrometricslib.scripts.backfill_stack_configuration_ids \
        --dry-run

    python -m astrometricslib.scripts.backfill_stack_configuration_ids

Point ``ASTROMETRICS_CONFIG_PATH`` at another settings file to work on a copy
of the library.
"""

import argparse
import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass

from astrometricslib import Astrometrics, configure_logging
from astrometricslib._internal.drivers.observatory_configuration_store import ObservatoryConfigurationStore
from astrometricslib.foundation.config import get_configuration
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.shared.equipment import find_stack_configuration_id
from astrometricslib.pipelines.shared.frame_grouping import frame_configuration_key
from astrometricslib.pipelines.shared.stack_entries import stack_is_spectrum
from astrometricslib.utilities.frame_identity import frame_is_spectral

logger = logging.getLogger(__name__)


@dataclass
class StackDecision:
    """What the backfill decided for one stack entry.

    Attributes
    ----------
    target_id : `str`
        The target's id.
    kind : `str`
        ``stacking`` or ``spectral_stacking``.
    configuration_key : `str`
        The stack's camera-and-focal-length key.
    configuration_id : `str` or `None`
        The id to set, or `None` when none was found.
    reason : `str`
        How the id was found, or why there is none.
    """

    target_id: str
    kind: str
    configuration_key: str
    configuration_id: str | None
    reason: str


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


def decide_target(
    target: Target, configurations: Iterable[ObservatoryConfiguration], config: object = None
) -> list[StackDecision]:
    """Decide the configuration id of each stack entry that has none.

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
    decisions : `list` [`StackDecision`]
        One decision for each stack entry without an id.
    """
    stored = list(configurations)
    decisions: list[StackDecision] = []
    for stack in target.stacks:
        if stack.configuration_id:
            continue
        spectral = stack_is_spectrum(stack)
        kind = "spectral_stacking" if spectral else "stacking"
        frames = [
            frame
            for frame in target.frames or []
            if frame_is_spectral(frame) == spectral
            and frame_configuration_key(frame) == stack.configuration_key
        ]
        configuration_id, reason = find_stack_configuration_id(
            frames, stack.camera, stack.focal_length_mm, stored, config
        )
        decisions.append(StackDecision(target.id, kind, stack.configuration_key, configuration_id, reason))
    return decisions


def apply_decisions(target: Target, decisions: Iterable[StackDecision]) -> int:
    """Set the decided ids on the matching stack entries of a target.

    Parameters
    ----------
    target : `Target`
        The target to change.
    decisions : `iterable` [`StackDecision`]
        The decisions for this target.

    Returns
    -------
    changed : `int`
        How many stack entries got an id.
    """
    changed = 0
    for decision in decisions:
        if decision.configuration_id is None:
            continue
        stacks: list[StackConfigurationResult] = target.stacks
        for stack in stacks:
            if (
                stack.configuration_key == decision.configuration_key
                and not stack.configuration_id
                and (decision.kind == "spectral_stacking") == stack_is_spectrum(stack)
            ):
                stack.configuration_id = decision.configuration_id
                changed += 1
    return changed


def main(argv: list[str] | None = None) -> int:
    """Run the backfill.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    exit_code : `int`
        0 when every stack entry without an id got one (or would), 1 when
        some could not be matched.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("backfill_stack_configuration_ids", level=logging.WARNING, log_dir="")
    astrometrics = Astrometrics()
    config = get_configuration()
    configurations = ObservatoryConfigurationStore(config).all()
    print(f"{len(configurations)} stored configuration(s).")
    verb = "would set" if arguments.dry_run else "set"
    unmatched = 0
    changed = 0
    for target in astrometrics.targets.query(include_empty=True).items:
        decisions = decide_target(target, configurations, config)
        for decision in decisions:
            if decision.configuration_id is None:
                unmatched += 1
                print(
                    f"cannot match: {decision.target_id} {decision.kind} "
                    f"{decision.configuration_key}: {decision.reason}"
                )
            else:
                print(
                    f"{verb} {decision.configuration_id}: {decision.target_id} {decision.kind} "
                    f"{decision.configuration_key} ({decision.reason})"
                )
        if arguments.dry_run:
            changed += sum(1 for decision in decisions if decision.configuration_id)
            continue
        count = apply_decisions(target, decisions)
        if count:
            astrometrics.targets.update(target)
            changed += count
    print(f"Summary: {changed} stack(s) {verb} an id, {unmatched} could not be matched.")
    return 1 if unmatched else 0


if __name__ == "__main__":
    sys.exit(main())
