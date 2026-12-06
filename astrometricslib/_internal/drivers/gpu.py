"""The one place that asks whether a usable NVIDIA graphics card exists.

CuPy is an optional package. It runs NumPy-style arrays and hand-written CUDA
kernels (small programs) on an NVIDIA card. `build/linux/setup_venv.sh`
installs it only when `nvidia-smi` finds a card, so most machines run without
it. This module is the probe the rest of the library asks before it uses the
card. It follows the same optional-import pattern as the spectrum extractor's
C accelerator: `HAS_CUPY` says whether the package imported.

A card counts as present only when all of these hold:

* CuPy imports,
* CUDA reports at least one device, and
* the kernel the caller wants to run compiles for that device.

Anything else, such as a driver that cannot load, no device or a kernel that
does not compile, means "no GPU". The caller then takes its NumPy path. The
reason is logged once, never raised, because a machine without a GPU is a
status and not an error.

Only this module imports `cupy`. Kernel code gets the module from here, and
all other code asks this module. A test checks it
(`test/test_gpu_import_enforcement.py`).
"""

import functools
import logging
from typing import Any

from astrometricslib.foundation.warn_once import warn_once

logger = logging.getLogger(__name__)

try:
    # pyrefly: ignore[missing-import] -- CuPy is optional. It is absent on a
    # machine with no NVIDIA card, and the except branch below is the
    # supported path there.
    import cupy

    # Taken from the module object so the one suppression above covers it.
    CompileException = cupy.cuda.compiler.CompileException

    HAS_CUPY = True
    # The errors CuPy raises when a card, a driver or a compile step fails.
    # CUDA errors derive from `RuntimeError`, an exhausted card from
    # `MemoryError`; a compile failure has its own class.
    GPU_ERRORS: tuple[type[BaseException], ...] = (
        RuntimeError,
        MemoryError,
        OSError,
        ImportError,
        CompileException,
    )
except ImportError:
    cupy = None
    HAS_CUPY = False
    GPU_ERRORS = (RuntimeError, MemoryError, OSError, ImportError)

__all__ = ["GPU_ERRORS", "HAS_CUPY", "compile_kernel", "count_cuda_devices", "free_device_memory_bytes"]


def count_cuda_devices() -> int:
    """Count the CUDA devices (NVIDIA cards) the driver reports.

    Returns
    -------
    count : `int`
        The number of devices. 0 when CuPy is not installed or the driver
        cannot be reached, which is the normal answer on a machine with no
        NVIDIA card.
    """
    if not HAS_CUPY:
        return 0
    try:
        return int(cupy.cuda.runtime.getDeviceCount())
    except GPU_ERRORS:
        return 0


def free_device_memory_bytes() -> int:
    """Say how much memory is free on the current CUDA device.

    Returns
    -------
    free_bytes : `int`
        The free bytes, or 0 when there is no usable device.
    """
    if count_cuda_devices() == 0:
        return 0
    try:
        free_bytes, _ = cupy.cuda.runtime.memGetInfo()
    except GPU_ERRORS:
        return 0
    return int(free_bytes)


def compile_kernel(source: str, kernel_name: str, defines: tuple[tuple[str, int], ...]) -> Any | None:
    """Compile one CUDA kernel for the current device, if that can be done.

    This is the probe. It finds the device, compiles `source` with the given
    `defines` and loads the named kernel from it. The compile (about a
    second) happens once per source and set of defines in one process. CuPy
    also keeps compiled code on disk between runs.

    Parameters
    ----------
    source : `str`
        The CUDA C++ source text.
    kernel_name : `str`
        The name of the ``extern "C"`` kernel to load from it.
    defines : `tuple` [`tuple` [`str`, `int`], ...]
        Compile-time whole numbers, as (name, value) pairs. The kernel takes
        its array sizes from them. A tuple, so the answer can be kept.

    Returns
    -------
    kernel : `cupy.RawKernel` or `None`
        The compiled kernel, or `None` when there is no usable GPU or the
        source does not compile for it. A compile failure is logged once.
    """
    if not HAS_CUPY or count_cuda_devices() == 0:
        return None
    return _compile_for_current_device(source, kernel_name, defines)


@functools.cache
def _compile_for_current_device(
    source: str, kernel_name: str, defines: tuple[tuple[str, int], ...]
) -> Any | None:
    """Compile and keep the answer of `compile_kernel`.

    Parameters
    ----------
    source, kernel_name, defines
        As in `compile_kernel`.

    Returns
    -------
    kernel : `cupy.RawKernel` or `None`
        The compiled kernel, or `None` when the compile failed.
    """
    options = ("-std=c++17", *(f"-D{name}={value}" for name, value in defines))
    try:
        module = cupy.RawModule(code=source, options=options)
        return module.get_function(kernel_name)
    except GPU_ERRORS as error:
        warn_once(logger, f"The GPU kernel {kernel_name} did not compile ({error}). The CPU path is used.")
        return None
