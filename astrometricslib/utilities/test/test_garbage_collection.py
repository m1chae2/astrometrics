"""Purpose: Test that the garbage collection pause turns itself back on.

Description: `garbage_collection_paused` stops the automatic cleanup of
reference cycles inside a ``with`` block. These tests check that the cleanup
is off inside the block and on again after it, even after an error, and that
a block inside another leaves the outer block's choice alone.
"""

import gc

import pytest

from astrometricslib.utilities.garbage_collection import garbage_collection_paused


def test_collection_is_off_inside_the_block_and_on_after_it() -> None:
    """The collector is paused only for the length of the block."""
    assert gc.isenabled()

    with garbage_collection_paused():
        assert not gc.isenabled()

    assert gc.isenabled()


def test_collection_is_turned_back_on_after_an_error() -> None:
    """An error inside the block does not leave the collector off.

    Raises
    ------
    RuntimeError
        Inside the block, on purpose; the test expects it.
    """
    with pytest.raises(RuntimeError), garbage_collection_paused():
        raise RuntimeError("stop")

    assert gc.isenabled()


def test_a_block_inside_another_leaves_the_outer_choice_alone() -> None:
    """An inner block does not turn the collector on inside an outer one."""
    with garbage_collection_paused():
        with garbage_collection_paused():
            assert not gc.isenabled()
        assert not gc.isenabled()

    assert gc.isenabled()
