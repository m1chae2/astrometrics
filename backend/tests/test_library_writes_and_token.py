"""Purpose: Tests for the RPC token, the read-only gate and change events.

Description: ``POST /api/rpc`` needs the session token. While another program
holds the library claim, an RPC method that writes the library is refused
with an error that names the holder, and reads still work. A write that
succeeds sends the ``library:changed`` event with its kind of data, and the
start-up loop tells the app about the claim and takes it when it is free.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from backend import startup
from backend.container import Container
from backend.public_interface import RPC_METHODS, UI_EVENTS
from backend.routers import rpc_router
from backend.services.infrastructure.library_claim import LibraryClaim, LibraryHolder
from backend.services.infrastructure.session_auth import SESSION_TOKEN


def test_rpc_without_a_token_is_refused(client: TestClient) -> None:
    """No header, a wrong token and a wrong scheme all give 401."""
    body = {"jsonrpc": "2.0", "method": "system:frontend_log", "params": {}, "id": 1}
    for headers in (
        {"Authorization": ""},
        {"Authorization": "Bearer wrong"},
        {"Authorization": SESSION_TOKEN},
    ):
        assert client.post("/api/rpc", json=body, headers=headers).status_code == 401


def test_rpc_with_the_token_is_served(client: TestClient) -> None:
    """The right token passes the check."""
    body = {"jsonrpc": "2.0", "method": "system:frontend_log", "params": {}, "id": 1}
    assert client.post("/api/rpc", json=body).status_code == 200


def test_the_open_routes_need_no_token() -> None:
    """The ready route and the status page stay open."""
    from backend.main_backend import app

    anonymous = TestClient(app, client=("127.0.0.1", 50000))
    assert anonymous.get("/").status_code == 200
    assert anonymous.get("/api/ready").status_code in (200, 503)
    assert anonymous.get("/api/session-token").json()["token"] == SESSION_TOKEN


def test_every_declared_write_method_is_an_rpc_method() -> None:
    """The write lists name only methods the backend serves."""
    assert set(rpc_router.LIBRARY_WRITE_METHODS) <= set(RPC_METHODS)
    assert rpc_router.SETTING_WRITE_METHODS <= set(RPC_METHODS)
    assert "library:changed" in {event.name for event in UI_EVENTS}


@pytest.fixture
def held_library(initialized_container: Container, monkeypatch: pytest.MonkeyPatch) -> LibraryHolder:
    """Make the shared container look read-only, held by another program.

    Returns
    -------
    holder : `LibraryHolder`
        The pretend holder.
    """
    holder = LibraryHolder(process_id=4242, command="python scripts/stack.py")
    monkeypatch.setattr(initialized_container.library_claim, "holder", holder)
    return holder


def test_a_library_write_is_refused_naming_the_holder(
    client: TestClient, held_library: LibraryHolder
) -> None:
    """A write method gives an error that names the program and process."""
    reply = client.post(
        "/api/rpc", json={"jsonrpc": "2.0", "method": "target:delete", "params": {"target_id": "x"}, "id": 1}
    ).json()
    assert "python scripts/stack.py (process 4242)" in reply["error"]["data"]["message"]
    assert reply["error"]["data"]["code"] == "conflict"


def test_a_read_still_works_while_the_library_is_held(
    client: TestClient, held_library: LibraryHolder
) -> None:
    """Reads are not refused."""
    reply = client.post(
        "/api/rpc", json={"jsonrpc": "2.0", "method": "target:list", "params": {}, "id": 1}
    ).json()
    assert "error" not in reply


@pytest.mark.anyio
async def test_a_successful_write_sends_the_change_event(
    initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write announces its domain; a read and an event-less job do not."""
    announce = MagicMock()
    monkeypatch.setattr(initialized_container.astrometrics_service, "broadcast_library_changed", announce)
    monkeypatch.setattr(rpc_router.rpc_registry, "execute", AsyncMock(return_value={"status": "success"}))

    await rpc_router.dispatch_rpc("target:update", {})
    await rpc_router.dispatch_rpc("astronomy:delete", {})
    await rpc_router.dispatch_rpc("system:save_config", {})
    await rpc_router.dispatch_rpc("target:list", {})
    await rpc_router.dispatch_rpc("processing:stack", {})

    assert [call.args for call in announce.call_args_list] == [
        ("targets", "target:update"),
        ("stars", "astronomy:delete"),
        ("settings", "system:save_config"),
    ]


@pytest.mark.anyio
async def test_a_failed_write_sends_no_event(
    initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing changed, so nothing is announced."""
    announce = MagicMock()
    monkeypatch.setattr(initialized_container.astrometrics_service, "broadcast_library_changed", announce)
    monkeypatch.setattr(rpc_router.rpc_registry, "execute", AsyncMock(side_effect=ValueError("no")))

    outcome = await rpc_router.dispatch_rpc("target:update", {})

    assert outcome.error is not None
    announce.assert_not_called()


def test_the_start_up_loop_tells_the_app_and_takes_the_claim_once_free(
    initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While held the status says so; when free the claim is taken."""
    claim = LibraryClaim("unused.db")
    claim.holder = LibraryHolder(process_id=7, command="other")
    monkeypatch.setattr(initialized_container, "library_claim", claim)
    attempts = iter([False, True])

    def try_claim() -> bool:
        """Fail once, then succeed like a holder that exited.

        Returns
        -------
        is_writer : `bool`
            Whether the claim was taken.
        """
        if next(attempts):
            claim.holder = None
            claim.is_writer = True
            return True
        return False

    monkeypatch.setattr(claim, "try_claim", try_claim)
    service = initialized_container.astrometrics_service
    statuses = MagicMock()
    announce = MagicMock()
    monkeypatch.setattr(service, "update_library_status", statuses)
    monkeypatch.setattr(service, "broadcast_library_changed", announce)
    claimed = MagicMock()
    monkeypatch.setattr(initialized_container.job_repository, "read_only", True)

    startup.check_library_claim(claimed)
    assert statuses.call_args.args[0]["read_only"] is True
    claimed.assert_not_called()

    startup.check_library_claim(claimed)
    claimed.assert_called_once()
    assert statuses.call_args.args[0] == {"read_only": False, "holder_process_id": None, "holder_command": ""}
    assert initialized_container.job_repository.read_only is False
    announce.assert_called_once_with("jobs", "library:claimed")


def test_a_job_that_ends_sends_the_change_event(
    initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job that was running and is not now announces that data changed."""
    announce = MagicMock()
    monkeypatch.setattr(initialized_container.astrometrics_service, "broadcast_library_changed", announce)
    monkeypatch.setattr(initialized_container.astrometrics_service, "update_processing_jobs", MagicMock())
    job = MagicMock(id="job-1", target_id="M 31", status="running")
    monkeypatch.setattr(startup, "_running_job_ids", set())
    monkeypatch.setattr(
        initialized_container.job_service, "get_active_jobs", MagicMock(side_effect=[[job], [job], []])
    )

    startup.publish_running_jobs()
    startup.publish_running_jobs()
    announce.assert_not_called()
    startup.publish_running_jobs()
    announce.assert_called_once_with("jobs", "job:ended")
