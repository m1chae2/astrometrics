"""Purpose: Unit tests for the Planetarium's list of stack pictures on the sky.

Description: The library places each target's picture
(`Visualization.get_sky_picture`) and keeps the answer until a file changes.
``planetarium:get_stack_pictures`` lists the targets that have a placed
picture, in the camelCase keys the Planetarium reads, with each target's id.
"""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.services.data.stellar_service import StellarService


def test_only_placed_pictures_are_listed_with_their_target() -> None:
    """A target with no placement is left out; the others carry their id."""
    placed = MagicMock()
    placed.model_dump.return_value = {
        "picturePath": "/pictures/M_31.jpg",
        "width": 4,
        "height": 3,
        "gridSize": 2,
        "grid": [],
    }
    astrometrics = MagicMock()
    astrometrics.targets.query.return_value = SimpleNamespace(
        items=[SimpleNamespace(id="M 31"), SimpleNamespace(id="M 1")]
    )
    astrometrics.visualization.get_sky_picture.side_effect = lambda target: (
        placed if target.id == "M 31" else None
    )

    pictures = StellarService(MagicMock(), astrometrics=astrometrics).get_stack_sky_pictures()

    assert pictures == [
        {
            "picturePath": "/pictures/M_31.jpg",
            "width": 4,
            "height": 3,
            "gridSize": 2,
            "grid": [],
            "pictureVersion": "",
            "targetId": "M 31",
        }
    ]
    placed.model_dump.assert_called_with(by_alias=True)


def test_picture_version_changes_when_the_picture_is_rewritten(tmp_path: Path) -> None:
    """A remade picture keeps its name, so its version must change."""
    picture = tmp_path / "M_31.jpg"
    picture.write_bytes(b"old")
    placed = MagicMock()
    placed.model_dump.return_value = {"picturePath": str(picture)}
    astrometrics = MagicMock()
    astrometrics.targets.query.return_value = SimpleNamespace(items=[SimpleNamespace(id="M 31")])
    astrometrics.visualization.get_sky_picture.return_value = placed
    service = StellarService(MagicMock(), astrometrics=astrometrics)

    first = service.get_stack_sky_pictures()[0]["pictureVersion"]
    assert first == service.get_stack_sky_pictures()[0]["pictureVersion"]
    picture.write_bytes(b"newer picture")
    os.utime(picture, ns=(1, 2_000_000_000))
    assert service.get_stack_sky_pictures()[0]["pictureVersion"] != first
