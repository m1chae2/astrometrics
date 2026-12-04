r"""Move each target's per-stack quality summaries onto its stack entries.

A target used to keep one stacking summary for its main imaging stack
(``target.stacking.quality_summary``), one for its main spectral stack
(``target.spectral_stacking.quality_summary``) and one astrometry and one
spectroscopy summary (``target.quality``). Each stack entry in
``target.stacks`` now holds the summaries that describe it
(``stack.quality``). This script copies the old summaries over:

1. The stacking summary goes to the stack entry whose ``stacked_image`` is the
   main stack's image. The spectral stacking summary does the same for the
   main spectral stack.
2. The astrometry and spectroscopy summaries go to the stack whose
   provenance id (``stacked_image_entity_id``) equals the summary's
   ``upstream_entity_id``. When none does, they go to the main imaging stack
   (astrometry) or the main spectral stack (spectroscopy).
3. Photometry and the spectral variation summary stay on the target. When
   their ``stacks_used`` list is empty, it is filled with the main imaging
   stack (photometry) or the main spectral stack (variation), if that stack
   has an entry.

A stack that already has a summary of that kind is never overwritten, and is
reported when the old one differs. A summary that matches no stack is not
moved; its target-level copy stays where it is. The target-level fields are
removed in a later step. Each changed target is saved through
``targets.update``. A second run changes nothing.

Check first, then apply::

    python -m astrometricslib.scripts.migrate_stack_quality --dry-run

    python -m astrometricslib.scripts.migrate_stack_quality

Back up the database first, and point ``ASTROMETRICS_CONFIG_PATH`` at another
settings file to work on a copy of the library.
"""

import argparse
import logging
import sys
from dataclasses import dataclass

from astrometricslib import Astrometrics, configure_logging
from astrometricslib.models.quality.quality_summary import StackUsed
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.shared.provenance_recording import stacked_image_entity_id

logger = logging.getLogger(__name__)


@dataclass
class QualityDecision:
    """What the migration decided for one summary of one target.

    Attributes
    ----------
    target_id : `str`
        The target's id.
    summary : `str`
        Which summary: ``stacking``, ``spectral_stacking``, ``astrometry``,
        ``spectroscopy``, ``photometry`` or ``spectroscopy_variation``.
    outcome : `str`
        ``move`` (copy to a stack), ``fill`` (fill ``stacks_used``),
        ``already`` (the stack holds this summary), ``kept`` (the stack holds
        a different one, left as it is), ``unmatched`` or ``none`` (nothing
        to migrate).
    stack_index : `int` or `None`
        The index in ``target.stacks`` of the stack concerned, if any.
    reason : `str`
        Why, in plain words.
    """

    target_id: str
    summary: str
    outcome: str
    stack_index: int | None
    reason: str


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser, with the ``--dry-run`` option.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="List what would move and save nothing.")
    return parser


def _stack_index_for_path(target: Target, path: str) -> int | None:
    """Find the stack entry whose stacked image is ``path``.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str`
        The stacked image's path.

    Returns
    -------
    index : `int` or `None`
        The first matching index in ``target.stacks``, or `None`.
    """
    if not path:
        return None
    for index, stack in enumerate(target.stacks):
        if stack.stacked_image == path:
            return index
    return None


def _stack_index_for_entity(target: Target, entity_id: str | None) -> int | None:
    """Find the stack entry whose provenance id is ``entity_id``.

    Parameters
    ----------
    target : `Target`
        The target.
    entity_id : `str` or `None`
        The summary's ``upstream_entity_id``.

    Returns
    -------
    index : `int` or `None`
        The first matching index in ``target.stacks``, or `None`.
    """
    if not entity_id:
        return None
    for index, stack in enumerate(target.stacks):
        if stack.stacked_image and stacked_image_entity_id(target.id, stack.stacked_image) == entity_id:
            return index
    return None


def _decide_move(
    target: Target, name: str, slot: str, summary: object, index: int | None, reason: str
) -> QualityDecision:
    """Decide whether one summary moves onto the stack at ``index``.

    Parameters
    ----------
    target : `Target`
        The target. It is not changed.
    name : `str`
        The summary's name, for the report.
    slot : `str`
        The field of ``stack.quality`` it belongs in.
    summary : `object`
        The target-level summary.
    index : `int` or `None`
        The stack it belongs to, or `None` when no stack matched.
    reason : `str`
        How the stack was found, or why none was.

    Returns
    -------
    decision : `QualityDecision`
        The decision.
    """
    if index is None:
        return QualityDecision(target.id, name, "unmatched", None, reason)
    existing = getattr(target.stacks[index].quality, slot)
    if existing is None:
        return QualityDecision(target.id, name, "move", index, reason)
    if existing == summary:
        return QualityDecision(target.id, name, "already", index, "the stack already holds it")
    return QualityDecision(target.id, name, "kept", index, "the stack has its own summary (kept)")


def decide_target(target: Target) -> list[QualityDecision]:
    """Decide where each of a target's old summaries goes.

    Parameters
    ----------
    target : `Target`
        The target. It is not changed.

    Returns
    -------
    decisions : `list` [`QualityDecision`]
        One decision for each summary the target holds.
    """
    decisions: list[QualityDecision] = []
    main_imaging = target.stacking.stacked_image
    main_spectral = target.spectral_stacking.stacked_image
    imaging_index = _stack_index_for_path(target, main_imaging)
    spectral_index = _stack_index_for_path(target, main_spectral)

    for name, summary, index, path in (
        ("stacking", target.stacking.quality_summary, imaging_index, main_imaging),
        ("spectral_stacking", target.spectral_stacking.quality_summary, spectral_index, main_spectral),
    ):
        if summary is None:
            continue
        reason = "the main stack's entry" if index is not None else f"no stack entry for {path or 'no image'}"
        decisions.append(_decide_move(target, name, "stacking", summary, index, reason))

    for name, summary, fallback_index, fallback_label in (
        ("astrometry", target.quality.astrometry, imaging_index, "the main imaging stack"),
        ("spectroscopy", target.quality.spectroscopy, spectral_index, "the main spectral stack"),
    ):
        if summary is None:
            continue
        index = _stack_index_for_entity(target, summary.upstream_entity_id)
        if index is not None:
            reason = "its provenance id names this stack"
        elif fallback_index is not None:
            index, reason = fallback_index, f"no stack carries its provenance id; used {fallback_label}"
        else:
            reason = f"no stack carries its provenance id and there is no entry for {fallback_label}"
        decisions.append(_decide_move(target, name, name, summary, index, reason))

    for name, summary, index, label in (
        ("photometry", target.quality.photometry, imaging_index, "main imaging stack"),
        (
            "spectroscopy_variation",
            target.quality.spectroscopy_variation,
            spectral_index,
            "main spectral stack",
        ),
    ):
        if summary is None or summary.stacks_used:
            continue
        if index is None:
            decisions.append(
                QualityDecision(target.id, name, "unmatched", None, f"the {label} has no entry; left empty")
            )
        else:
            decisions.append(
                QualityDecision(target.id, name, "fill", index, f"stacks_used set to the {label}")
            )
    return decisions


def apply_decisions(target: Target, decisions: list[QualityDecision]) -> int:
    """Carry out the ``move`` and ``fill`` decisions on a target.

    Parameters
    ----------
    target : `Target`
        The target to change.
    decisions : `list` [`QualityDecision`]
        The decisions for this target.

    Returns
    -------
    changed : `int`
        How many summaries were moved or filled.
    """
    sources = {
        "stacking": (target.stacking.quality_summary, "stacking"),
        "spectral_stacking": (target.spectral_stacking.quality_summary, "stacking"),
        "astrometry": (target.quality.astrometry, "astrometry"),
        "spectroscopy": (target.quality.spectroscopy, "spectroscopy"),
    }
    changed = 0
    for decision in decisions:
        if decision.stack_index is None:
            continue
        stack: StackConfigurationResult = target.stacks[decision.stack_index]
        if decision.outcome == "move":
            summary, slot = sources[decision.summary]
            setattr(stack.quality, slot, summary.model_copy(deep=True))
            changed += 1
        elif decision.outcome == "fill":
            summary = (
                target.quality.photometry
                if decision.summary == "photometry"
                else target.quality.spectroscopy_variation
            )
            summary.stacks_used = [
                StackUsed(configuration_id=stack.configuration_id, path=stack.stacked_image)
            ]
            changed += 1
    return changed


def main(argv: list[str] | None = None) -> int:
    """Run the migration.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    exit_code : `int`
        Always 0; unmatched summaries are reported, not failures.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("migrate_stack_quality", level=logging.WARNING, log_dir="")
    astrometrics = Astrometrics()
    counts: dict[str, int] = {}
    verb = "would move" if arguments.dry_run else "moved"
    for target in astrometrics.targets.query(include_empty=True).items:
        decisions = decide_target(target)
        for decision in decisions:
            counts[decision.outcome] = counts.get(decision.outcome, 0) + 1
            where = "" if decision.stack_index is None else f" -> stack {decision.stack_index}"
            print(f"{decision.outcome}: {decision.target_id} {decision.summary}{where} ({decision.reason})")
        if not arguments.dry_run and apply_decisions(target, decisions):
            astrometrics.targets.update(target)
    print(
        f"Summary: {verb} {counts.get('move', 0)} summary(ies), filled {counts.get('fill', 0)} "
        f"stacks_used, {counts.get('already', 0)} already on their stack, "
        f"{counts.get('kept', 0)} kept (stack has its own), {counts.get('unmatched', 0)} unmatched."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
