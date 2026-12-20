"""Tests the switch that keeps automatic SIMBAD lookups off the network.

With ``[Catalogs] ask_simbad_online`` off and the offline catalogs on the
disk, an automatic lookup reads stored SIMBAD answers (of any age) and never
asks live. A lookup the user asked for, and any lookup when the offline
catalogs are missing, still asks live. Every test points the cache folder at
its own temporary folder.
"""

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from astropy.coordinates import SkyCoord
from astropy.table import Table

from astrometricslib._internal.drivers import live_simbad
from astrometricslib._internal.drivers.cached_simbad_driver import CachedSimbadDriver
from astrometricslib._internal.drivers.catalog_answer_store import write_stored_answer
from astrometricslib._internal.drivers.catalog_cache import LiveLookupOffError, catalog_use_scope
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad

OBJECT_KEY = "object|m 31|"


def _inner() -> FakeSimbad:
    """Build a SIMBAD stand-in that answers every name.

    Returns
    -------
    simbad : `FakeSimbad`
        The stand-in.
    """
    return FakeSimbad(objects=lambda name: Table({"main_id": [name], "ra": [10.0], "dec": [20.0]}))


@pytest.fixture
def live_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch live SIMBAD off, as the default setting does."""
    monkeypatch.setattr(live_simbad, "live_simbad_is_off", lambda: True)


def test_live_off_uses_an_old_stored_answer_with_no_network_call_and_no_warning(
    live_off: None, caplog: pytest.LogCaptureFixture
) -> None:
    """An old stored answer is used; nothing is asked or warned."""
    old = datetime.now(UTC) - timedelta(days=400)
    write_stored_answer("SIMBAD", OBJECT_KEY, Table({"main_id": ["M 31"]}), "SIMBAD", fetched_at=old)
    inner = _inner()

    with caplog.at_level(logging.INFO), catalog_use_scope() as log:
        table = CachedSimbadDriver(inner).query_object("M 31")

    assert table["main_id"][0] == "M 31"
    assert inner.call_count == 0
    assert log.count("stored") == 1
    assert log.warnings() == []
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_live_off_with_nothing_stored_is_skipped_at_once(live_off: None) -> None:
    """With nothing stored, the question is refused at once."""
    inner = _inner()

    with catalog_use_scope() as log, pytest.raises(LiveLookupOffError):
        CachedSimbadDriver(inner).query_object("M 31")

    assert inner.call_count == 0
    assert log.count("skipped") == 1
    assert log.warnings() == []


def test_live_off_says_so_once_per_run(live_off: None, caplog: pytest.LogCaptureFixture) -> None:
    """Two questions in one scope log one info line."""
    driver = CachedSimbadDriver(_inner())

    with caplog.at_level(logging.INFO), catalog_use_scope():
        for name in ("M 31", "M 33"):
            with pytest.raises(LiveLookupOffError):
                driver.query_object(name)

    lines = [record for record in caplog.records if "Live SIMBAD is off" in record.getMessage()]
    assert len(lines) == 1
    assert lines[0].levelno == logging.INFO


def test_live_off_reads_stored_sky_tiles_and_skips_the_rest(live_off: None) -> None:
    """A region question with no stored tile is refused."""
    inner = _inner()
    center = SkyCoord(51.08, 49.86, unit="deg")
    with pytest.raises(LiveLookupOffError):
        CachedSimbadDriver(inner).query_region(center, "0.05d")

    assert inner.call_count == 0


def test_live_on_asks_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """With live SIMBAD on, a missing answer is asked live."""
    monkeypatch.setattr(live_simbad, "live_simbad_is_off", lambda: False)
    inner = _inner()

    with catalog_use_scope() as log:
        table = CachedSimbadDriver(inner).query_object("M 31")

    assert table["main_id"][0] == "M 31"
    assert inner.call_count == 1
    assert log.live_calls == 1


def test_a_users_own_lookup_asks_live_even_when_live_is_off(live_off: None) -> None:
    """A user-requested lookup is asked live."""
    inner = _inner()

    table = CachedSimbadDriver(inner, user_request=True).query_object("M 31")

    assert table["main_id"][0] == "M 31"
    assert inner.call_count == 1


def _configuration(asks_online: bool) -> SimpleNamespace:
    """Build a stand-in configuration.

    Parameters
    ----------
    asks_online : `bool`
        The value of ``[Catalogs] ask_simbad_online``.

    Returns
    -------
    configuration : `types.SimpleNamespace`
        An object with ``get_ask_simbad_online``.
    """
    return SimpleNamespace(get_ask_simbad_online=lambda: asks_online)


@pytest.mark.parametrize(
    ("asks_online", "star_names", "object_catalog", "expected_off"),
    [
        (False, True, True, True),
        (True, True, True, False),
        (False, False, True, False),
        (False, True, False, False),
        (False, False, False, False),
    ],
)
def test_live_is_off_only_when_the_setting_is_off_and_both_offline_catalogs_are_present(
    monkeypatch: pytest.MonkeyPatch,
    asks_online: bool,
    star_names: bool,
    object_catalog: bool,
    expected_off: bool,
) -> None:
    """Missing offline catalogs keep live lookups on."""
    monkeypatch.setattr(live_simbad, "get_configuration", lambda: _configuration(asks_online))
    present = {
        "get_skiff_catalog": star_names,
        "get_iau_star_names": False,
        "get_hipparcos_catalog": False,
        "get_bright_star_catalog": False,
        "get_openngc_catalog": object_catalog,
    }
    for name, is_present in present.items():
        monkeypatch.setattr(live_simbad, name, lambda _folder, found=is_present: object() if found else None)

    assert live_simbad.live_simbad_is_off() is expected_off
