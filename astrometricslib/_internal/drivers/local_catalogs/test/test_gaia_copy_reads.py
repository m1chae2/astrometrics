"""Tests of how the Gaia download reads the copy, that need no ``pyarrow``."""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers import outside_services
from astrometricslib._internal.drivers.local_catalogs import gaia_download
from astrometricslib._internal.drivers.outside_services import clients
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.scripts import set_up_gaia_catalog

SETUP_SCRIPT = Path(__file__).resolve().parents[5] / "build" / "linux" / "setup_offline_catalogs.sh"


class _ShortReply:
    """A reply that carries two bytes, whatever was asked for."""

    status_code = 206

    def __enter__(self) -> _ShortReply:
        """Open the reply.

        Returns
        -------
        reply : `_ShortReply`
            This reply.
        """
        return self

    def __exit__(self, *_exception: object) -> None:
        """Close the reply."""

    def raise_for_status(self) -> None:
        """Say that the status is not an error."""

    def iter_content(self, chunk_size: int) -> list[bytes]:
        """Give the reply's bytes.

        Returns
        -------
        pieces : `list` [`bytes`]
            Two bytes.
        """
        return [b"ab"]


class _ShortSession:
    """A connection that always gives a `_ShortReply`."""

    def get(self, _url: str, **_keywords: object) -> _ShortReply:
        """Answer a request.

        Returns
        -------
        reply : `_ShortReply`
            The reply.
        """
        return _ShortReply()


def test_a_reply_of_the_wrong_length_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cut-off byte range never reaches the catalog."""
    monkeypatch.setattr(clients._catalog_copy_connections, "session", _ShortSession(), raising=False)
    url = gaia_download.SOURCE_URL + "Norder=2/Dir=0/Npix=0.parquet"

    assert outside_services.read_gaia_catalog_copy(url, (0, 1)) == b"ab"
    with pytest.raises(ExternalServiceError):
        outside_services.read_gaia_catalog_copy(url, (0, 9))


def test_the_setup_script_downloads_in_an_environment_of_its_own() -> None:
    """It adds the ``pyarrow`` the Python script names, apart from .venv."""
    text = SETUP_SCRIPT.read_text(encoding="utf-8")

    assert f'PYARROW="{set_up_gaia_catalog.PYARROW_REQUIREMENT}"' in text
    assert "run --isolated --frozen" in text
