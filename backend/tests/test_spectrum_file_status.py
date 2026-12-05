"""Tests for the spectrum file status in the backend's resource report.

A star whose spectrum file is missing still loads with its spectrum results,
but its arrays are empty. The backend reports such stars as a status in the
``system`` section of ``app_status``, never as an error.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.services.infrastructure.system_status_service import SystemStatusService


def _library(stars: list[SimpleNamespace]) -> MagicMock:
    """Build a stand-in library whose star query gives these stars.

    Returns
    -------
    library : `MagicMock`
        Answers ``stars.query(has_spectra=True)``.
    """
    library = MagicMock()
    library.stars.query.return_value = SimpleNamespace(items=stars)
    return library


def test_missing_spectrum_files_are_counted_and_listed() -> None:
    """Stars marked with a spectrum whose arrays read empty are listed."""
    library = _library([
        SimpleNamespace(id="Vega", has_spectra=True),
        SimpleNamespace(id="Alcor", has_spectra=False),
    ])
    service = SystemStatusService(astrometrics_service=MagicMock(), astrometrics=library)

    assert service.get_spectrum_file_status() == {"missing": 1, "stars": ["Alcor"]}
    service.get_spectrum_file_status()
    assert library.stars.query.call_count == 1


def test_a_failed_check_is_left_out_not_raised() -> None:
    """A library that cannot be read leaves the status out."""
    library = MagicMock()
    library.stars.query.side_effect = OSError("gone")
    service = SystemStatusService(astrometrics_service=MagicMock(), astrometrics=library)

    assert service.get_spectrum_file_status() is None
    assert SystemStatusService(astrometrics_service=MagicMock()).get_spectrum_file_status() is None
