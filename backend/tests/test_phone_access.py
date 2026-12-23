"""Purpose: Tests for the phone key, its file and the ``phone:`` calls.

Description: The phone key is a separate, view-only secret. No key exists
until the user creates one, a damaged file means there is none, and the file
is readable by its owner only.
"""

import json
import stat
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.launch_contract import REAL_CONFIG_HOME_VARIABLE
from backend.services.infrastructure import phone_access


@pytest.fixture(autouse=True)
def settings_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the key file in the test's own folder.

    Returns
    -------
    folder : `pathlib.Path`
        The settings folder of this test.
    """
    monkeypatch.setenv(REAL_CONFIG_HOME_VARIABLE, str(tmp_path))
    return tmp_path / "astrometrics"


def test_there_is_no_key_until_one_is_created(settings_folder: Path) -> None:
    """Without a key nothing matches, whatever is sent."""
    assert phone_access.read_key() is None
    for supplied in (None, "", "2222-2222-2222"):
        assert not phone_access.is_key_valid(supplied)
    assert not settings_folder.exists()


def test_a_key_is_twelve_characters_without_look_alikes() -> None:
    """The alphabet leaves out 0, O, 1, I and L."""
    assert not set("0O1IL") & set(phone_access.KEY_ALPHABET)
    keys = {phone_access.create_key() for _ in range(20)}
    assert len(keys) == 20
    for key in keys:
        assert len(key) == 12
        assert set(key) <= set(phone_access.KEY_ALPHABET)
    assert phone_access.format_key("ABCDEFGH2345") == "ABCD-EFGH-2345"


def test_the_key_matches_without_dashes_spaces_or_case() -> None:
    """A typed key is compared in one form."""
    key = phone_access.create_key()
    shown = phone_access.format_key(key)
    for supplied in (key, shown, shown.lower(), shown.replace("-", " "), f"  {key}  "):
        assert phone_access.is_key_valid(supplied)
    assert not phone_access.is_key_valid(key[:-1])
    assert not phone_access.is_key_valid("é" * 12)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_file_is_for_the_owner_only(settings_folder: Path) -> None:
    """The file has mode 0600 and no temporary file is left."""
    phone_access.create_key()
    phone_access.create_key()
    path = settings_folder / "phone_access.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [entry.name for entry in settings_folder.iterdir()] == ["phone_access.json"]
    assert path.parent == phone_access.key_file_path().parent


@pytest.mark.parametrize(
    "content", ["", "{", "[]", '{"key": 5}', '{"key": ""}', '{"key": "ABC"}', '{"key": "000000000000"}']
)
def test_a_damaged_file_means_no_key(settings_folder: Path, content: str) -> None:
    """A file that does not hold a whole key refuses everything."""
    settings_folder.mkdir(parents=True)
    (settings_folder / "phone_access.json").write_text(content, encoding="utf-8")
    assert phone_access.read_key() is None
    assert not phone_access.is_key_valid("000000000000")


def _call(client: TestClient, method: str) -> dict:
    """Make one RPC call.

    Returns
    -------
    result : `dict`
        The call's result.
    """
    reply = client.post("/api/rpc", json={"jsonrpc": "2.0", "method": method, "params": {}, "id": 1})
    return reply.json()["result"]["data"]


def test_the_rpc_calls_create_replace_and_remove_the_key(
    client: TestClient, settings_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The three calls answer the same record."""
    monkeypatch.setenv("ASTROMETRICS_PHONE_PORT", "5099")
    monkeypatch.setattr(phone_access, "detect_lan_ip", lambda: "192.168.1.9")

    before = _call(client, "phone:get_access")
    assert before["key"] is None
    assert before["address"] == "192.168.1.9"
    assert before["port"] == 5099
    assert before["isOpen"] is False
    assert before["problem"] is None
    assert before["hostName"].endswith(".local")

    first = _call(client, "phone:create_key")["key"]
    assert len(first) == 14 and first.count("-") == 2
    assert _call(client, "phone:get_access")["key"] == first
    second = _call(client, "phone:create_key")["key"]
    assert second != first
    assert not phone_access.is_key_valid(first)

    assert _call(client, "phone:remove_key")["key"] is None
    assert not (settings_folder / "phone_access.json").exists()


def test_a_closed_port_and_no_address_are_reported(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test run says why it is closed; a loopback address is not given."""
    monkeypatch.delenv("ASTROMETRICS_PHONE_PORT", raising=False)
    monkeypatch.setattr(phone_access, "detect_lan_ip", lambda: "127.0.0.1")
    created = _call(client, "phone:create_key")
    assert created["isOpen"] is False
    assert created["problem"] == "A test run does not open the phone port."
    assert created["port"] == 5001
    assert created["address"] is None


def test_the_phone_calls_need_the_session_token(client: TestClient) -> None:
    """The phone key cannot manage itself, and neither can a stranger."""
    key = phone_access.create_key()
    body = {"jsonrpc": "2.0", "method": "phone:get_access", "params": {}, "id": 1}
    for authorization in (f"Bearer {key}", f"Bearer {phone_access.format_key(key)}", ""):
        response = client.post("/api/rpc", json=body, headers={"Authorization": authorization})
        assert response.status_code == 401
        assert key not in response.text
    assert json.loads(phone_access.key_file_path().read_text(encoding="utf-8")) == {"key": key}
