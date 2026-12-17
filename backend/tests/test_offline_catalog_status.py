"""Tests for the offline catalog report that Settings and app_status show."""

from types import SimpleNamespace

from backend.services.data.offline_catalog_status import (
    OFFLINE_CATALOG_SETUP_HINT,
    build_offline_catalog_report,
)


def _status(key: str, present: bool) -> SimpleNamespace:
    """Build a library status record.

    Returns
    -------
    status : `SimpleNamespace`
        A record with the fields the library's status has.
    """
    return SimpleNamespace(
        key=key,
        label=key.upper(),
        present=present,
        path=f"/catalogs/{key}",
        file_date="2026-12-17" if present else None,
        row_count=10 if present else None,
    )


def test_a_missing_catalog_adds_the_setup_hint() -> None:
    """One missing catalog gives the hint, and every catalog is listed."""
    report = build_offline_catalog_report([_status("skiff", True), _status("vsx", False)])
    assert [entry.present for entry in report.catalogs] == [True, False]
    assert report.catalogs[0].row_count == 10
    assert report.hint == OFFLINE_CATALOG_SETUP_HINT
    assert "setup_offline_catalogs.sh" in report.hint


def test_all_catalogs_present_gives_no_hint() -> None:
    """When nothing is missing there is no hint."""
    report = build_offline_catalog_report([_status("skiff", True), _status("iau", True)])
    assert report.hint is None
