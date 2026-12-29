"""Purpose: Tests that a missing frame file is not a server error.

Description: A target record can name a stack that is no longer on disk. Asking
for its header must return empty entries instead of raising, so opening such
a target does not log an error or show a failed request each time. A header
that is read comes back as text cards with the display turn. With a
target, the file must be one of its frames or stacks; without one, the file
must be inside the library folders, and there is no turn.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from astropy.io import fits

from astrometricslib import FrameRecord, Target
from astrometricslib.exceptions import InvalidArgumentError
from backend.services.data import target_service
from backend.services.data.target_service import TargetService
from backend.services.subject_resolver import SubjectResolver


def _service(library: Path) -> TargetService:
    """Build a service whose one target holds the files of a folder.

    Parameters
    ----------
    library : `pathlib.Path`
        The library folder the settings name. The target lists three frames
        in it, whether they exist or not.

    Returns
    -------
    service : `TargetService`
        A service with a fake target API.
    """
    service = TargetService.__new__(TargetService)
    frames = [FrameRecord(path=str(library / name)) for name in ("gone.fits", "frame.fits", "bad.fits")]
    targets = SimpleNamespace(get=lambda target_id: Target(id=target_id, frames=frames))
    service.astrometrics = SimpleNamespace(targets=targets)
    service.subjects = SubjectResolver(service.astrometrics)
    service.config = SimpleNamespace(get_library_path=lambda: str(library))
    return service


def test_a_missing_file_gives_an_empty_header(tmp_path: Path) -> None:
    """The header of a file that is gone has no entries and no turn."""
    answer = _service(tmp_path).get_frame_header(str(tmp_path / "gone.fits"), target_id="C 2022 E3 ZTF")
    assert answer == {"entries": [], "display_turn": 0}


def test_a_header_comes_as_cards_with_the_display_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cards come as text, with the turn that matches the stack.

    Without a target, a library file is read with no turn.
    """
    monkeypatch.setattr(target_service, "frame_display_turn", lambda target, path: 180)
    path = str(tmp_path / "frame.fits")
    header = fits.Header()
    header["CROTA2"] = (16.2, "the turn")
    fits.PrimaryHDU(header=header).writeto(path)
    service = _service(tmp_path)

    answer = service.get_frame_header(path, target_id="NGC 7331")

    assert {"key": "CROTA2", "value": "16.2", "comment": "the turn"} in answer["entries"]
    assert answer["display_turn"] == 180
    assert service.get_frame_header(path) == {**answer, "display_turn": 0}


def test_a_file_of_another_target_or_folder_is_refused(tmp_path: Path) -> None:
    """With a target only its own files are read, else only library files."""
    with pytest.raises(InvalidArgumentError, match="does not belong"):
        _service(tmp_path).get_frame_header("/elsewhere.fits", target_id="M 81")
    with pytest.raises(InvalidArgumentError):
        _service(tmp_path).get_frame_header("/etc/hostname")


def test_other_failures_still_raise(tmp_path: Path) -> None:
    """Only a missing file is quiet; a corrupt header is still an error."""
    path = tmp_path / "bad.fits"
    path.write_bytes(b"not a fits file")
    with pytest.raises(OSError):
        _service(tmp_path).get_frame_header(str(path), target_id="M_81")
