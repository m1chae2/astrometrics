"""Purpose: Test what the simulated evening uses to steer and judge itself.

Description: The evening (``test_integration_night_live.py``) takes about 20
minutes and needs the real programs, so its parts are tested here without
them: the made-up site, the protection of the user's files, the processing
steps against an app that answers from this file, and the checks of a solved
stack on a picture made here.
"""

import json
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from backend.services.data.target_service import ListedStack
from simulator.test import evening_isolation as isolation
from simulator.test import evening_processing as processing
from simulator.test import evening_record
from simulator.test import test_integration_night_live as night


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2027, 3, 21, 3, tzinfo=UTC),
        datetime(2027, 6, 21, 12, tzinfo=UTC),
        datetime(2027, 9, 21, 19, tzinfo=UTC),
        datetime(2027, 12, 31, 20, 30, tzinfo=UTC),
    ],
)
def test_the_made_up_site_has_both_targets_up_at_any_date_and_hour(moment: datetime) -> None:
    """Both stand high enough there; the dark is checked by the choice."""
    site, zone = night.dark_site(moment)

    latitude, longitude = (float(part) for part in site.split(",")[:2])
    assert zone.startswith("Etc/GMT")
    assert latitude in night.SITE_LATITUDES_DEG
    for target in night.PLACES:
        altitude, _hour_angle = night.height_and_hour_angle(latitude, longitude, moment, target)
        assert altitude >= night.LOWEST_ALTITUDE_DEG


def test_an_unsealed_process_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The account's own home and settings folder are refused."""
    monkeypatch.setenv("HOME", str(isolation.ACCOUNT_HOME))
    for name in isolation.XDG_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    assert isolation.unsealed() == ["HOME", *isolation.XDG_DEFAULTS]

    monkeypatch.setenv("HOME", str(tmp_path))
    assert isolation.unsealed() == []
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolation.ACCOUNT_HOME / ".config"))
    assert isolation.unsealed() == ["XDG_CONFIG_HOME"]


@pytest.fixture
def sleeper(tmp_path: Path) -> Iterator[Any]:
    """Run a program with the folders of a backend inside the test's folder.

    Yields
    ------
    start : callable
        Takes the settings' library folder and gives the app and process.
    """
    started = []

    def start(library: Path) -> tuple[SimpleNamespace, int]:
        """Start the program and an app that names its folders.

        Returns
        -------
        app, process_id : `types.SimpleNamespace`, `int`
            What `require_own_folders` asks.
        """
        environment = {name: str(tmp_path / name) for name in ("HOME", *isolation.XDG_DEFAULTS)}
        environment["ASTROMETRICS_CONFIG_PATH"] = str(tmp_path / "settings.toml")
        process = subprocess.Popen(
            [sys.executable, "-c", "print(flush=True); input()"],
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        started.append(process)
        # Right after the start, Linux may still show no variables for it. Its
        # first line says that it runs.
        process.stdout.readline()
        settings = {
            "Image Library": {name: str(library) for name in ("path", "frames_path", "stacks_path")},
            "Wayfinding Library": {"path": str(tmp_path / "wayfinding")},
        }
        return SimpleNamespace(call=lambda method: settings), process.pid

    yield start
    for process in started:
        process.communicate(b"\n", timeout=10)


def test_an_app_inside_the_test_folder_may_write(sleeper: Any, tmp_path: Path) -> None:
    """Every folder the app names lies in the folder."""
    app, process_id = sleeper(tmp_path / "library")

    isolation.require_own_folders(app, process_id, tmp_path)


def test_an_app_with_a_library_elsewhere_stops_the_test(sleeper: Any, tmp_path: Path) -> None:
    """One folder outside is enough, and it is named."""
    app, process_id = sleeper(isolation.ACCOUNT_HOME / "Astrometrics" / "Library")

    with pytest.raises(AssertionError, match="writes outside the test's folder"):
        isolation.require_own_folders(app, process_id, tmp_path)


def test_a_flatpak_siril_gets_no_file_outside_the_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It takes back the app's host access and adds the test's folder."""
    monkeypatch.setattr(processing, "installed_siril", lambda: "flatpak")

    command = processing.siril_command(tmp_path, tmp_path / "gaia.dat").split()

    assert command[:4] == ["flatpak", "run", "--no-documents-portal", "--nofilesystem=host"]
    assert f"--filesystem={tmp_path.resolve()}" in command
    assert f"--filesystem={tmp_path.resolve() / 'gaia.dat'}:ro" in command
    assert command[-1] == "org.siril.Siril"


class _Step:
    """A step whose waits end at once or fail."""

    def until(self, condition: Any, what: str, every_s: float = 1.0) -> Any:
        """Look until the condition holds.

        Returns
        -------
        value : `object`
            The value of the condition.

        Raises
        ------
        AssertionError
            If it does not hold after a few looks.
        """
        for _look in range(5):
            if value := condition():
                return value
        raise AssertionError(what)


class _App:
    """An app that stacks and analyzes by answering as the real one does."""

    def __init__(self, stacks: list[str], ends: str = "completed") -> None:
        """Keep the paths that a job ends in, and the calls made."""
        self.ends = ends
        self.stacks = stacks
        self.calls: list[tuple[str, dict]] = []
        frames = SimpleNamespace(query=lambda target: [SimpleNamespace(path=f"/f/{n}") for n in range(2)])
        targets = SimpleNamespace(get=lambda name: name, frames=frames)
        self.astrometrics = SimpleNamespace(targets=targets)

    def call(self, method: str, params: dict) -> Any:
        """Answer one method.

        Returns
        -------
        reply : `object`
            In the shape of the real backend's.
        """
        self.calls.append((method, params))
        if method == "processing:stack":
            return {"status": "started", "job_id": "images", "spectra_job_id": "spectra"}
        if method == "analysis:analyze_image":
            return {"status": "started", "job_id": "analysis"}
        assert method == "jobs:query"
        return {"job": {"status": self.ends, "message": None, "log_file_path": None}}


def test_stacking_waits_for_each_job_before_the_analysis() -> None:
    """The images, then the spectra, then the analysis of all frames."""
    app = _App([])

    jobs = processing.stack_and_analyze(_Step(), app, "M 13", ("astrometry",), again=True)

    assert jobs == ["images", "spectra"]
    assert app.calls[0] == (
        "processing:stack",
        {"target_id": "M 13", "image_files": ["/f/0", "/f/1"], "force": True},
    )
    assert [params.get("job_id") for method, params in app.calls if method == "jobs:query"] == [
        "images",
        "spectra",
        "analysis",
    ]


def test_a_failed_stack_stops_the_processing() -> None:
    """Nothing is analyzed after it."""
    app = _App([], ends="failed")

    with pytest.raises(AssertionError, match="The stack of M 13 ended failed"):
        processing.stack_and_analyze(_Step(), app, "M 13", ("astrometry",))

    assert "analysis:analyze_image" not in [method for method, _params in app.calls]


def _solved_stack(folder: Path, frames: int, place: tuple[float, float]) -> dict[str, Any]:
    """Make a stack file with a plate solution, listed as the app lists it.

    Returns
    -------
    stack : `dict`
        The app's entry for it.
    """
    sky = WCS(naxis=2)
    sky.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    sky.wcs.crval = place
    sky.wcs.crpix = [50.5, 50.5]
    scale = processing.PIXEL_SCALE_ARCSEC / 3600.0
    sky.wcs.cdelt = [-scale, scale]
    path = folder / "stack.fits"
    fits.PrimaryHDU(np.zeros((100, 100), dtype=np.uint16), header=sky.to_header()).writeto(path)
    return ListedStack(
        configuration_key="camera@405mm", stacked_image=str(path), frames_stacked=frames
    ).model_dump()


def test_a_stack_with_the_frames_at_its_place_passes(tmp_path: Path) -> None:
    """The count, the position and the scale all agree."""
    place = processing.SAMPLE_PLACE
    stack = _solved_stack(tmp_path, 5, (place.ra.deg, place.dec.deg))

    processing.check_stack(None, stack, 5, place)

    with pytest.raises(AssertionError, match="holds 5 frames, not 8"):
        processing.check_stack(None, stack, 8, place)


def test_a_stack_solved_elsewhere_fails(tmp_path: Path) -> None:
    """One degree north of its target is not the target."""
    place = processing.SAMPLE_PLACE
    stack = _solved_stack(tmp_path, 5, (place.ra.deg, place.dec.deg + 1.0))

    with pytest.raises(AssertionError, match="arcmin away"):
        processing.check_stack(None, stack, 5, place)


@pytest.mark.parametrize("outcome", ["passed", "failed"])
def test_a_blanked_stack_fails_the_calibration_check(outcome: str) -> None:
    """The library's own check of the zero pixels decides."""
    row = {"metric": "stacking.zero_pixel_fraction", "value": 0.0, "status": "measured"}
    row["check_outcome"] = outcome
    log = {"log_lines": [{"text": "No dark frames match 30 s."}]}
    app = SimpleNamespace(call=lambda method, params: log if method == "jobs:query" else [row])

    if outcome == "passed":
        processing.check_calibration(app, "M 13", ["images"])
    else:
        with pytest.raises(AssertionError, match="damaged the stack"):
            processing.check_calibration(app, "M 13", ["images"])


def _phd2(state: str) -> tuple[int, threading.Thread]:
    """Answer one connection as PHD2's event server does.

    Returns
    -------
    port, thread : `int`, `threading.Thread`
        Where it listens, and the thread that answers.
    """
    server = socket.create_server(("127.0.0.1", 0))

    def answer() -> None:
        """Send the first events of a connection."""
        with server, server.accept()[0] as connection:
            events = [{"Event": "Version"}, {"Event": "AppState", "State": state}]
            connection.sendall("".join(json.dumps(event) + "\r\n" for event in events).encode())

    thread = threading.Thread(target=answer, daemon=True)
    thread.start()
    return server.getsockname()[1], thread


def test_the_watch_notes_the_guider_while_the_second_target_is_imaged() -> None:
    """A session that goes on is seen; a paused one stops the test."""
    port, thread = _phd2("Guiding")
    now = {"state": "running", "failed": False, "target_name": night.SECOND_TARGET, "step": "imaging"}
    watch = night.Watch(SimpleNamespace(session=lambda: now), SimpleNamespace(guider_port=port))

    watch.look()
    thread.join(timeout=10)

    assert [state for _moment, state in watch.guider] == ["Guiding"]
    now["state"] = "paused"
    with pytest.raises(AssertionError, match="The imaging stopped"):
        watch.look()


def test_a_run_records_its_memory_and_what_the_screens_showed(tmp_path: Path) -> None:
    """A program the test started is counted; an answer that fails is kept."""
    program = 'held = b"x" * (80 * 1024**2); print("held", flush=True); input()'
    holder = subprocess.Popen([sys.executable, "-c", program], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def call(method: str, params: dict, timeout: float) -> Any:
        """Answer the screens' reads, all but the jobs.

        Returns
        -------
        reply : `dict`
            The method asked.

        Raises
        ------
        OSError
            For the job list.
        """
        if method == "jobs:query":
            raise OSError("gone")
        return {"asked": method}

    try:
        assert holder.stdout.readline() == b"held\n"
        with evening_record.Recorder(tmp_path / "records", ["M 13"]) as recorder:
            recorder.app = SimpleNamespace(call=call)
            recorder.write_state()
    finally:
        holder.communicate(b"\n", timeout=10)

    memory = json.loads((tmp_path / "records" / "memory.json").read_text(encoding="utf-8"))
    assert memory["most held, MB"]["test and simulators"] >= 80
    assert memory["least free, MB"] <= memory["computer, MB"]
    state = json.loads((tmp_path / "records" / "screen_state.json").read_text(encoding="utf-8"))
    assert state["session"] == {"asked": "sequencer:status"}
    assert state["stacks of M 13"] == {"asked": "target:get_files"}
    assert state["jobs"] == "no answer: gone"


def test_the_app_and_siril_get_half_of_the_cores(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other half stays free for the telescope's programs."""
    monkeypatch.setattr(night.os, "sched_getaffinity", lambda process: set(range(4)))

    assert night.app_cores() == {0, 1}


class _CalibrationFrames:
    """A library's calibration frames, deleted only with their list's token."""

    def __init__(self) -> None:
        """Hold one frame of each kind."""
        self.held = {kind: [SimpleNamespace(path=f"/c/{kind}")] for kind in ("flat", "dark", "bias")}

    def query(self, kind: str) -> list:
        """List the frames of a kind.

        Returns
        -------
        frames : `list`
            A copy.
        """
        return list(self.held[kind])

    def delete(self, frames: list, token: str | None = None) -> SimpleNamespace:
        """Say what would go, or with the token delete it.

        Returns
        -------
        result : `types.SimpleNamespace`
            The library's answer.
        """
        if token is None:
            return SimpleNamespace(token="t", outcome="needs_token", failed=[])
        for kind, held in self.held.items():
            self.held[kind] = [frame for frame in held if frame not in frames]
        return SimpleNamespace(token=None, outcome="deleted", failed=[])


def test_the_simulated_flats_and_bias_leave_the_library() -> None:
    """The darks stay."""
    frames = _CalibrationFrames()
    app = SimpleNamespace(astrometrics=SimpleNamespace(calibration=SimpleNamespace(frames=frames)))

    processing.remove_simulated_calibration(app)

    assert {kind: len(held) for kind, held in frames.held.items()} == {"flat": 0, "dark": 1, "bias": 0}


def test_the_guider_is_judged_only_while_pictures_are_taken() -> None:
    """Its stop after the last picture is no fault; one before it is."""
    start = datetime(2027, 1, 2, 5, 8, 4, tzinfo=UTC)
    end = start + timedelta(seconds=125)
    watch = night.Watch(step=None, evening=None)
    watch.guider = [(start + timedelta(seconds=10), "Guiding"), (end + timedelta(seconds=1), "Stopped")]
    assert watch.guider_between(start, end) == {"Guiding"}

    watch.guider.append((end - timedelta(seconds=20), "LostLock"))
    assert watch.guider_between(start, end) == {"Guiding", "LostLock"}
