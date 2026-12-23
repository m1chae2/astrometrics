"""Purpose: The telescope-control calls of the Wayfinder, split by topic.

Description: `Observatory` (in `observatory.py`) is the root. Its six groups
each live in their own module: `mount.py`, `imaging.py`, `guiding.py`,
`safety.py`, `equipment.py` and `remote.py`. `context.py` holds the
configuration, storage and drivers they share. `internal_calls.py` holds the
calls that only the simulator uses.
"""

from wayfindinglib.api.observatory.observatory import Observatory

__all__ = ["Observatory"]
