"""Purpose: Tests for finding the telescope in use in the settings.

Description: Settings with setups name the telescope through the active
setup. Older settings name it directly. New flats are filed under this name,
so a wrong answer would put them in the wrong folder.
"""

from types import SimpleNamespace

import pytest

from astrometricslib.pipelines.shared.equipment import active_telescope_name


@pytest.mark.parametrize(
    ("setup_optic", "named", "expected"),
    [
        ("Apertura 75Q", None, "Apertura 75Q"),
        ("Apertura 75Q", "Nikkor 300mm", "Apertura 75Q"),
        (None, "Nikkor 300mm", "Nikkor 300mm"),
        (None, None, None),
    ],
)
def test_the_active_setup_names_the_telescope(
    setup_optic: str | None, named: str | None, expected: str | None
) -> None:
    """The setup comes first, then the older setting."""
    setup = SimpleNamespace(optic_name=setup_optic) if setup_optic else None
    config = SimpleNamespace(
        get_observatory_setups=lambda: SimpleNamespace(active_setup=lambda: setup),
        get_value=lambda section, key: named,
    )

    assert active_telescope_name(config) == expected
