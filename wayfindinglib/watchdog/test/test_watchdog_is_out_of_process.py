"""Purpose: Verify the watchdog is out of process from what it watches.

Description: A static source-text scan that the watchdog is out of process
(loss of the
controlling process): the watchdog module tree must
never name the queue step, since a hang in the process being watched
must not also disable the mechanism meant to catch it. The runtime check,
that the watchdog loads no Execution module at all, is
`wayfindinglib/test/test_layer_independence.py`; it runs in a fresh
process because other tests in the pytest session import the queue
step.
"""

import pathlib


def test_watchdog_module_tree_never_imports_the_queue_step() -> None:
    """Verify no file under wayfindinglib/watchdog/ imports queue_step."""
    watchdog_root = pathlib.Path(__file__).resolve().parents[1]
    forbidden_substrings = ("queue_step", "tasks.execution_tasks.queue_step")

    offending_files = []
    for source_file in watchdog_root.glob("*.py"):
        text = source_file.read_text()
        if any(needle in text for needle in forbidden_substrings):
            offending_files.append(source_file.name)

    assert offending_files == []
