"""Tests for the script that moves set-aside frames back into their targets.

The work itself is `TargetFrames.restore`, tested in
`api/test/test_target_frame_changes.py`. These tests check that the script
restores only when it is asked to.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from astrometricslib.models.target import FrameExclusion, FrameRecord
from astrometricslib.scripts import restore_excluded_frames

FRAME = FrameRecord(
    path="/lights/M 1/_excluded/frame_001.fits",
    exclusion=FrameExclusion(kind="clouded", reason="203 stars", original_path="/lights/M 1/frame_001.fits"),
)


@pytest.mark.parametrize(("arguments", "restores"), [([], False), (["--apply"], True)])
def test_the_script_restores_only_with_apply(arguments: list[str], restores: bool) -> None:
    """The default run only lists the frames."""
    astrometrics = MagicMock()
    target = SimpleNamespace(id="M 1")
    astrometrics.targets.query.return_value.items = (target,)
    astrometrics.targets.get.return_value = target
    astrometrics.targets.frames.query.return_value = [FRAME]
    with patch.object(restore_excluded_frames, "Astrometrics", return_value=astrometrics):
        assert restore_excluded_frames.main(arguments) == 0

    astrometrics.targets.frames.query.assert_called_once_with(target, status="excluded")
    assert astrometrics.targets.frames.restore.called is restores
