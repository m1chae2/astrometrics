"""Purpose: Delegation-contract tests for TargetCatalog and TargetFrames.

Description: Each public method of `TargetCatalog` and `TargetFrames` is a
thin wrapper of one owner function in `pipelines.shared` (or
`pipelines.stacking`). The owners have their own tests, so these tests check
the wiring (each method calls its owner with the right arguments and returns
the result unchanged) and the few behaviors of the owners that are simplest
to show through the public objects, such as updating targets.
"""

from unittest.mock import MagicMock

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib.api.targets import TargetCatalog
from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.models.page import Page
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared import target_records
from astrometricslib.pipelines.stacking import frame_queries


def _make_catalog() -> TargetCatalog:
    """Build a catalog over a mock config and an empty mock storage.

    Returns
    -------
    catalog : `TargetCatalog`
        A catalog holding no targets.
    """
    config = MagicMock()
    catalog_access = MagicMock()
    catalog_access.get.return_value = []
    del catalog_access.merge_and_record
    return TargetCatalog(config, catalog_access)


def test_query_returns_every_target_as_a_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """``query`` gives the stored targets, in stored order, as a page."""
    catalog = _make_catalog()
    targets = [Target(id="M1"), Target(id="M2"), Target(id="M3")]
    monkeypatch.setattr(target_records, "list_targets", MagicMock(return_value=targets))

    every = catalog.query()
    page = catalog.query(limit=1, offset=1)

    assert list(every) == targets and every[0] is targets[0]
    assert (every.total, every.next_offset) == (3, None)
    assert list(page) == [targets[1]] and page.next_offset == 2


def test_query_refuses_a_bad_limit_or_choice() -> None:
    """A ``limit`` or ``offset`` out of range, or an unknown order, raises."""
    catalog = _make_catalog()
    for bad in ({"limit": -1}, {"offset": -1}, {"order_by": "size"}):
        with pytest.raises(InvalidArgumentError):
            catalog.query(**bad)


def test_query_does_not_mark_the_targets_as_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Listing is not editing: no target is touched by a query."""
    catalog = _make_catalog()

    def listing(api: TargetCatalog) -> list[Target]:
        """Touch every target, as the real listing does.

        Returns
        -------
        targets : `list` [`Target`]
            One target.
        """
        api._touched_target_ids.add("M1")
        return [Target(id="M1")]

    monkeypatch.setattr(target_records, "list_targets", listing)
    catalog.query()

    assert catalog._touched_target_ids == set()


def test_get_reads_storage_and_forwards_the_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """``get`` refreshes the one target, then finds it."""
    catalog = _make_catalog()
    target = Target(id="M13")
    refresh = MagicMock()
    monkeypatch.setattr(target_records, "refresh_target", refresh)
    monkeypatch.setattr(target_records, "get_target", MagicMock(return_value=target))

    assert catalog.get("M13") is target
    refresh.assert_called_once_with(catalog, "M13")


def test_update_changes_fields_saves_and_returns_the_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """``update`` sets the fields, trusts a typed position and saves."""
    catalog = _make_catalog()
    save = MagicMock()
    monkeypatch.setattr(target_records, "save_targets", save)
    target = Target(id="M13", sky_unverified=True)
    catalog._targets.append(target)

    changed = catalog.update(target, name="Hercules Cluster", sky=SkyCoord(250.42, 36.46, unit="deg"))

    assert changed is target
    assert (target.name, target.sky.ra.deg, target.sky_unverified) == ("Hercules Cluster", 250.42, False)
    save.assert_called_once_with(catalog)


def test_update_refuses_an_unknown_field_or_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name that is not a field, or an unknown target, is refused."""
    catalog = _make_catalog()
    monkeypatch.setattr(target_records, "save_targets", MagicMock())
    target = Target(id="M13")
    catalog._targets.append(target)

    with pytest.raises(InvalidArgumentError, match="no field"):
        catalog.update(target, colour="red")
    with pytest.raises(NotFoundError):
        catalog.update(Target(id="M99"), name="x")


def test_frames_refuse_an_id_in_place_of_a_target() -> None:
    """Frame methods take the `Target`, not its id."""
    with pytest.raises(InvalidArgumentError, match=r"targets\.get"):
        _make_catalog().frames.query("M13")  # type: ignore[arg-type]


def test_frame_query_delegates_to_its_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """``frames.query`` forwards the target, settings and filters."""
    catalog = _make_catalog()
    target = Target(id="M13")
    answer = Page.of([])
    mock = MagicMock(return_value=answer)
    monkeypatch.setattr(frame_queries, "query_frames", mock)

    assert catalog.frames.query(target, night="2026-10-03", filter="L") is answer
    assert mock.call_args.args == (target, catalog._config)
    assert mock.call_args.kwargs["night"] == "2026-10-03" and mock.call_args.kwargs["filter"] == "L"


def test_add_refuses_a_picture_and_a_single_string() -> None:
    """A picture is refused, and so is one string."""
    catalog = _make_catalog()
    with pytest.raises(InvalidArgumentError, match="picture"):
        catalog.frames.add(Target(id="M13"), ["/m13.png"])
    with pytest.raises(InvalidArgumentError, match="list"):
        catalog.frames.add(Target(id="M13"), "/a.fits")
