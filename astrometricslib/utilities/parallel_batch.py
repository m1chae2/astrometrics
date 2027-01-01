"""Purpose: Generic parallel batch-processing engine.

Description: Workload-agnostic ProcessPoolExecutor-based runner. Handles
worker process niceness, per-item stdout buffering so concurrent items
never interleave console output, and BrokenProcessPool recovery. Has no
knowledge of what any particular worker function actually does, so any
future heavy per-item pipeline can reuse it directly rather than
re-deriving this machinery.

Worker processes are always started with the "spawn" method, never
"fork". A forked child inherits whatever native/Rust extension state
(thread pools, allocator locks, TLS runtimes) the parent process had
already initialized -- e.g. from an earlier network call -- and that
state does not reliably survive being forked into several worker
processes at once. This was the root cause of a real crash: reprocessing
three targets with the outer worker pool spawned via "fork" caused two
workers to abort immediately with pyo3 panics ("PyObject pointer is
null", "memory allocation ... failed") before doing any real work, and
all three targets came back as an unlabelled "Unknown failure" with zero
useful diagnostics. "spawn" re-imports everything fresh in each child,
avoiding this whole class of crash, at the cost of slower worker
startup. On top of that, if a worker still crashes the process outright
(a segfault or native abort, not a catchable Python exception) while
running with more than one concurrent worker, the pool is rebuilt with
concurrency forced down to a single worker for the retry -- ruling out a
concurrency-triggered crash before spending the run's other pool-restart
attempts on it.
"""

import contextlib
import importlib
import io
import logging
import multiprocessing
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from typing import Any

import psutil

from astrometricslib.foundation.jobs import JOB_LOG_PACKAGES
from astrometricslib.foundation.logging import configure_logging, get_job_log_router, log_context
from astrometricslib.foundation.parameter_context import bind_equipment_key, current_equipment_key
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
from astrometricslib.foundation.system import lower_process_priority

logger = logging.getLogger(__name__)


@dataclass
class BatchRunSummary:
    """Aggregated outcome of a run_parallel_batch() call.

    `skipped` holds items a worker reported as having no work to do, kept
    apart from `succeeded` so a run's headline counts describe work that
    actually happened rather than counting no-ops as successes.
    """

    succeeded: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    results: dict[str, Any] = field(default_factory=dict)
    # Facts about the run as a whole that are not tied to one item.
    notes: dict[str, Any] = field(default_factory=dict)


def _initialize_worker_process(
    niceness: int = 10,
    max_memory_mb: int = 20480,
    equipment_key: tuple[str | None, str | None, float | None, str | None] | None = None,
    preload_modules: tuple[str, ...] = (),
) -> None:
    """Initialize a worker process with priority and memory limits.

    Runs once per worker process at pool startup, and sets up the worker's
    logging, since the worker is a program of its own. Lowers scheduling
    priority (`lower_process_priority`: ``os.nice`` on Linux, the "below
    normal" class on Windows) and applies a maximum virtual memory ceiling
    via POSIX `setrlimit(RLIMIT_AS)` where supported (Linux). Setting an
    explicit address-space limit ensures that if an individual worker
    encounters an explosive allocation or memory leak, Python raises a
    catchable `MemoryError` inside the worker instead of triggering the
    kernel Out-Of-Memory (OOM) killer and freezing the host operating
    system.

    The default used to be 3072 MB (3 GB), sized for several target workers
    running at once. A real production run showed that was too tight even
    for a single target: `RLIMIT_AS` bounds total *virtual* address space,
    not just resident memory, and numpy/scipy/astropy plus an external
    Siril process (which inherits this same limit) can reserve several
    gigabytes of address space well before a single real stacking run is
    memory-constrained in any way that should actually fail it -- that run
    died silently (no Python exception, no traceback) purely from hitting
    this ceiling while still loading calibration frames, before stacking
    even started. Now that `resolve_worker_counts` only ever runs one
    target's pipeline at a time (see its docstring), this ceiling no longer
    needs to be divided across concurrent workers, so it can afford to be a
    generous safety net against a genuine runaway leak rather than a
    routine limit real workloads bump into.

    Parameters
    ----------
    niceness : int, optional
        OS niceness level (default 10). 0 leaves priority unchanged.
    max_memory_mb : int, optional
        Maximum virtual memory in megabytes allowed for this process
        (default 20480 MB = 20 GB). Set to 0 or None to disable.
    equipment_key : `tuple` or `None`, optional
        The camera, optic, focal length and filter the parent run reads its
        parameters for (`current_equipment_key`). A spawned worker starts
        with no parameter context, so it would read the active setup's
        values, which can be another camera's. Binding the key here makes
        every item read the parent run's equipment values. `None` changes
        nothing.
    preload_modules : `tuple` [`str`], optional
        Modules to import now, while the worker starts, so its first item
        does not wait for them (see `WorkerPool`).
    """
    lower_process_priority(niceness)

    if max_memory_mb and max_memory_mb > 0:
        try:
            import resource

            if hasattr(resource, "RLIMIT_AS"):
                bytes_limit = int(max_memory_mb * 1024 * 1024)
                resource.setrlimit(resource.RLIMIT_AS, (bytes_limit, bytes_limit))
        except (ImportError, OSError, ValueError) as limit_err:
            logger.debug("Failed to set worker RLIMIT_AS memory limit: %s", limit_err)

    # A worker is a program of its own: under "spawn" it inherits none of
    # the parent's logging setup, so this initializer is its entry point.
    # Its records go only to the job log router, which hands each item's
    # records to that item's output buffer (see
    # `_run_worker_with_captured_output`).
    configure_logging("batch-worker", level=logging.INFO, log_dir="", console=False)
    bind_equipment_key(equipment_key)
    for module_name in preload_modules:
        importlib.import_module(module_name)


def _start_worker() -> None:
    """Do nothing; submitting it makes the pool start a worker process."""


class WorkerPool:
    """A pool of worker processes that several batches of one run share.

    `run_parallel_batch` starts a pool for each batch, and a spawned worker
    takes seconds to start (it imports the libraries again). A run with two
    batches, or with single-process work before its first batch, can start
    the pool early instead: every worker process is started at once and
    imports `preload_modules` while the run goes on, and each batch given
    the pool (``pool=``) uses those processes.

    A worker process is never recycled in a shared pool. When the pool's
    workers crash, a batch marks the pool broken and goes on with pools of
    its own, as it would without one.

    Parameters
    ----------
    max_workers : `int`
        How many worker processes to start.
    niceness : `int`, optional
        OS niceness of each worker (see `_initialize_worker_process`).
    max_worker_memory_mb : `int`, optional
        Maximum virtual memory of each worker, in MB.
    preload_modules : `tuple` [`str`], optional
        Modules each worker imports as it starts.

    Attributes
    ----------
    max_workers : `int`
        How many worker processes the pool has.
    equipment_key : `tuple` or `None`
        The equipment the workers were bound to (`current_equipment_key`
        when the pool started). A batch uses the pool only for the same
        equipment.
    is_broken : `bool`
        Whether a worker crashed, so the pool can take no more work.
    """

    def __init__(
        self,
        max_workers: int,
        niceness: int = 10,
        max_worker_memory_mb: int = 20480,
        preload_modules: tuple[str, ...] = (),
    ) -> None:
        """Start every worker process of the pool."""
        self.max_workers = max_workers
        self.equipment_key = current_equipment_key()
        self.is_broken = False
        self.executor = ProcessPoolExecutor(
            max_workers=max_workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_initialize_worker_process,
            initargs=(niceness, max_worker_memory_mb, self.equipment_key, tuple(preload_modules)),
        )
        # A process pool starts a worker only when work is submitted and no
        # worker is idle, so one empty task per worker starts them all now.
        for _ in range(max_workers):
            self.executor.submit(_start_worker)

    def can_serve_current_run(self) -> bool:
        """Say whether a batch started now may use this pool.

        Returns
        -------
        can_serve : `bool`
            `True` when no worker crashed and the run reads the same
            equipment the workers were bound to.
        """
        return not self.is_broken and self.equipment_key == current_equipment_key()

    def close(self) -> None:
        """Stop the worker processes without waiting for them."""
        self.executor.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> WorkerPool:
        """Give the pool, for use in a ``with`` block.

        Returns
        -------
        pool : `WorkerPool`
            This pool.
        """
        return self

    def __exit__(self, *exception_info: object) -> None:
        """Stop the worker processes at the end of the ``with`` block.

        Parameters
        ----------
        *exception_info : `object`
            The exception raised in the block, if any (not used).
        """
        self.close()


def _run_worker_with_captured_output(
    worker_function: Callable[..., dict], item_id: str, worker_arguments: tuple
) -> tuple[dict, str]:
    """Run worker_function for a single item, capturing its stdout.

    Executes inside a worker process. Buffering each item's output here,
    rather than writing straight to the terminal, is what lets the parent
    log each item's output as one contiguous block instead of
    interleaving lines from concurrently-running items.

    Log records are captured alongside stdout. The pool initializer sets up
    logging in each worker process, which a worker does not inherit from
    the parent, so that log records reach the job log router. Each item
    registers its output buffer with the router and runs inside a log
    context named after the item, so the router hands the item's records
    to its own buffer. No handler is attached to a shared logger, and
    no logger level is changed.

    Returns
    -------
    result : `tuple` [`dict`, `str`]
        The worker_function's returned dict, paired with the captured
        stdout and log output produced while it ran.
    """
    output_buffer = io.StringIO()
    log_handler = logging.StreamHandler(output_buffer)
    log_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    router = get_job_log_router()
    sink_key = router.register(f"batch-item:{item_id}", [log_handler], JOB_LOG_PACKAGES)
    try:
        with log_context(job_id=f"batch-item:{item_id}"), contextlib.redirect_stdout(output_buffer):
            result = worker_function(item_id, *worker_arguments)
    finally:
        # Always unregister: workers are reused across items, so a leftover
        # sink would keep writing this item's buffer for every later item
        # the same process handles.
        router.unregister(sink_key)

    return result, output_buffer.getvalue()


def _dispatch_pending_batch_items(
    unsubmitted_items: list[str],
    active_futures: dict[Any, str],
    executor: ProcessPoolExecutor,
    worker_function: Callable[..., dict],
    worker_arguments: tuple,
    max_workers: int,
    max_memory_percent_throttle: float,
) -> None:
    """Submit pending items respecting worker cap and memory throttle.

    Parameters
    ----------
    unsubmitted_items : `list[str]`
        Remaining items waiting to be submitted.
    active_futures : `dict`
        Mapping of active Future objects to their item ID.
    executor : `ProcessPoolExecutor`
        The process pool executor.
    worker_function : `Callable`
        Worker callable to execute.
    worker_arguments : `tuple`
        Arguments passed to worker callable.
    max_workers : `int`
        Maximum concurrent worker slots.
    max_memory_percent_throttle : `float`
        Threshold percentage above which submissions pause.
    """
    while unsubmitted_items and len(active_futures) < max_workers:
        try:
            current_mem_pct = psutil.virtual_memory().percent
            if current_mem_pct > max_memory_percent_throttle:
                logger.warning(
                    "System memory at %.1f%% exceeds throttle threshold %.1f%%; "
                    "pausing worker submission until active tasks complete.",
                    current_mem_pct,
                    max_memory_percent_throttle,
                )
                break
        except (OSError, psutil.Error) as memory_check_err:
            logger.debug(
                "Could not query virtual memory for throttle check: %s",
                memory_check_err,
            )

        next_item = unsubmitted_items.pop(0)
        fut = executor.submit(
            _run_worker_with_captured_output,
            worker_function,
            next_item,
            worker_arguments,
        )
        active_futures[fut] = next_item


def run_parallel_batch(
    item_ids: list[str],
    worker_function: Callable[..., dict],
    worker_arguments: tuple = (),
    max_workers: int = 4,
    niceness: int = 10,
    max_pool_restarts: int = 2,
    on_item_complete: Callable[[str, dict, int, int], None] | None = None,
    max_worker_memory_mb: int = 20480,
    max_tasks_per_child: int = 5,
    max_memory_percent_throttle: float = 85.0,
    pool: WorkerPool | None = None,
) -> BatchRunSummary:
    """Run worker_function once per item, in parallel, across a pool.

    worker_function must be a module-level (picklable) callable with the
    signature (item_id, *worker_arguments) -> dict, where the returned
    dict has at least a "status" key ("success", "skipped", or "failed")
    and an "error" key populated when status is "failed" or "skipped"
    (carrying the reason, in the latter case). Any other keys are passed
    through to the summary's results mapping unchanged. A worker that
    never reports "skipped" simply leaves that summary list empty.

    Handles four concerns generically, regardless of what worker_function
    actually does:
      - Worker process niceness and memory limits via
        `_initialize_worker_process`, preventing rogue processes from
        freezing or crashing the host OS.
      - Worker process recycling via `max_tasks_per_child`, clearing
        C-extension heap fragmentation periodically.
      - Sliding-window dispatch with dynamic memory backpressure: maintains
        at most `max_workers` concurrent tasks in flight and throttles
        submission when system memory utilization exceeds the throttle cap.
      - Per-item stdout buffering, so concurrent items' console output
        never interleaves.
      - BrokenProcessPool recovery: if a worker process crashes outright
        (e.g. a segfault), the pool is rebuilt and the still-pending items
        are resubmitted, up to max_pool_restarts, so one crashed item
        degrades the run instead of aborting it entirely. If the crash
        happened with more than one concurrent worker, the rebuilt pool's
        concurrency is forced down to 1 for the remaining pending items,
        so a crash triggered by running several workers at once (rather
        than by the item's own data) does not just repeat on retry.
      - Progress reporting via on_item_complete, invoked once per item at
        whichever of the four terminal points it reaches (success, soft
        failure, worker exception, or pool-exhausted-after-restarts), so a
        caller can track completion progress without reinventing a
        completed/total counter or needing cross-process IPC.

    Parameters
    ----------
    item_ids : `list` [`str`]
        The items to process, one worker_function call each.
    worker_function : `Callable`
        Module-level callable: ``(item_id, *worker_arguments) -> dict``.
    worker_arguments : `tuple`, optional
        Extra positional arguments passed to every worker_function
        call.
    max_workers : `int`, optional
        Maximum number of concurrent worker processes.
    niceness : `int`, optional
        OS niceness applied to each worker process; 0 disables
        throttling.
    max_pool_restarts : `int`, optional
        How many times to rebuild the pool after a BrokenProcessPool
        before giving up on the still-pending items.
    on_item_complete : `Callable`, optional
        Callback invoked as ``on_item_complete(item_id, result_dict,
        completed_count, total_count)`` each time an item reaches a
        terminal state. completed_count and total_count are owned by
        this engine, not the caller. Exceptions raised by the callback
        are caught and ignored so a bug in progress reporting cannot
        fail an otherwise-successful item.
    max_worker_memory_mb : `int`, optional
        Maximum virtual memory in MB allowed per worker process
        (default 20480).
    max_tasks_per_child : `int`, optional
        Number of items processed before a worker process is recycled
        (default 5).
    max_memory_percent_throttle : `float`, optional
        System memory percentage threshold (default 85.0%) above which new
        task submissions pause until active tasks finish.
    pool : `WorkerPool`, optional
        Worker processes already started for this run. The first pass uses
        them (when `WorkerPool.can_serve_current_run` allows it) and leaves
        them running; `niceness`, `max_worker_memory_mb` and
        `max_tasks_per_child` are then the pool's own. A retry after a crash
        always starts a pool of its own.

    Returns
    -------
    summary : `BatchRunSummary`
        Aggregated success/failure/result state across all items.
    """  # ruff: ignore[undocumented-raised-exception] -- BrokenProcessPool
    # is raised and caught within this same function (see the
    # `except BrokenProcessPool` restart-handling block below); it
    # never propagates to the caller.
    summary = BatchRunSummary()
    pending_item_ids = list(item_ids)
    pool_restart_count = 0
    current_max_workers = max_workers
    total_item_count = len(item_ids)
    completed_item_count = 0
    spawn_context = multiprocessing.get_context("spawn")
    # The parent run's equipment, bound again in each spawned worker.
    equipment_key = current_equipment_key()

    def report_item_complete(item_id: str, result: dict) -> None:
        nonlocal completed_item_count
        completed_item_count += 1
        if on_item_complete is None:
            return
        try:
            on_item_complete(item_id, result, completed_item_count, total_item_count)
        except Exception:
            # The callback is the caller's code and may raise anything. A
            # broken progress report must not stop the batch, so the error
            # is logged with its traceback and the batch goes on.
            logger.exception("on_item_complete callback raised for item '%s'", item_id)

    while pending_item_ids:
        item_ids_for_this_pass = pending_item_ids
        pending_item_ids = []
        processed_item_ids = set()

        uses_shared_pool = pool is not None and pool_restart_count == 0 and pool.can_serve_current_run()
        executor = (
            pool.executor
            if uses_shared_pool and pool is not None
            else ProcessPoolExecutor(
                max_workers=current_max_workers,
                mp_context=spawn_context,
                initializer=_initialize_worker_process,
                initargs=(niceness, max_worker_memory_mb, equipment_key),
                max_tasks_per_child=max_tasks_per_child,
            )
        )

        unsubmitted_items = list(item_ids_for_this_pass)
        active_futures: dict[Any, str] = {}

        # Initial queue fill up to current_max_workers
        _dispatch_pending_batch_items(
            unsubmitted_items,
            active_futures,
            executor,
            worker_function,
            worker_arguments,
            current_max_workers,
            max_memory_percent_throttle,
        )

        # If system memory is already over throttle threshold at start,
        # ensure at least 1 task runs so batch does not stall.
        if unsubmitted_items and not active_futures:
            next_item = unsubmitted_items.pop(0)
            fut = executor.submit(
                _run_worker_with_captured_output,
                worker_function,
                next_item,
                worker_arguments,
            )
            active_futures[fut] = next_item

        try:
            while active_futures:
                done_futures, _ = wait(active_futures.keys(), return_when=FIRST_COMPLETED)
                # A cancelled job starts no more items.
                raise_if_abandoned()
                for future in done_futures:
                    item_id = active_futures.pop(future)
                    try:
                        result, captured_output = future.result()
                    except BrokenProcessPool:
                        raise
                    except MemoryError as mem_error:
                        failure_result = {
                            "status": "failed",
                            "error": f"Task exceeded process memory limit: {mem_error or 'Out of memory'}",
                        }
                        summary.failed.append((item_id, failure_result["error"]))
                        processed_item_ids.add(item_id)
                        report_item_complete(item_id, failure_result)
                        continue
                    except Exception as worker_error:
                        # A worker may fail in any way. The batch is a job
                        # runner, so it logs the traceback, records the item
                        # as failed, and goes on with the other items.
                        logger.exception("Batch item '%s' failed", item_id)
                        failure_result = {"status": "failed", "error": str(worker_error)}
                        summary.failed.append((item_id, str(worker_error)))
                        processed_item_ids.add(item_id)
                        report_item_complete(item_id, failure_result)
                        continue

                    processed_item_ids.add(item_id)
                    if captured_output:
                        # Pass the worker's output on as one block, so lines
                        # from items that ran at the same time stay apart.
                        logger.info("Output from %s:\n%s", item_id, captured_output.rstrip("\n"))

                    summary.results[item_id] = result
                    item_status = result.get("status")
                    if item_status == "success":
                        summary.succeeded.append(item_id)
                    elif item_status == "skipped":
                        summary.skipped.append((item_id, result.get("error") or "No work for this item"))
                    else:
                        summary.failed.append((item_id, result.get("error") or "Unknown failure"))
                    report_item_complete(item_id, result)

                # Replenish in-flight slots
                _dispatch_pending_batch_items(
                    unsubmitted_items,
                    active_futures,
                    executor,
                    worker_function,
                    worker_arguments,
                    current_max_workers,
                    max_memory_percent_throttle,
                )

                # If unsubmitted items remain but throttling blocked all new
                # submissions, wait briefly and launch at least one item
                # to guarantee forward progress.
                if unsubmitted_items and not active_futures:
                    time.sleep(0.5)
                    next_item = unsubmitted_items.pop(0)
                    fut = executor.submit(
                        _run_worker_with_captured_output,
                        worker_function,
                        next_item,
                        worker_arguments,
                    )
                    active_futures[fut] = next_item

        except BrokenProcessPool as broken_pool_error:
            if uses_shared_pool and pool is not None:
                pool.is_broken = True
            still_pending_item_ids = [
                item_id for item_id in item_ids_for_this_pass if item_id not in processed_item_ids
            ]

            if pool_restart_count >= max_pool_restarts:
                for item_id in still_pending_item_ids:
                    crash_result = {
                        "status": "failed",
                        "error": f"Worker pool crashed: {broken_pool_error}",
                    }
                    summary.failed.append((item_id, crash_result["error"]))
                    report_item_complete(item_id, crash_result)
            else:
                pool_restart_count += 1
                if current_max_workers > 1:
                    logger.warning(
                        "Worker pool crashed while running %d items concurrently (%s); "
                        "retrying the %d still-pending item(s) one at a time to rule out "
                        "a concurrency-triggered crash.",
                        current_max_workers,
                        broken_pool_error,
                        len(still_pending_item_ids),
                    )
                    current_max_workers = 1
                pending_item_ids = still_pending_item_ids
        finally:
            if not uses_shared_pool:
                executor.shutdown(wait=False, cancel_futures=True)

    return summary
