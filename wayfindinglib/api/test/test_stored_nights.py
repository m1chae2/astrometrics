"""Purpose: Tests that a finished night's results are stored and read back.

Description: Records made-up nights in a temporary library, reads
`observatory.performance` with one `Observatory`, and reads it again with a
second one that shares nothing with it but the files, as another program does.
Checks that the second one gives the same values without the work, that a
change of any input replaces what is stored, and that a program that may not
write still gets the answer and claims nothing.
"""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import filelock
import pytest

from astrometricslib.arguments import observing_night_id
from astrometricslib.foundation.storage import process_locks
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.capture_night_helpers import (
    Library,
    add_frames,
    record_ekos_captures,
    record_good_history,
)
from wayfindinglib.api.test.guiding_night_helpers import FIRST_NIGHT, record_guiding_night
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.session.ekos_session import EkosAutofocusRun, EkosSessionContext
from wayfindinglib.observatory.control import remote_sync
from wayfindinglib.observatory.performance.nights import (
    night_analysis,
    performance_records,
    stored_results,
)

HISTORY_NIGHTS = 7
"""How many finished nights the tests record."""

OLD_POINTING_ROW = (
    '{"sampleCount": 12, "rawRmsArcsec": 41.2, "residualRmsArcsec": 2.1, "improvementPct": 94.9, '
    '"ihArcsec": -12.5, "idArcsec": 0.0, "meArcsec": 60.0, "maArcsec": 0.0, "chArcsec": 0.0, '
    '"tfArcsec": 0.0, "totalPolarErrorArcsec": 60.0, "confidence": "high", "message": "Model fitted."}'
)
"""A ``pointing`` row as a version with a pointing model stored it."""


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Set the time to an evening with nothing recorded, after the history.

    Returns
    -------
    now : `list` [`float`]
        The time as its one item. A test may change it.
    """
    now = [FIRST_NIGHT + (HISTORY_NIGHTS + 1) * 86400.0]
    monkeypatch.setattr(performance_records.time, "time", lambda: now[0])
    return now


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """List the nights whose guiding or captures are worked out.

    Returns
    -------
    built : `list` [`str`]
        Grows by one name for each piece of work. A test may empty it.
    """
    nights: list[str] = []

    def counted(name: str) -> Callable[..., Any]:
        """Wrap one analysis so that it names its night.

        Returns
        -------
        analyze : `~collections.abc.Callable`
            The analysis.
        """
        real = getattr(night_analysis, name)

        def analyze(context: Any, night: str, *arguments: Any, **values: Any) -> Any:
            """Remember the night, then analyze it.

            Returns
            -------
            analysis : `object`
                What the analysis gives.
            """
            nights.append(night)
            return real(context, night, *arguments, **values)

        return analyze

    for name in ("guiding_night_analysis", "capture_night_analysis", "night_guide_limits"):
        monkeypatch.setattr(night_analysis, name, counted(name))
    return nights


@pytest.fixture
def history(observatory: Observatory, library: Library) -> Observatory:
    """Record ordinary nights, with plate solves and an autofocus run.

    Returns
    -------
    observatory : `Observatory`
        The one that recorded them, so it holds the library claim.
    """
    record_good_history(observatory, library, nights=HISTORY_NIGHTS)
    for day in range(HISTORY_NIGHTS):
        for minute in range(12):
            _record_solve(observatory, day, minute)
    # A solve that failed has no position and no error.
    _record_solve(observatory, 2, 30, ra=None, dec=None, delta_ra_arcsec=None, status="failed")
    start = FIRST_NIGHT + 3 * 86400.0
    observatory._context.butler.put(
        EkosSessionContext(
            id="focus",
            session_id=observing_night_id(start),
            started_at=start,
            ended_at=start + 7200.0,
            autofocus_runs=[EkosAutofocusRun(timestamp=start + 60.0, succeeded=True)],
        ),
        "ekos_session_context",
        {"id": "focus"},
    )
    return observatory


def _record_solve(observatory: Observatory, day: int, minute: int, **values: Any) -> None:
    """Store a plate solve of one frame, unless told with uneven offsets."""
    observatory._context.records.record_alignment_attempt({
        "status": "aligned",
        "timestamp": FIRST_NIGHT + day * 86400.0 + 60.0 * minute + 1.0 / 3.0,
        "target_name": "M 81" if minute % 2 else "NGC 188",
        "ra": 148.9 - 11.0 * minute,
        "dec": 69.1 - 4.3 * minute,
        "delta_ra_arcsec": 100.0 / (minute + 3.0),
        "delta_dec_arcsec": -70.0 / (minute + 7.0),
        "source_frame": f"{day}_{minute}.fits",
        "force_record": True,
        **values,
    })


def _another_program(observatory: Observatory) -> Observatory:
    """Open the same library again, with nothing kept in memory.

    Returns
    -------
    observatory : `Observatory`
        A new one with the same settings and files.
    """
    config = observatory._context.config
    return Observatory(config=config, butler=DiskButler(app_config=config))


def _everything(observatory: Observatory) -> dict[str, Any]:
    """Read all that rests on the finished nights, as plain values.

    ``repr`` gives every digit of a number and shows NaN, so two equal texts
    are two equal results, field by field.

    Returns
    -------
    values : `dict` [`str`, `Any`]
        Each night, the equipment's limits and each night's guide samples.
    """
    context = observatory._context
    nights = performance_records._read_nights(context)
    return {
        "nights": {night.night: repr(night) for night in observatory.performance.query()},
        "limits": repr(observatory.performance.get_limits()),
        "samples": {
            night: [
                repr(value.tolist() if hasattr(value, "tolist") else value)
                for value in vars(performance_records._guiding_record(context, nights, night)).values()
            ]
            for night in nights.names()
        },
    }


def _stored(observatory: Observatory) -> dict[tuple[str, str], str]:
    """Read the fingerprints of everything that is stored.

    Returns
    -------
    inputs : `dict`
        The fingerprint of each part and night.
    """
    path = observatory._context.butler.library_path / "wayfinding.db"
    connection = sqlite3.connect(path)
    try:
        return {(row[0], row[1]): row[2] for row in connection.execute("SELECT * FROM night_results")}
    except sqlite3.OperationalError:
        return {}
    finally:
        connection.close()


def _forget(observatory: Observatory) -> None:
    """Delete everything that is stored for the nights."""
    connection = sqlite3.connect(observatory._context.butler.library_path / "wayfinding.db")
    connection.execute("DELETE FROM night_results")
    connection.commit()
    connection.close()


def test_another_program_reads_the_same_values_without_the_work(
    history: Observatory, built: list[str]
) -> None:
    """Every field of every night, the limits and the samples are equal."""
    worked_out = _everything(history)
    assert len(set(built)) == HISTORY_NIGHTS
    assert "guiding_rms_arcsec=0.99" in worked_out["nights"][observing_night_id(FIRST_NIGHT)]
    assert "Alignment(" in worked_out["nights"][observing_night_id(FIRST_NIGHT)]
    built.clear()

    assert _everything(_another_program(history)) == worked_out
    assert built == []


def test_a_night_with_a_stored_pointing_model_is_still_read(history: Observatory, built: list[str]) -> None:
    """A row an older version stored is left alone, and the night reads."""
    worked_out = _everything(history)
    night = observing_night_id(FIRST_NIGHT)
    connection = sqlite3.connect(history._context.butler.library_path / "wayfinding.db")
    connection.execute(
        "INSERT INTO night_results (part, night, inputs, result) VALUES ('pointing', ?, 'old', ?)",
        (night, OLD_POINTING_ROW),
    )
    connection.commit()
    connection.close()
    built.clear()

    assert _everything(_another_program(history)) == worked_out
    assert built == []
    assert _stored(history)["pointing", night] == "old"


def test_the_parts_of_every_finished_night_are_stored(history: Observatory) -> None:
    """The guiding, alignments, captures and limits have a row."""
    _everything(history)

    stored = _stored(history)
    for day in range(HISTORY_NIGHTS):
        night = observing_night_id(FIRST_NIGHT + day * 86400.0)
        parts = {part for part, of in stored if of == night}
        assert parts >= {"guiding", "alignments", "capture", "guide_limits"}


@pytest.mark.parametrize(
    "change",
    ["settings", "analysis setting", "new night", "earlier night", "frame", "method", "site profile"],
)
def test_a_changed_input_replaces_every_stored_result(
    history: Observatory,
    library: Library,
    built: list[str],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """The limits rest on all finished nights, so all are worked out again."""
    history.performance.query()
    before = _stored(history)
    built.clear()
    if change == "settings":
        history._context.config.update_config({"Observatory.Telescope.Short": {"focal_ratio": "4.9"}})
    elif change == "analysis setting":
        history._context.config.update_config({
            "Wayfinding.Planning": {"session_window_margin_seconds": "900"}
        })
    elif change == "new night":
        record_guiding_night(history, HISTORY_NIGHTS)
    elif change == "earlier night":
        record_guiding_night(history, 0, sigma=3.0)
    elif change == "frame":
        add_frames(library, 1, count=1, path="/frames/one_more.fits")
    elif change == "method":
        monkeypatch.setattr(stored_results, "NIGHT_RESULTS_VERSION", stored_results.NIGHT_RESULTS_VERSION + 1)
    else:
        connection = sqlite3.connect(history._context.butler.library_path / "wayfinding.db")
        connection.execute(
            "INSERT INTO data_versions VALUES ('site_profiles', 9) "
            "ON CONFLICT(kind) DO UPDATE SET version = 9"
        )
        connection.commit()
        connection.close()

    other = _another_program(history)
    other.performance.query()

    after = _stored(other)
    assert {night for _, night in before} <= set(built)
    assert before.keys() <= after.keys()
    assert not {key for key in before if before[key] == after[key]}


def test_a_frame_solved_again_replaces_its_alignment(history: Observatory) -> None:
    """The row of the solve stays; its new values are still seen."""
    night = observing_night_id(FIRST_NIGHT)
    before = history.performance.get(night)
    _record_solve(history, 0, 0, delta_ra_arcsec=500.0)

    for after in (history.performance.get(night), _another_program(history).performance.get(night)):
        assert after.pointing_error_arcsec > before.pointing_error_arcsec
        assert max(solve.delta_ra_arcsec for item in after.alignments for solve in item.attempts) > 499.0


def test_the_night_in_progress_is_not_stored(history: Observatory, clock: list[float]) -> None:
    """Nothing is stored while it runs, because the limits hold some of it."""
    tonight = record_guiding_night(history, HISTORY_NIGHTS)
    clock[0] = FIRST_NIGHT + HISTORY_NIGHTS * 86400.0 + 7200.0

    assert history.performance.query().items[0].night == tonight
    performance_records.store_finished_nights(history._context)
    assert _stored(history) == {}

    clock[0] += 86400.0
    performance_records.store_finished_nights(history._context)
    assert tonight in {night for _, night in _stored(history)}


@pytest.mark.parametrize("held", [True, False])
def test_a_program_that_does_not_write_the_library_stores_nothing(
    history: Observatory,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    held: bool,
) -> None:
    """It gets the right answer, whether or not another program writes."""
    # The science library's own database is made by its first write.
    history._context.astrometrics.targets.create("Jupiter")
    expected = _everything(history)
    _forget(history)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("another_cache")))
    claim = filelock.FileLock(process_locks._library_claim_path(), timeout=0)
    if held:
        claim.acquire()
    try:
        assert _everything(_another_program(history)) == expected
        assert process_locks._library_claim_path() not in process_locks._library_claims
        assert _stored(history) == {}
    finally:
        claim.release()


def test_a_library_that_cannot_be_written_still_answers(
    history: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk or a read-only file only means that nothing is stored."""
    expected = {night.night: night.guiding_rms_arcsec for night in history.performance.query()}
    _forget(history)
    other = _another_program(history)

    def refuse(for_write: bool = True) -> sqlite3.Connection:
        """Open for reading only.

        Returns
        -------
        connection : `sqlite3.Connection`
            The connection.

        Raises
        ------
        sqlite3.OperationalError
            For a write.
        """
        if for_write:
            raise sqlite3.OperationalError("attempt to write a readonly database")
        return real(for_write=False)

    real = other._context.records._connect
    monkeypatch.setattr(other._context.records, "_connect", refuse)

    assert {night.night: night.guiding_rms_arcsec for night in other.performance.query()} == expected
    assert _stored(other) == {}


def test_a_log_read_again_changes_nothing(history: Observatory) -> None:
    """Every sync reads every log again; the same data is not written again."""
    history.performance.query()
    context = history._context
    counters = context.records.data_versions(performance_records.NIGHT_SOURCE_TABLES)
    record = context.butler.get_all("ekos_session_context")[0]

    record_guiding_night(history, 0)
    context.save_ekos_session_context(record.model_copy(deep=True))
    changed = context.records.data_versions(performance_records.NIGHT_SOURCE_TABLES)

    # The helper writes its session record straight to the butler.
    assert {name for name in counters if counters[name] != changed[name]} == {"ekos_session_contexts"}
    assert changed["ekos_session_contexts"] == counters["ekos_session_contexts"] + 1


def test_the_log_sync_stores_the_finished_nights(
    history: Observatory, built: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the sync the first read has nothing to work out."""
    monkeypatch.setattr(remote_sync.tasks, "sync_remote_logs", lambda context, dry_run: {"dry_run": dry_run})
    remote_sync.download_logs(history._context, dry_run=True)
    assert built == []

    remote_sync.download_logs(history._context)
    assert len(set(built)) == HISTORY_NIGHTS
    built.clear()
    _everything(_another_program(history))
    assert built == []


def test_a_sync_succeeds_when_the_results_cannot_be_worked_out(
    history: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The logs are stored already, so the failure is only logged."""
    monkeypatch.setattr(remote_sync.tasks, "sync_remote_logs", lambda context, dry_run: {"dry_run": dry_run})

    def fail(context: Any) -> None:
        """Fail as a locked database does.

        Raises
        ------
        sqlite3.OperationalError
            Always.
        """
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(performance_records, "store_finished_nights", fail)
    assert remote_sync.download_logs(history._context).dry_run is False


def test_a_night_with_captures_only_is_stored_too(observatory: Observatory, library: Library) -> None:
    """A part that has no answer is stored as such, not worked out again."""
    record_ekos_captures(observatory, 0, 0)
    first = observatory.performance.query().items

    assert repr(_another_program(observatory).performance.query().items) == repr(first)
    assert ("pointing", first[0].night) not in _stored(observatory)


def test_the_claim_file_is_the_science_librarys(tmp_path: Path) -> None:
    """The store looks at the file that a writing program really holds."""
    from astrometricslib.drivers import locks_directory
    from wayfindinglib.drivers.control_record_store import _LIBRARY_CLAIM_FILE

    assert process_locks._library_claim_path() == str(Path(locks_directory()) / _LIBRARY_CLAIM_FILE)
