"""Tests for refreshing the target catalog only when storage changed.

`TargetCatalog.list` and `TargetCatalog.get` read what other
programs saved. They skip the read when the library's write counter shows
nothing was written, and read only one row when the caller wants one target.
After a write, `list` reads only the target documents whose stored sign
changed. These tests check that the answers are the same as a full read would
give, in the same order, that unsaved edits in memory are kept, that the reads
are really skipped, and that several threads can refresh together.
"""

import threading
from pathlib import Path
from typing import Any

import pytest

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib.api.targets import TargetCatalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.shared import target_frames, target_records


@pytest.fixture
def config(tmp_path: Path) -> AppConfiguration:
    """Give a configuration whose library is a temporary folder.

    Returns
    -------
    config : `AppConfiguration`
        The configuration.
    """
    library = tmp_path / "library"
    library.mkdir()
    (tmp_path / "frames").mkdir()
    configuration = AppConfiguration()
    configuration.update_config({
        "Image Library": {"path": str(library), "frames_path": str(tmp_path / "frames")}
    })
    return configuration


class _CountingAccess(CatalogAccess):
    """A catalog access that counts whole-catalog reads and row reads."""

    def __init__(self, config: AppConfiguration) -> None:
        """Start with no reads counted."""
        super().__init__(config=config)
        self.full_reads = 0
        self.row_reads = 0
        self.read_ids: list[str] = []

    def get(self, dataset_type: str, selector: dict) -> Any:
        """Count a read of the whole catalog, then read it.

        Returns
        -------
        dataset : `Any`
            What `CatalogAccess.get` gives.
        """
        if dataset_type == "target_catalog":
            self.full_reads += 1
        return super().get(dataset_type, selector)

    def get_by_ids(self, dataset_type: str, ids: list[str]) -> list:
        """Count a read of some rows, then read them.

        Returns
        -------
        rows : `list`
            What `CatalogAccess.get_by_ids` gives.
        """
        self.row_reads += 1
        self.read_ids.extend(ids)
        return super().get_by_ids(dataset_type, ids)


def _library(config: AppConfiguration) -> tuple[TargetCatalog, _CountingAccess, CatalogAccess]:
    """Build a library of two stored targets and a catalog over it.

    Returns
    -------
    catalog, access, other_program : `tuple`
        The catalog under test, its counting storage, and a second storage on
        the same library that stands for another program.
    """
    other_program = CatalogAccess(config=config)
    other_program.put(
        [
            Target(id="M 1", frames=[FrameRecord(path="/a/1.fits")]),
            Target(id="M 2", frames=[FrameRecord(path="/a/2.fits")]),
        ],
        "target_catalog",
        {},
    )
    access = _CountingAccess(config)
    return TargetCatalog(config, access), access, other_program


def test_a_second_list_with_nothing_written_does_not_read(config: AppConfiguration) -> None:
    """The first list after start-up and every later one skip the read."""
    catalog, access, _other = _library(config)
    reads_at_start = access.full_reads

    first = catalog.query().items
    second = catalog.query().items

    assert access.full_reads == reads_at_start
    assert [target.id for target in first] == ["M 1", "M 2"]
    assert first[0] is second[0]


def test_a_write_by_another_program_is_seen_by_list(config: AppConfiguration) -> None:
    """A changed and a new target appear after another program saves."""
    catalog, access, other = _library(config)
    held = catalog.get("M 1")
    other.merge_and_record(
        "target_catalog",
        [Target(id="M 1", name="Changed"), Target(id="M 3")],
        lambda _old, new: new,
    )
    reads_before = access.full_reads

    listed = catalog.query().items

    assert access.full_reads == reads_before + 1
    assert sorted(target.id for target in listed) == ["M 1", "M 2", "M 3"]
    assert next(target for target in listed if target.id == "M 1") is held
    assert held.name == "Changed"
    # The next call has nothing new to read.
    catalog.query()
    assert access.full_reads == reads_before + 1


def test_unsaved_edits_survive_a_refresh(config: AppConfiguration) -> None:
    """An edited target keeps its edit; an untouched one is refreshed."""
    catalog, _access, other = _library(config)
    edited = catalog.get("M 1")
    edited.name = "My edit"
    untouched = catalog.get("M 2")
    other.merge_and_record(
        "target_catalog",
        [Target(id="M 1", name="Elsewhere"), Target(id="M 2", name="Elsewhere")],
        lambda _old, new: new,
    )

    catalog.query()
    assert edited.name == "My edit"
    assert untouched.name == "Elsewhere"

    # The same holds when one target is refreshed on its own.
    other.merge_and_record("target_catalog", [Target(id="M 1", name="Again")], lambda _o, new: new)
    assert catalog.get("M 1").name == "My edit"


def test_refreshing_one_target_reads_one_row(config: AppConfiguration) -> None:
    """`get` reads one row after a write, else none."""
    catalog, access, other = _library(config)
    held = catalog.get("M 2")
    reads_at_start = access.full_reads

    assert catalog.get("M 2") is held
    assert (access.full_reads, access.row_reads) == (reads_at_start, 0)

    other.merge_and_record(
        "target_catalog", [Target(id="M 2", name="New name", frames=[])], lambda _old, new: new
    )
    refreshed = catalog.get("m2")

    assert refreshed is held
    assert held.name == "New name"
    assert held.frames == []
    assert access.full_reads == reads_at_start
    assert access.row_reads == 1
    catalog.get("M 2")
    assert access.row_reads == 1


def test_refreshing_a_target_the_catalog_does_not_hold_reads_all(config: AppConfiguration) -> None:
    """A target another program added is found by a full read."""
    catalog, access, other = _library(config)
    other.merge_and_record("target_catalog", [Target(id="M 9")], lambda _old, new: new)
    reads_before = access.full_reads

    found = catalog.get("M 9")

    assert found is not None
    assert found.id == "M 9"
    assert access.full_reads == reads_before + 1


def test_a_target_deleted_elsewhere_is_dropped_by_refresh(config: AppConfiguration) -> None:
    """A held target whose row is gone is dropped by a full read."""
    catalog, _access, other = _library(config)
    catalog.get("M 2")
    other.delete_by_ids("target_catalog", ["M 2"])

    assert catalog.get("M 2") is None
    assert [target.id for target in catalog.query().items] == ["M 1"]


def test_refreshed_targets_equal_a_full_read(config: AppConfiguration) -> None:
    """After a mix of writes, the targets equal what storage holds."""
    catalog, _access, other = _library(config)
    other.merge_and_record(
        "target_catalog",
        [
            Target(
                id="M 1",
                name="One",
                frames=[FrameRecord(path="/a/1.fits"), FrameRecord(path="/a/x.fits")],
            ),
            Target(id="M 4"),
        ],
        lambda _old, new: new,
    )
    catalog.get("M 1")
    listed = catalog.query().items

    stored = {target.id: target for target in other.get("target_catalog", {})}
    assert {target.id for target in listed} == set(stored)
    for target in listed:
        assert target.model_dump_json() == stored[target.id].model_dump_json()


def test_a_save_by_this_catalog_is_seen_by_the_next_list(config: AppConfiguration) -> None:
    """The catalog's own save is a write; the next list reads again."""
    catalog, access, _other = _library(config)
    target = catalog.get("M 1")
    catalog.update(target, name="Saved")
    reads_before = access.full_reads

    listed = catalog.query().items

    assert access.full_reads == reads_before + 1
    assert next(item for item in listed if item.id == "M 1").name == "Saved"


def test_several_threads_can_refresh_together(config: AppConfiguration) -> None:
    """Threads that refresh together raise nothing and keep one object each."""
    catalog, _access, other = _library(config)
    failures: list[BaseException] = []

    def reader() -> None:
        """Refresh the catalog many times, recording any error."""
        try:
            for _ in range(20):
                catalog.query()
                catalog.get("M 1")
                catalog.get("M 2")
        except BaseException as error:  # ruff: ignore[catch-exception-or-base-exception]
            failures.append(error)

    def writer() -> None:
        """Change a target in storage many times, recording any error."""
        try:
            for index in range(10):
                other.merge_and_record(
                    "target_catalog", [Target(id="M 2", name=f"v{index}")], lambda _old, new: new
                )
        except BaseException as error:  # ruff: ignore[catch-exception-or-base-exception]
            failures.append(error)

    threads = [threading.Thread(target=reader) for _ in range(6)] + [threading.Thread(target=writer)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert failures == []
    ids = [target.id for target in catalog.query().items]
    assert sorted(ids) == ["M 1", "M 2"]
    assert catalog.get("M 2").name == "v9"


def _many_targets(count: int) -> list[Target]:
    """Make targets that each hold a few frames.

    Parameters
    ----------
    count : `int`
        How many targets to make.

    Returns
    -------
    targets : `list` [`Target`]
        Targets named ``"T 0"``, ``"T 1"`` and so on.
    """
    return [
        Target(id=f"T {index}", frames=[FrameRecord(path=f"/t/{index}/{frame}.fits") for frame in range(3)])
        for index in range(count)
    ]


def _seeded_library(config: AppConfiguration) -> tuple[TargetCatalog, _CountingAccess, CatalogAccess]:
    """Build a library of ten targets whose signs the catalog has recorded.

    The catalog reads every target once at start-up, without signs. One
    write and one list make it record the sign of every document, so the
    next list after a write takes the path that reads only changed
    documents.

    Returns
    -------
    catalog, access, other_program : `tuple`
        The catalog under test, its counting storage, and a second storage on
        the same library that stands for another program.
    """
    other_program = CatalogAccess(config=config)
    other_program.put(_many_targets(10), "target_catalog", {})
    access = _CountingAccess(config)
    catalog = TargetCatalog(config, access)
    seed = [Target(id="T 0", name="Seed")]
    other_program.merge_and_record("target_catalog", seed, lambda _old, new: new)
    catalog.query()
    access.full_reads = 0
    access.row_reads = 0
    access.read_ids = []
    return catalog, access, other_program


def _full_listing(config: AppConfiguration) -> list[str]:
    """List the stored targets the way a newly started catalog reads them.

    Returns
    -------
    documents : `list` [`str`]
        Each target's contents as JSON text, in the listed order.
    """
    fresh = TargetCatalog(config, CatalogAccess(config=config))
    return [target.model_dump_json() for target in fresh.query().items]


def test_one_write_reads_only_that_document(config: AppConfiguration) -> None:
    """After one target is saved, only its document is read again."""
    catalog, access, other = _seeded_library(config)
    before = {target.id: target for target in catalog.query().items}
    other.merge_and_record(
        "target_catalog",
        [Target(id="T 4", name="Written", frames=[FrameRecord(path="/t/4/new.fits")])],
        lambda _old, new: new,
    )

    listed = catalog.query().items

    assert access.full_reads == 0
    assert access.read_ids == ["T 4"]
    assert [target.model_dump_json() for target in listed] == _full_listing(config)
    # The written target keeps its place in the list.
    assert [target.id for target in listed] == list(before)
    for target in listed:
        assert target is before[target.id]


def test_added_and_deleted_targets_are_handled(config: AppConfiguration) -> None:
    """A target added elsewhere is read alone; a deleted one is dropped."""
    catalog, access, other = _seeded_library(config)
    other.merge_and_record("target_catalog", [Target(id="T 99")], lambda _old, new: new)
    other.delete_by_ids("target_catalog", ["T 2"])

    listed = catalog.query().items

    assert access.full_reads == 0
    assert access.read_ids == ["T 99"]
    assert "T 2" not in [target.id for target in listed]
    assert [target.model_dump_json() for target in listed] == _full_listing(config)


def test_unsaved_edits_are_kept_by_the_changed_documents_path(config: AppConfiguration) -> None:
    """An edit is kept while held; once undone, the stored change arrives.

    The held target is edited, and another program saves a change to it.
    The list keeps the edit. When the edit is undone, the held target no
    longer has unsaved edits, so the next list takes on the stored change,
    as a full read would.
    """
    catalog, _access, other = _seeded_library(config)
    held = catalog.get("T 3")
    original_name = held.name
    held.name = "My edit"
    other.merge_and_record("target_catalog", [Target(id="T 3", name="Elsewhere")], lambda _old, new: new)

    catalog.query()
    assert held.name == "My edit"

    held.name = original_name
    other.merge_and_record("target_catalog", [Target(id="T 7", name="Other")], lambda _o, new: new)
    catalog.query()
    assert held.name == "Elsewhere"
    assert held.frames == []


def test_a_whole_catalog_rewrite_reads_everything(config: AppConfiguration) -> None:
    """When most documents changed, one full read is made instead."""
    catalog, access, other = _seeded_library(config)
    rewritten = _many_targets(10)
    for target in rewritten:
        target.name = "Rewritten"
    other.put(rewritten, "target_catalog", {})

    listed = catalog.query().items

    assert access.full_reads == 1
    assert access.row_reads == 0
    assert [target.model_dump_json() for target in listed] == _full_listing(config)


def test_the_first_list_after_start_up_reads_everything(config: AppConfiguration) -> None:
    """The start-up read keeps no signs, so the next changed list reads all."""
    catalog, access, other = _library(config)
    other.merge_and_record("target_catalog", [Target(id="M 1", name="New")], lambda _o, new: new)

    catalog.query()

    assert access.full_reads == 2
    assert access.row_reads == 0


def test_a_document_gone_while_reading_falls_back_to_a_full_read(config: AppConfiguration) -> None:
    """A changed document missing when read by id makes the list read all."""
    catalog, access, other = _seeded_library(config)
    other.merge_and_record("target_catalog", [Target(id="T 5", name="New")], lambda _o, new: new)
    access.get_by_ids = lambda _dataset_type, _ids: []

    listed = catalog.query().items

    assert access.full_reads == 1
    assert [target.model_dump_json() for target in listed] == _full_listing(config)


PRIVATE_FRAME_STAMPS = {
    "_file_size": 11,
    "_file_modified_ns": 12,
    "_header_fields_version": 1,
    "_quality_measured_file_size": 13,
    "_quality_measured_file_modified_ns": 14,
    "_quality_measured_metric_set": "abc",
    "_kept_by_hand": True,
}
PRIVATE_QUALITY_NOTES = {
    "_star_width_method": 2,
    "_sky_level_method": 2,
    "_saturated_fraction_limit_adu": 65000.0,
    "_registration_dx_px": 3.5,
    "_registration_dy_px": -4.5,
}
"""Every private value of a frame and of its quality, each with a value.

They are not fields, so the JSON text of a target does not hold them. A code
or a refresh that left one out would lose a measurement without a warning.
"""


def test_the_lists_above_name_every_private_value_of_a_frame() -> None:
    """A new private value must be added to the tests below."""
    frame = FrameRecord(path="/a/1.fits")
    assert set(frame.__private_attributes__) == set(PRIVATE_FRAME_STAMPS)
    assert set(frame.quality.__private_attributes__) == set(PRIVATE_QUALITY_NOTES)


@pytest.mark.parametrize(("name", "value"), [*PRIVATE_FRAME_STAMPS.items(), *PRIVATE_QUALITY_NOTES.items()])
def test_a_private_value_of_a_frame_is_an_edit_that_is_saved(
    config: AppConfiguration, name: str, value: Any
) -> None:
    """The save sees the edit, stores it, and a new program reads it back."""
    catalog, _access, _other = _library(config)
    target = catalog.get("M 1")
    frame = target.frames[0]
    setattr(frame if name in PRIVATE_FRAME_STAMPS else frame.quality, name, value)

    assert target_records._has_unsaved_changes(catalog, target)
    target_records.save_targets(catalog)

    read = CatalogAccess(config=config).get("target_catalog", {})[0].frames[0]
    assert getattr(read if name in PRIVATE_FRAME_STAMPS else read.quality, name) == value


def test_a_refresh_brings_in_the_private_values_another_program_stored(config: AppConfiguration) -> None:
    """The held frame stays the same object and gets every stored value."""
    catalog, _access, other = _library(config)
    held = catalog.get("M 1").frames[0]
    stored = other.get("target_catalog", {})[0]
    stored.frames[0].quality.sky_level_adu = 900.0
    for name, value in PRIVATE_FRAME_STAMPS.items():
        setattr(stored.frames[0], name, value)
    for name, value in PRIVATE_QUALITY_NOTES.items():
        setattr(stored.frames[0].quality, name, value)
    other.merge_and_record("target_catalog", [stored], lambda _old, new: new)

    refreshed = catalog.get("M 1").frames[0]

    assert refreshed is held
    assert refreshed.quality.sky_level_adu == pytest.approx(900.0)
    assert {name: getattr(refreshed, name) for name in PRIVATE_FRAME_STAMPS} == PRIVATE_FRAME_STAMPS
    assert {name: getattr(refreshed.quality, name) for name in PRIVATE_QUALITY_NOTES} == PRIVATE_QUALITY_NOTES
    assert not target_records._has_unsaved_changes(catalog, catalog.get("M 1"))


def test_a_listing_on_another_thread_cannot_drop_a_target_being_created(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new target is stored even when the catalog is listed meanwhile.

    A download lists the targets while the planner adds one. The listing
    reads the stored targets, so one not saved yet must not be there for it
    to drop.
    """
    catalog = TargetCatalog(config, _CountingAccess(config))
    monkeypatch.setattr(catalog, "_download_star_tiles", lambda target: None)
    save = target_records.save_targets
    listing = threading.Thread(target=lambda: target_records.list_targets(catalog))

    def save_after_a_listing(api: Any) -> None:
        """Let the other thread try to list first, then save."""
        listing.start()
        listing.join(timeout=2)
        save(api)

    monkeypatch.setattr(target_records, "save_targets", save_after_a_listing)

    target_records.create_target(catalog, "M 33")
    listing.join(timeout=10)

    assert [target.id for target in TargetCatalog(config, CatalogAccess(config=config)).query().items] == [
        "M 33"
    ]


def test_a_listing_cannot_overwrite_a_frame_edit_under_way(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit that lands while a listing takes in a stored target stays.

    The listing has found the held target unchanged and is about to take the
    stored contents when frames of it are dropped on another thread.
    """
    other_program = CatalogAccess(config=config)
    other_program.put([Target(id="M 1", frames=[FrameRecord(path="/gone/1.fits")])], "target_catalog", {})
    catalog = TargetCatalog(config, CatalogAccess(config=config))
    held = catalog.get("M 1")
    other_program.merge_and_record(
        "target_catalog",
        [Target(id="M 1", name="changed")],
        lambda stored, _: stored.model_copy(update={"name": "x"}),
    )
    edit = threading.Thread(target=lambda: target_frames.index_target(catalog, held, prune_missing=True))
    refresh = target_records._refresh_frames_in_place

    def edit_meanwhile(*frames: Any) -> Any:
        """Let the other thread edit before the stored frames are taken.

        Returns
        -------
        frames : `Any`
            What the real function gives.
        """
        if edit.ident is None:
            edit.start()
            edit.join(timeout=2)
        return refresh(*frames)

    monkeypatch.setattr(target_records, "_refresh_frames_in_place", edit_meanwhile)

    catalog.query()
    edit.join(timeout=10)

    assert CatalogAccess(config=config).get("target_catalog", {})[0].frames == []
