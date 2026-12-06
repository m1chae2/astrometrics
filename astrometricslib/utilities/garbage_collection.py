"""Purpose: Pause Python's automatic garbage collection while a big step runs.

Description: A photometry run builds millions of small objects (one light
curve per star, each a set of lists) and keeps them all until the run ends.
Python's cyclic garbage collector looks through every one of them again and
again while they pile up, and none of them is garbage. On M 27 (57,776 stars,
54 frames) these collections took 15 s of a 115 s run.
`garbage_collection_paused` stops the automatic collections for the length of
one step and turns them back on afterwards, so the work is the same and only
the repeated scans are skipped. Objects that are no longer used are still
freed at once by reference counting; only reference cycles wait for the
collection that follows the step.
"""

import gc
from collections.abc import Generator
from contextlib import contextmanager

__all__ = ["garbage_collection_paused"]


@contextmanager
def garbage_collection_paused() -> Generator[None]:
    """Stop the automatic garbage collections inside a ``with`` block.

    The collector is turned back on at the end of the block, even when it
    ends with an error, but only if it was on at the start (a block nested
    inside another one leaves the outer block's choice alone).

    Yields
    ------
    None
        Nothing; the block runs with the collector off.
    """
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()
