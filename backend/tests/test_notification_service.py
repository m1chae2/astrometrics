"""Tests for NotificationService storage.

These tests check that concurrent writers keep the file valid, that a write
never leaves a partial file, and that a corrupt file is moved aside with one
warning instead of breaking every later notification.
"""

import json
import logging
import threading
from pathlib import Path

import pytest

from backend.services.infrastructure.notification_service import NotificationService


def test_notify_and_read_back(tmp_path: Path) -> None:
    """A stored notification comes back as unread."""
    service = NotificationService(str(tmp_path / "notes" / "notifications.json"))
    service.notify("M 31", "Stack finished", status="success")

    notifications = service.get_notifications()

    assert [n["message"] for n in notifications] == ["Stack finished"]


def test_corrupt_file_is_backed_up_and_replaced(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A file that is not valid JSON is backed up and replaced."""
    storage = tmp_path / "notifications.json"
    storage.write_text('[{"id": "a"}]\n{extra data')
    service = NotificationService(str(storage))

    with caplog.at_level(logging.DEBUG, logger="backend.services.infrastructure.notification_service"):
        service.notify("M 31", "Stack finished")
        notifications = service.get_notifications()
        service.mark_as_read("M 31_0")

    backups = list(tmp_path.glob("notifications.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text() == '[{"id": "a"}]\n{extra data'
    assert [n["message"] for n in notifications] == ["Stack finished"]
    assert caplog.text.count("could not be read") == 1
    assert backups[0].name in caplog.text


def test_reads_tolerate_a_corrupt_file(tmp_path: Path) -> None:
    """Reads on a corrupt file return nothing and set it aside."""
    storage = tmp_path / "notifications.json"
    storage.write_text("{not json")
    service = NotificationService(str(storage))

    assert service.get_notifications() == []
    service.mark_as_read("x")

    assert len(list(tmp_path.glob("notifications.json.corrupt-*"))) == 1
    assert json.loads(storage.read_text()) == []


def test_concurrent_notify_keeps_valid_json_and_all_entries(tmp_path: Path) -> None:
    """Many threads writing at once leave a valid file holding every entry."""
    storage = tmp_path / "notifications.json"
    service = NotificationService(str(storage))

    threads = [threading.Thread(target=service.notify, args=(f"T{i}", f"m{i}")) for i in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    stored = json.loads(storage.read_text())
    assert len(stored) == 30
    assert {n["message"] for n in stored} == {f"m{i}" for i in range(30)}
    assert not list(tmp_path.glob("notifications.json.corrupt-*"))


def test_queue_is_capped_at_fifty(tmp_path: Path) -> None:
    """Only the newest fifty notifications are kept."""
    service = NotificationService(str(tmp_path / "notifications.json"))
    for i in range(60):
        service.notify("T", f"m{i}")

    messages = [n["message"] for n in service.get_notifications(unread_only=False)]

    assert messages == [f"m{i}" for i in range(10, 60)]


def test_write_leaves_no_temporary_file_and_failure_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that fails midway keeps the old file and leaves no strays."""
    storage = tmp_path / "notifications.json"
    service = NotificationService(str(storage))
    service.notify("T", "first")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["notifications.json"]

    def broken_replace(source: str, destination: str) -> None:
        """Fail like a full disk.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("disk full")

    monkeypatch.setattr("backend.services.infrastructure.notification_service.os.replace", broken_replace)
    service.notify("T", "second")

    assert sorted(path.name for path in tmp_path.iterdir()) == ["notifications.json"]
    assert [n["message"] for n in json.loads(storage.read_text())] == ["first"]


def test_bytes_that_are_not_text_count_as_a_corrupt_file(tmp_path: Path) -> None:
    """A file with bytes that are not valid UTF-8 is set aside, not raised."""
    storage = tmp_path / "notifications.json"
    storage.write_bytes(b"[\xff\xfe\x00 not text")
    service = NotificationService(str(storage))

    service.notify("M 31", "Stack finished")

    assert [n["message"] for n in service.get_notifications()] == ["Stack finished"]
    assert len(list(tmp_path.glob("notifications.json.corrupt-*"))) == 1


def test_old_file_is_copied_once_and_kept(tmp_path: Path) -> None:
    """An old queue file is copied to the new place, not moved."""
    legacy = tmp_path / "code" / "notifications.json"
    legacy.parent.mkdir()
    legacy.write_text(json.dumps([{"id": "a", "message": "Old note", "read": False}]))
    storage = tmp_path / "state" / "notifications.json"

    service = NotificationService(str(storage), legacy_path=str(legacy))

    assert [n["message"] for n in service.get_notifications()] == ["Old note"]
    assert json.loads(legacy.read_text())[0]["id"] == "a"
    # The new file now wins; a later change to the old one is ignored.
    legacy.write_text("[]")
    again = NotificationService(str(storage), legacy_path=str(legacy))
    assert [n["message"] for n in again.get_notifications()] == ["Old note"]


def test_bad_old_file_starts_an_empty_queue(tmp_path: Path) -> None:
    """An old file that is not a list is left alone and not copied."""
    legacy = tmp_path / "old.json"
    legacy.write_text("{not json")

    service = NotificationService(str(tmp_path / "new.json"), legacy_path=str(legacy))

    assert service.get_notifications() == []
    assert legacy.read_text() == "{not json"


def test_container_keeps_the_queue_in_the_state_folder() -> None:
    """The queue folder is the (test) state folder, not the code folder."""
    from astrometricslib.foundation.config import get_configuration

    state = get_configuration().get_state_path()

    assert state.name == "astrometrics"
    assert "xdg_state" in state.parts
