"""Purpose: Tests that the variability fill reads the VSX file first.

Description: `fill_known_variability` asks the local VSX file (no request) for
a star's type, brightness range and period. VizieR is asked only when the file
is not on the disk. The fixture file is a few rows written into a temporary
folder; no test touches the network or the real catalogs folder.
"""

from pathlib import Path
from typing import Any

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.local_catalogs import vsx_variables
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    VSX_ROWS,
    write_vsx,
)
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared import stored_variability
from astrometricslib.pipelines.shared.stored_variability import fill_known_variability

# The position of gam Cas in the fixture rows.
GAMMA_CAS_RA, GAMMA_CAS_DEC = 14.17721, 60.71675


@pytest.fixture(autouse=True)
def fresh_vsx_reader() -> None:
    """Forget the loaded VSX file so a test starts from its own folder."""
    vsx_variables._loaded.clear()


def _star(ra_deg: float, dec_deg: float) -> StellarObject:
    """Build a named star at a position.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The position, in degrees.

    Returns
    -------
    star : `StellarObject`
        A star with catalog values and no variability answer.
    """
    sky = SkyCoord(ra_deg * u.deg, dec_deg * u.deg)
    return StellarObject(
        id="Star", name="Star", sky=sky, catalog=CatalogValues(source="SIMBAD", job_id="job", sky=sky)
    )


def _use_folder(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """Point the VSX reader used by the fill at a test folder.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the reader.
    folder : `pathlib.Path`
        The catalogs folder.
    """
    monkeypatch.setattr(stored_variability, "get_vsx_catalog", lambda: vsx_variables.get_vsx_catalog(folder))


def test_the_local_vsx_file_gives_the_type_range_and_period(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listed variable gets its type, range and period; no VizieR call."""
    write_vsx(tmp_path, VSX_ROWS)
    _use_folder(monkeypatch, tmp_path)
    monkeypatch.setattr(stored_variability, "look_up_vsx", pytest.fail)
    star = _star(GAMMA_CAS_RA, GAMMA_CAS_DEC)

    report = fill_known_variability([star])

    assert report.filled["VSX"] == 1
    variability = star.catalog.variability
    assert variability.verdict is KnownVariability.KNOWN_VARIABLE
    entry = variability.vsx
    assert entry.type == "GCAS+X+LERI:"
    assert (entry.bright_mag, entry.faint_mag, entry.band) == (1.6, 3.0, "V")
    assert entry.amplitude_mag == pytest.approx(1.4)
    assert entry.period_days == pytest.approx(1.21598)
    assert entry.range_checked is True


def test_a_star_the_local_vsx_file_does_not_list_is_marked_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No entry in the file means "not listed", not "unknown"."""
    write_vsx(tmp_path, VSX_ROWS)
    _use_folder(monkeypatch, tmp_path)
    monkeypatch.setattr(stored_variability, "look_up_vsx", pytest.fail)
    star = _star(100.0, 10.0)

    fill_known_variability([star])

    assert star.catalog.variability.verdict is KnownVariability.NOT_LISTED
    assert star.catalog.variability.catalogs == ["VSX"]
    assert star.catalog.variability.vsx is None


def test_vizier_is_asked_only_when_the_vsx_file_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no file on the disk, the fill asks VizieR as before."""
    _use_folder(monkeypatch, tmp_path)
    asked: list[Any] = []

    def ask_vizier(positions: Any) -> None:
        """Record the question and find nothing.

        Parameters
        ----------
        positions : `Any`
            The stars asked about.
        """
        asked.append(positions)

    monkeypatch.setattr(stored_variability, "look_up_vsx", ask_vizier)
    star = _star(GAMMA_CAS_RA, GAMMA_CAS_DEC)

    fill_known_variability([star])

    assert len(asked) == 1
