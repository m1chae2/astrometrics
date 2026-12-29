"""Purpose: Tests that a library call through the app is like a direct one.

Description: `app.astrometrics` and `app.wayfinder` run each call in the
backend. A script gives them the same arguments and gets the same kinds of
results as from the library itself. Here the request goes through real JSON
to the backend's `LibraryCallService`, without a server.
"""

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import Astrometrics, StellarObject, Target
from astrometricslib.exceptions import ProcessingError
from backend.app_client import AstrometricsApp
from backend.library_proxy import LibraryProxy, to_json_value
from backend.services.infrastructure.library_call_service import LibraryCallService
from backend.services.rpc_protocol import serialize_rpc_result


@pytest.fixture
def library(initialized_container: Any) -> Astrometrics:
    """Give the backend's library, in the test's own folder.

    Returns
    -------
    library : `Astrometrics`
        The library.
    """
    return initialized_container.astrometrics


@pytest.fixture
def through_the_app(library: Astrometrics) -> LibraryProxy:
    """Give a script's `app.astrometrics`, wired to the backend's service.

    Returns
    -------
    proxy : `LibraryProxy`
        The stand-in.
    """
    service = LibraryCallService(library, MagicMock())

    def call(name: str, path: str, args: list, kwargs: dict) -> Any:
        """Carry a call and its answer as JSON text.

        Returns
        -------
        answer : `Any`
            The answer as plain data.
        """
        sent = json.loads(json.dumps({"args": args, "kwargs": kwargs}))
        return json.loads(json.dumps(serialize_rpc_result(service.call(name, path, **sent))))

    proxy = LibraryProxy(call, "astrometrics")
    proxy._objects._root, proxy._objects._tried = library, True
    return proxy


def test_a_target_comes_back_as_the_librarys_own(through_the_app: LibraryProxy) -> None:
    """A position is given as in the library, and the fields read the same."""
    made = through_the_app.targets.create("M 13", sky=SkyCoord(250.42 * u.deg, 36.46 * u.deg))
    assert isinstance(made, Target)
    read = through_the_app.targets.get("M 13")
    assert isinstance(read, Target)
    assert read.sky.ra.deg == pytest.approx(250.42)
    assert through_the_app.targets.get("nothing here") is None


def test_an_angle_with_a_unit_can_be_given(through_the_app: LibraryProxy) -> None:
    """The unit goes along, so arcminutes stay arcminutes."""
    through_the_app.targets.create("M 14", sky=SkyCoord(50.42 * u.deg, 36.46 * u.deg))
    near = SkyCoord(50.42 * u.deg, 36.96 * u.deg)
    assert through_the_app.targets.query(near=near, radius=20 * u.arcmin).total == 0
    found = through_the_app.targets.query(near=near, radius=40 * u.arcmin)
    assert [target.id for target in found.items] == ["M 14"]


def test_an_object_of_the_library_can_be_given(through_the_app: LibraryProxy, library: Astrometrics) -> None:
    """The backend finds its own record of it."""
    library.targets.create("M 15", sky=SkyCoord(150.42 * u.deg, 36.46 * u.deg))
    target = library.targets.get("M 15")
    changed = through_the_app.targets.update(target, name="Hercules Cluster")
    assert (changed.id, changed.name) == ("M 15", "Hercules Cluster")


def test_a_star_is_sent_as_a_star() -> None:
    """A place can be given as a target or a star, so the kind goes along."""
    assert to_json_value(StellarObject(id="Vega")) == {"subject": "StellarObject", "id": "Vega"}


def _app(monkeypatch: pytest.MonkeyPatch, **job: Any) -> AstrometricsApp:
    """Give an app whose library call is still running when it answers.

    Returns
    -------
    app : `AstrometricsApp`
        The app client. Its job has ended as `job` says.
    """
    app = AstrometricsApp()
    record = SimpleNamespace(**job)

    def call(method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        """Answer like the backend.

        Returns
        -------
        answer : `dict`
            The answer.
        """
        if method == "library:call":
            return {"status": "running", "job_id": "job-1"}
        return {"job": vars(record)}

    monkeypatch.setattr(app, "call", call)
    return app


def test_a_long_run_gives_its_result_like_the_library(monkeypatch: pytest.MonkeyPatch) -> None:
    """The call waits for the job, then rebuilds what the library returned."""
    job = {"id": "job-1", "job_type": "stacking", "target_id": "M 13", "status": "completed"}
    result = {"job": job, "outcome": "ran", "notes": ["Stacked 5 frames."]}
    app = _app(monkeypatch, status="completed", output_metrics={"result": result}, message="")
    run = app.astrometrics.processing.stacking.run("M 13")
    assert type(run).__name__ == "RunResult"
    assert (run.outcome, run.job.id, run.notes) == ("ran", "job-1", ["Stacked 5 frames."])


def test_a_long_run_that_fails_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """The error says why."""
    app = _app(monkeypatch, status="failed", output_metrics=None, message="No frames.")
    with pytest.raises(ProcessingError, match="No frames"):
        app.astrometrics.processing.stacking.run("M 13")
