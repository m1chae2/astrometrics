"""Shared pytest fixtures and test-session bootstrapping for backend tests.

The temporary library, database and settings file are made once for the whole
repository, in the root `conftest.py`. This file adds only what the backend
tests need on top of them: fake connections to online astronomy databases,
the shared container, and a test client for the web app.
"""

import os
import sys
from collections.abc import Iterator
from typing import TYPE_CHECKING

from pytest_mock import MockerFixture

# Set the testing flag immediately so any module loading later sees it
os.environ["ASTROMETRICS_TESTING"] = "1"

# Use the headless Agg backend for Matplotlib, to avoid Tkinter warnings
import matplotlib

matplotlib.use("Agg")

# Mock astroquery to avoid external calls
from unittest.mock import MagicMock

# The root conftest.py has already put a stand-in for astroquery in place. It
# is kept, because the Windows run has the tests of all packages in one
# process: a second stand-in here would reach the library's tests too. Only
# the Gaia part is missing there.
sys.modules.setdefault("astroquery.gaia", MagicMock())

import pytest
from fastapi.testclient import TestClient

if TYPE_CHECKING:
    from backend.container import Container


@pytest.fixture(scope="session", autouse=True)
def initialized_container() -> Iterator[Container]:
    """Build the shared container once for the whole test session.

    Importing `backend.main_backend` builds nothing; the server's lifespan
    does it. The `client` fixture does not run the lifespan, so tests that
    need the services get them from this fixture instead. It uses the
    simulated INDI driver because `ASTROMETRICS_TESTING` is set above.

    Yields
    ------
    container : `Container`
        The initialized shared container.
    """
    from backend.container import container

    container.init_resources()
    yield container
    container.shutdown_resources()


@pytest.fixture
def client() -> TestClient:
    """FastAPI test client fixture.

    Returns
    -------
    client : `~fastapi.testclient.TestClient`
        A `TestClient` wrapping the high-level interface FastAPI `app`.
    """
    from backend.main_backend import app
    from backend.services.infrastructure.session_auth import SESSION_TOKEN

    return TestClient(app, headers={"Authorization": f"Bearer {SESSION_TOKEN}"}, client=("127.0.0.1", 50000))


@pytest.fixture
def mock_container(mocker: MockerFixture) -> Container:
    """Fixture to mock the DI container and its services.

    Returns
    -------
    container : `Container`
        The module-level singleton `Container` instance.
    """
    from backend.container import container

    return container
