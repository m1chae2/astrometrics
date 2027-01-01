"""Purpose: Record what a run did, so that a failure needs no second run.

Description: While the evening runs, a thread writes two files into a folder
of the test, which GitHub keeps when the run fails:

- ``memory.json``: the most memory each part has held (the app with the
  programs it starts, Siril, KStars, and the test with the simulators), and
  the least the computer had free;
- ``screen_state.json``: what the app's screens last showed (the session,
  tonight's plan, the newest jobs and each target's stacks).

Both are written again every few seconds, so they are there when a run is cut
off. They hold nothing private: the site is made up and the paths are the
test's.
"""

import json
import os
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any

from backend.public_interface import AppRpcError, AppUnreachableError, AstrometricsApp

SAMPLE_S = 5.0
"""Seconds between two looks at the memory."""

STATE_EVERY = 3
"""The screens are read at every third look."""

PARTS = ("app", "Siril", "KStars", "test and simulators")
"""What the memory is counted for."""


def resident_mb(process_id: int) -> float:
    """Read how much memory a program holds now.

    Parameters
    ----------
    process_id : `int`
        The program.

    Returns
    -------
    megabytes : `float`
        Its share of the pages it holds, or all of them where the share cannot
        be read; 0 when it has ended.
    """
    process = Path("/proc") / str(process_id)
    try:
        for line in (process / "smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    try:
        pages = int((process / "statm").read_text().split()[1])
    except OSError:
        return 0.0
    return pages * os.sysconf("SC_PAGE_SIZE") / 1024**2


def descendants(root: int) -> list[int]:
    """List a program and every program started below it.

    Returns
    -------
    process_ids : `list` [`int`]
        The root first.
    """
    children: dict[int, list[int]] = {}
    for process in Path("/proc").iterdir():
        if process.name.isdigit():
            try:
                after_name = (process / "stat").read_text().rpartition(")")[2].split()
            except OSError:
                continue
            children.setdefault(int(after_name[1]), []).append(int(process.name))
    found, waiting = [], [root]
    while waiting:
        found.append(waiting.pop())
        waiting.extend(children.get(found[-1], []))
    return found


def memory_of_parts(root: int, app_group: int | None) -> dict[str, float]:
    """Count the memory held now below a program, by part.

    Parameters
    ----------
    root : `int`
        The test's process.
    app_group : `int` or `None`
        The process group the app's backend was started in.

    Returns
    -------
    megabytes : `dict` [`str`, `float`]
        For each of `PARTS`.
    """
    held = dict.fromkeys(PARTS, 0.0)
    for process_id in descendants(root):
        try:
            name = (Path("/proc") / str(process_id) / "comm").read_text().strip()
            group = os.getpgid(process_id)
        except OSError:
            continue
        if name.startswith("siril"):
            part = "Siril"
        elif name == "kstars":
            part = "KStars"
        else:
            part = "app" if group == app_group else "test and simulators"
        held[part] += resident_mb(process_id)
    return held


def free_and_total_mb() -> tuple[float, float]:
    """Read the computer's memory.

    Returns
    -------
    free, total : `float`
        What a new program could still get, and all of it, in megabytes.
    """
    lines = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return int(lines["MemAvailable"].split()[0]) / 1024, int(lines["MemTotal"].split()[0]) / 1024


def screen_state(app: AstrometricsApp, targets: Iterable[str]) -> dict[str, Any]:
    """Read what the app's screens show now.

    Parameters
    ----------
    app : `AstrometricsApp`
        The app.
    targets : `~collections.abc.Iterable` [`str`]
        The targets whose stacks are read.

    Returns
    -------
    state : `dict`
        Each answer, or why there was none.
    """
    asks = {
        "session": ("sequencer:status", {}),
        "tonight": ("plan:current_schedule", {}),
        "jobs": ("jobs:query", {"limit": 40}),
        **{f"stacks of {name}": ("target:get_files", {"target_id": name}) for name in targets},
    }
    state: dict[str, Any] = {}
    for name, (method, params) in asks.items():
        try:
            state[name] = app.call(method, params, timeout=20.0)
        except (AppRpcError, AppUnreachableError, OSError, ValueError) as error:
            state[name] = f"no answer: {error}"
    return state


def _write(path: Path, content: dict[str, Any]) -> None:
    """Replace a record with its newest content, in one step."""
    new = path.with_suffix(".new")
    new.write_text(json.dumps(content, indent=1, default=str), encoding="utf-8")
    new.replace(path)


class Recorder:
    """Write the records of one run while it goes on.

    Parameters
    ----------
    folder : `pathlib.Path`
        Where the two files are written. It is created.
    targets : `~collections.abc.Iterable` [`str`]
        The targets whose stacks are read.
    """

    def __init__(self, folder: Path, targets: Iterable[str]) -> None:
        """Make the folder; nothing is recorded before `__enter__`."""
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.targets = list(targets)
        #: The app once it answers, and its process group.
        self.app: AstrometricsApp | None = None
        self.app_group: int | None = None
        self.peak = dict.fromkeys((*PARTS, "together"), 0.0)
        self.lowest_free_mb, self.total_mb = free_and_total_mb()
        self._stop = threading.Event()
        self._writing = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True, name="EveningRecorder")

    def __enter__(self) -> Recorder:
        """Start recording.

        Returns
        -------
        recorder : `Recorder`
            This one.
        """
        self._thread.start()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        """Stop, write the last records and say the peaks."""
        self._stop.set()
        self._thread.join(timeout=60.0)
        self.sample()
        peaks = ", ".join(f"{part} {self.peak[part]:.0f}" for part in self.peak)
        least = f"{self.lowest_free_mb:.0f} of {self.total_mb:.0f}"
        print(f"Most memory held, in MB: {peaks}. Least free: {least}.", flush=True)

    def sample(self) -> None:
        """Look at the memory once and write ``memory.json``."""
        held = memory_of_parts(os.getpid(), self.app_group)
        free, _total = free_and_total_mb()
        with self._writing:
            for part, megabytes in (*held.items(), ("together", sum(held.values()))):
                self.peak[part] = max(self.peak[part], megabytes)
            self.lowest_free_mb = min(self.lowest_free_mb, free)
            _write(
                self.folder / "memory.json",
                {
                    "written": datetime.now(UTC).isoformat(),
                    "most held, MB": {part: round(value) for part, value in self.peak.items()},
                    "held now, MB": {part: round(value) for part, value in held.items()},
                    "least free, MB": round(self.lowest_free_mb),
                    "computer, MB": round(self.total_mb),
                },
            )

    def write_state(self) -> None:
        """Read the screens once and write ``screen_state.json``."""
        app = self.app
        if app is None:
            return
        state = {"written": datetime.now(UTC).isoformat(), **screen_state(app, self.targets)}
        with self._writing:
            _write(self.folder / "screen_state.json", state)

    def _run(self) -> None:
        """Sample until stopped."""
        looks = 0
        while not self._stop.wait(SAMPLE_S):
            self.sample()
            looks += 1
            if looks % STATE_EVERY == 0:
                self.write_state()
