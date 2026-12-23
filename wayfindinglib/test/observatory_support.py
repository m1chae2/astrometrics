"""Purpose: Give a stand-in science library its observatory configurations.

Description: A frame names its telescope only through its observatory
configuration. In the tests that build frames by hand, a configuration's id is
the name of its telescope, so ``configuration_id="Test Scope"`` is a frame
taken through "Test Scope".
"""

from types import SimpleNamespace

__all__ = ["equipment_of"]


def equipment_of(*telescope_names: str) -> SimpleNamespace:
    """Build the ``equipment`` part of a stand-in library.

    Parameters
    ----------
    *telescope_names : `str`
        The telescopes. Each has one configuration, whose id is its name.

    Returns
    -------
    equipment : `types.SimpleNamespace`
        Answers ``query()``; no configuration is the default.
    """
    configurations = [
        SimpleNamespace(
            id=name,
            telescope=SimpleNamespace(name=name, focal_length_mm=400.0),
            camera=SimpleNamespace(id="Test Camera", name="Test Camera"),
        )
        for name in telescope_names
    ]
    return SimpleNamespace(query=lambda **_filters: configurations, get_default=lambda: None)
