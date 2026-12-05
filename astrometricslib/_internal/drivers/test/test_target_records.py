"""Purpose: Regression tests for target_catalog recording semantics.

Description: Covers the data-integrity bug where get_targets(target_id)
silently reloaded and replaced the whole in-memory target cache on every
call -- orphaning mutations made to previously fetched targets -- and
where save_targets() blindly overwrote the entire target_catalog with
whatever a single process's stale in-memory snapshot held, clobbering
concurrent edits made by other processes to targets it never touched.
"""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import matplotlib
import pytest
from pytest_mock import MockerFixture

from astrometricslib import Astrometrics, Target
from astrometricslib._internal.drivers import local_database
from astrometricslib._internal.testing import read_saved_target
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.target import FrameRecord, StackConfigurationResult


def _make_isolated_config(tmp_path: Path) -> AppConfiguration:
    """Build an AppConfiguration pointed at a fresh, empty tmp_path library.

    Returns
    -------
    AppConfiguration
        A configuration pointed at a fresh, empty library under tmp_path.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    frames_path = library_path / "frames"
    frames_path.mkdir(parents=True)

    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    return config


def test_sequential_fetch_mutate_save_persists_both_targets(tmp_path: Path) -> None:
    """Fetching target A then target B no longer orphans A's in-memory edit.

    Reproduces the reported mechanism: within a single Astrometrics
    instance, get_targets('A') followed by get_targets('B') used to
    silently reload and replace api._targets on the second call, dropping
    any mutation already made to A. Both edits must now survive a save.
    """
    config = _make_isolated_config(tmp_path)

    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    local_database.save_target(app_config=config, target=Target(id="Target Beta"))

    astrometrics = Astrometrics(config=config)

    target_a = astrometrics.targets.get("Target Alpha")
    target_a.common_name = "Alpha Mutated"

    target_b = astrometrics.targets.get("Target Beta")
    target_b.common_name = "Beta Mutated"

    astrometrics.targets._save()

    reloaded = Astrometrics(config=config)
    reloaded_a = reloaded.targets.get("Target Alpha")
    reloaded_b = reloaded.targets.get("Target Beta")

    assert reloaded_a.common_name == "Alpha Mutated"
    assert reloaded_b.common_name == "Beta Mutated"


def test_get_target_by_id_does_not_reload_catalog_on_cache_hit(tmp_path: Path, mocker: MockerFixture) -> None:
    """Repeated by-id lookups of already-cached targets skip the disk read."""
    from astrometricslib._internal.drivers.catalog_access import CatalogAccess

    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    local_database.save_target(app_config=config, target=Target(id="Target Beta"))

    spy = mocker.spy(CatalogAccess, "get")
    astrometrics = Astrometrics(config=config)
    calls_after_construction = spy.call_count

    astrometrics.targets.get("Target Alpha")
    astrometrics.targets.get("Target Beta")
    astrometrics.targets.get("Target Alpha")

    assert spy.call_count == calls_after_construction


def test_get_target_by_id_discovers_new_disk_record_without_dropping_cache(tmp_path: Path) -> None:
    """A cache-miss lookup pulls in new records without dropping cache.

    If target_id isn't resident yet, get_target() must still find it by
    reading from disk -- but additively, not by replacing api._targets,
    so an unsaved edit to an already-cached target survives the lookup.
    """
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))

    astrometrics = Astrometrics(config=config)
    target_a = astrometrics.targets.get("Target Alpha")
    target_a.common_name = "Alpha Mutated"

    # Created by a hypothetical concurrent process/write, not yet known to
    # this high-level interface.
    local_database.save_target(app_config=config, target=Target(id="Target Gamma"))

    target_gamma = astrometrics.targets.get("Target Gamma")
    assert target_gamma is not None

    # The earlier, unsaved mutation to Target Alpha must still be intact
    # in-memory.
    still_cached_a = astrometrics.targets.get("Target Alpha")
    assert still_cached_a is target_a
    assert still_cached_a.common_name == "Alpha Mutated"


def test_save_targets_does_not_clobber_untouched_targets_concurrent_edit(tmp_path: Path) -> None:
    """save_targets() only merges in targets this process actually touched.

    Simulates a concurrent process editing "Target Charlie" on disk after
    this process's astrometrics already holds a stale in-memory copy of
    it. This process never fetches Charlie, so its save must leave the
    concurrent edit intact rather than overwriting it with the stale
    snapshot.
    """
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    local_database.save_target(app_config=config, target=Target(id="Target Charlie", common_name="original"))

    astrometrics = Astrometrics(config=config)

    target_a = astrometrics.targets.get("Target Alpha")
    target_a.common_name = "Alpha Mutated"

    # A concurrent process updates Charlie directly on disk; this
    # high-level interface's in-memory copy of Charlie (loaded at
    # construction) is now stale.
    local_database.save_target(
        app_config=config, target=Target(id="Target Charlie", common_name="changed by other process")
    )

    astrometrics.targets._save()

    reloaded = Astrometrics(config=config)
    assert reloaded.targets.get("Target Alpha").common_name == "Alpha Mutated"
    assert reloaded.targets.get("Target Charlie").common_name == "changed by other process"


_SUBPROCESS_WORKER = textwrap.dedent(
    """
    import sys
    import time

    from astrometricslib import Astrometrics

    role, target_id, new_value, sentinel_dir = sys.argv[1:5]

    astrometrics = Astrometrics()
    target = astrometrics.targets.get(target_id)
    target.common_name = new_value

    if role == "slow":
        open(sentinel_dir + "/slow_loaded", "w").close()
        deadline = time.time() + 60
        while not __import__("os").path.exists(sentinel_dir + "/fast_done"):
            if time.time() > deadline:
                raise TimeoutError("timed out waiting for fast worker")
            time.sleep(0.05)
        astrometrics.targets._save()
        open(sentinel_dir + "/slow_done", "w").close()
    else:
        deadline = time.time() + 60
        while not __import__("os").path.exists(sentinel_dir + "/slow_loaded"):
            if time.time() > deadline:
                raise TimeoutError("timed out waiting for slow worker to load")
            time.sleep(0.05)
        astrometrics.targets._save()
        open(sentinel_dir + "/fast_done", "w").close()
    """
)


@pytest.mark.slow
def test_concurrent_processes_do_not_clobber_each_others_target_edits(tmp_path: Path) -> None:
    """Two overlapping processes editing different targets don't race.

    "slow" constructs its astrometrics (snapshotting the whole catalog) and
    fetches/mutates Target Alpha, then waits for "fast" to fetch, mutate,
    and save Target Beta before saving its own edit. Under the old
    replace-on-save behavior, slow's save would push its stale
    pre-fast-edit snapshot of Target Beta and silently wipe out fast's
    change. Under merge-on-save, slow only pushes what it touched
    (Target Alpha), so fast's edit to Target Beta survives.

    Raises
    ------
    RuntimeError
        If the slow worker subprocess exits before reaching its
        rendezvous point.
    TimeoutError
        If the slow worker subprocess never reaches its rendezvous
        point within the deadline.
    """
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    local_database.save_target(app_config=config, target=Target(id="Target Beta"))

    config_path = tmp_path / "astrometrics.config.toml"
    library_path = tmp_path / "library"
    config_path.write_text(f"[\"Image Library\"]\npath = '{library_path}'\n")

    worker_script = tmp_path / "_concurrent_save_worker.py"
    worker_script.write_text(_SUBPROCESS_WORKER)

    sentinel_dir = tmp_path / "sentinels"
    sentinel_dir.mkdir()

    repo_root = Path(__file__).resolve().parents[4]

    env = dict(os.environ)
    env["ASTROMETRICS_CONFIG_PATH"] = str(config_path)
    env["ASTROMETRICS_TESTING"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(repo_root), env.get("PYTHONPATH")]))
    # Share this process's Matplotlib folder, which already holds the font
    # cache. Without it each child builds the cache from scratch, which is
    # slow when other tests are running at the same time. A folder under
    # tmp_path would be empty, so every child would pay that cost again.
    env["MPLCONFIGDIR"] = matplotlib.get_configdir()
    # The race is set up by marker files, not by timing, so these limits only
    # catch a hung worker. They are generous because starting Python and
    # importing the library takes much longer when tests run in parallel.
    worker_timeout_seconds = 60

    slow_proc = subprocess.Popen(
        [sys.executable, str(worker_script), "slow", "Target Alpha", "Alpha Mutated", str(sentinel_dir)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    # Give the slow worker a head start so it snapshots the catalog before
    # the fast worker's edit lands, deterministically reproducing the race
    # window rather than relying on OS scheduling luck.
    deadline = time.time() + worker_timeout_seconds
    while not (sentinel_dir / "slow_loaded").exists():
        if slow_proc.poll() is not None:
            out, err = slow_proc.communicate()
            raise RuntimeError(f"slow worker exited early:\nSTDOUT:\n{out}\nSTDERR:\n{err}")
        if time.time() > deadline:
            slow_proc.kill()
            out, err = slow_proc.communicate()
            raise TimeoutError(
                f"slow worker never reached its rendezvous point:\nSTDOUT:\n{out}\nSTDERR:\n{err}"
            )
        time.sleep(0.05)

    fast_proc = subprocess.Popen(
        [sys.executable, str(worker_script), "fast", "Target Beta", "Beta Mutated", str(sentinel_dir)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    fast_out, fast_err = fast_proc.communicate(timeout=worker_timeout_seconds)
    slow_out, slow_err = slow_proc.communicate(timeout=worker_timeout_seconds)

    assert fast_proc.returncode == 0, f"fast worker failed:\nSTDOUT:\n{fast_out}\nSTDERR:\n{fast_err}"
    assert slow_proc.returncode == 0, f"slow worker failed:\nSTDOUT:\n{slow_out}\nSTDERR:\n{slow_err}"

    reloaded = Astrometrics(config=config)
    assert reloaded.targets.get("Target Alpha").common_name == "Alpha Mutated"
    assert reloaded.targets.get("Target Beta").common_name == "Beta Mutated"


def test_a_listing_during_a_long_edit_does_not_orphan_the_edit(tmp_path: Path) -> None:
    """The stack a job records survives a target list read while it runs.

    Reproduces how the NGC 7331 stack of 2026-10-04 was lost. The backend gave
    the stacking stage its target with `get`. While the stack ran, something
    listed the targets (the viewer does, and so does ingestion). `list` swapped
    freshly read objects into the catalog, so the stage went on editing an
    object the catalog no longer held. The save at the end wrote the new
    objects, which knew nothing about the stack: the library kept the old
    stack's path.
    """
    config = _make_isolated_config(tmp_path)
    old_stack = "/stacks/lights/Stacked Target/Stacked_Target_Stacked.fits"
    new_stack = "/stacks/lights/Stacked Target/Stacked_Target_L_Stacked.fits"
    target = Target(id="Stacked Target")
    target.stacks.append(StackConfigurationResult(configuration_key="main", stacked_image=old_stack))
    local_database.save_target(app_config=config, target=target)

    astrometrics = Astrometrics(config=config)
    # What the service hands the stacking stage.
    stage_target = astrometrics.targets.get("Stacked Target")
    stage_target.stacks.append(
        StackConfigurationResult(configuration_key="main", filter="L", stacked_image=new_stack)
    )

    # The viewer asks for the target list while the stack is still running.
    astrometrics.targets.query(include_empty=True)

    # The stage finishes, then the service saves.
    astrometrics.targets._save()

    saved = Astrometrics(config=config).targets.get("Stacked Target")
    assert [stack.stacked_image for stack in saved.stacks] == [old_stack, new_stack]


def test_a_listing_does_not_make_a_later_save_overwrite_other_targets(tmp_path: Path) -> None:
    """Reading the target list must not turn every target into one to save.

    A process lists the targets and edits only "Target Alpha". Another process
    changes "Target Charlie" on disk. The first process's save should leave
    Charlie's edit alone, as it does when the process never listed the
    targets (see the untouched-targets test above).
    """
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    local_database.save_target(app_config=config, target=Target(id="Target Charlie", common_name="original"))

    astrometrics = Astrometrics(config=config)
    astrometrics.targets.query(include_empty=True)
    astrometrics.targets.get("Target Alpha").common_name = "Alpha Mutated"

    # Another process updates Charlie on disk after the listing.
    local_database.save_target(
        app_config=config, target=Target(id="Target Charlie", common_name="changed by other process")
    )

    astrometrics.targets._save()

    reloaded = Astrometrics(config=config)
    assert reloaded.targets.get("Target Alpha").common_name == "Alpha Mutated"
    assert reloaded.targets.get("Target Charlie").common_name == "changed by other process"


def test_a_target_fetched_before_a_listing_is_still_the_one_the_catalog_holds(tmp_path: Path) -> None:
    """A long job that edits its target only at the end still saves the edit.

    The stacking stage gets its target and edits it minutes later. A listing
    in between must not swap that object out, even though the stage has not
    changed anything yet.
    """
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Stacked Target"))
    astrometrics = Astrometrics(config=config)
    stage_target = astrometrics.targets.get("Stacked Target")

    listed = astrometrics.targets.query(include_empty=True).items

    assert listed[0] is stage_target
    stage_target.stacks.append(
        StackConfigurationResult(
            configuration_key="main", stacked_image="/stacks/Stacked_Target_L_Stacked.fits"
        )
    )
    astrometrics.targets._save()
    saved = Astrometrics(config=config).targets.get("Stacked Target")
    assert [stack.stacked_image for stack in saved.stacks] == ["/stacks/Stacked_Target_L_Stacked.fits"]


def test_a_listing_refreshes_an_unedited_target_with_what_another_process_saved(tmp_path: Path) -> None:
    """An unedited target still picks up other programs' changes."""
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha", common_name="original"))
    astrometrics = Astrometrics(config=config)
    held = astrometrics.targets.get("Target Alpha")

    local_database.save_target(
        app_config=config, target=Target(id="Target Alpha", common_name="changed by other process")
    )
    listed = astrometrics.targets.query(include_empty=True).items

    assert listed[0] is held
    assert held.common_name == "changed by other process"


def _save_target_with_frames(config: AppConfiguration, paths: list[str]) -> None:
    """Store a target named "Framed Target" that holds one frame per path.

    Parameters
    ----------
    config : `AppConfiguration`
        The configuration that locates the test library.
    paths : `list` [`str`]
        The frame file paths to store, in order.
    """
    local_database.save_target(
        app_config=config, target=Target(id="Framed Target", frames=[FrameRecord(path=p) for p in paths])
    )


def test_a_listing_keeps_the_frame_objects_a_job_holds(tmp_path: Path) -> None:
    """A stamp put on a held frame after a listing still reaches storage.

    A stacking job holds frame objects and stamps them as it measures. If a
    listing swapped in new frame objects, the stamps would land on detached
    frames and the save would write nothing new.
    """
    config = _make_isolated_config(tmp_path)
    _save_target_with_frames(config, ["/frames/a.fits", "/frames/b.fits"])
    astrometrics = Astrometrics(config=config)
    held_frame = astrometrics.targets.get("Framed Target").frames[0]

    astrometrics.targets.query(include_empty=True)

    assert astrometrics.targets.get("Framed Target").frames[0] is held_frame
    held_frame.quality_measured_file_size = 123
    astrometrics.targets._save()
    stored = Astrometrics(config=config).targets.get("Framed Target")
    assert stored.frames[0].quality_measured_file_size == 123


def test_a_listing_refreshes_held_frames_adds_new_ones_and_drops_gone_ones(tmp_path: Path) -> None:
    """Frames follow the stored list, keeping held objects."""
    config = _make_isolated_config(tmp_path)
    _save_target_with_frames(config, ["/frames/a.fits", "/frames/b.fits"])
    astrometrics = Astrometrics(config=config)
    held_a, held_b = astrometrics.targets.get("Framed Target").frames

    other = Target(
        id="Framed Target",
        frames=[
            FrameRecord(path="/frames/c.fits"),
            FrameRecord(path="/frames/b.fits", camera="Changed Camera"),
        ],
    )
    local_database.save_target(app_config=config, target=other)
    astrometrics.targets.query(include_empty=True)

    frames = astrometrics.targets.get("Framed Target").frames
    assert [frame.path for frame in frames] == ["/frames/c.fits", "/frames/b.fits"]
    assert frames[1] is held_b
    assert held_b.camera == "Changed Camera"
    assert held_a not in frames


def test_a_listing_keeps_a_target_that_has_unsaved_edits(tmp_path: Path) -> None:
    """A target edited in this process is not overwritten by a listing."""
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha", common_name="original"))
    astrometrics = Astrometrics(config=config)
    held = astrometrics.targets.get("Target Alpha")
    held.common_name = "edited here"

    local_database.save_target(
        app_config=config, target=Target(id="Target Alpha", common_name="changed by other process")
    )
    astrometrics.targets.query(include_empty=True)

    assert held.common_name == "edited here"
    astrometrics.targets._save()
    assert Astrometrics(config=config).targets.get("Target Alpha").common_name == "edited here"


def test_scripts_that_edit_listed_targets_save_them_with_update(tmp_path: Path) -> None:
    """A listed target is saved by ``update``; a listing writes nothing."""
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    local_database.save_target(app_config=config, target=Target(id="Target Beta"))
    astrometrics = Astrometrics(config=config)

    for target in astrometrics.targets.query(include_empty=True):
        astrometrics.targets.update(target, common_name=f"{target.id} edited")

    reloaded = Astrometrics(config=config)
    assert reloaded.targets.get("Target Alpha").common_name == "Target Alpha edited"
    assert reloaded.targets.get("Target Beta").common_name == "Target Beta edited"


def test_read_saved_returns_what_is_stored_not_what_is_in_memory(tmp_path: Path) -> None:
    """The read-back shows storage, not memory."""
    config = _make_isolated_config(tmp_path)
    local_database.save_target(app_config=config, target=Target(id="Target Alpha"))
    astrometrics = Astrometrics(config=config)
    target = astrometrics.targets.get("Target Alpha")
    target.stacks.append(
        StackConfigurationResult(configuration_key="main", stacked_image="/stacks/Alpha_L_Stacked.fits")
    )

    assert read_saved_target(astrometrics, "Target Alpha").stacks == []
    astrometrics.targets._save()
    saved_stacks = read_saved_target(astrometrics, "Target Alpha").stacks
    assert [stack.stacked_image for stack in saved_stacks] == ["/stacks/Alpha_L_Stacked.fits"]
    assert read_saved_target(astrometrics, "No Such Target") is None
