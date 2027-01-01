"""Purpose: Start the backend faster by loading libraries only when used.

Description: Python 3.15 can delay an ``import`` until the imported name is
first used (PEP 810, "lazy imports"). The backend imports many large
libraries at start-up, so the delay cuts the time to the first ready answer.
`enable` turns the delay on for every import in the process. A few packages
cannot work that way, and the filter built here loads them at once.

Measured on 2026-12-11: with the filter below, the backend answered
``/api/ready`` in about 3.7 s instead of 6.6 s.

On Python 3.14 and earlier these functions do nothing, so the backend runs
the same, only slower to start.

Environment variables:

* ``ASTROMETRICS_LAZY_IMPORTS=off`` turns lazy imports off (to compare start-up
  times, or to rule them out when a bug appears).

`backend.main_backend` calls `enable` before its other imports, but only when
it is run as the program (``python -m backend.main_backend``). Worker
processes that re-import it, and tests that import it, stay eager.
`backend.lazy_imports_plugin` turns the mode on for a pytest run, so a
continuous integration job can find a new package that needs an eager import.
"""

import os
import sys
from collections.abc import Sequence

#: Packages that must be imported at once, with why. A name with a dot stands
#: for that sub-package and everything under it. A package belongs here
#: only when a failure shows it needs it; record the failure beside the name.
EAGER_PACKAGES: frozenset[str] = frozenset({
    # Measured 2026-12-11. Without this, the import stops with
    # "ImportError: lazy import of 'astropy.utils.metadata.MetaAttribute'
    # raised an exception during resolution", raised while Python builds
    # `class IERS(QTable)`. Astropy builds its classes, units and
    # registries as side effects of importing its sub-packages, so a
    # delayed import leaves them half built.
    "astropy",
    # Measured 2026-12-11. Without this, `matplotlib._docstring` finds no
    # subclasses of `Artist` (`recursive_subclasses(Artist)` is empty),
    # because Matplotlib's artist classes register themselves when their
    # modules are imported.
    "matplotlib",
    # Measured 2026-12-30. The app does not need pyarrow, but pandas uses it
    # when something else installed it. Without this, the backend then stops
    # at start-up with "ImportError: lazy import of 'pyarrow.compute' raised
    # an exception during resolution".
    "pyarrow",
    # The 3-D plotting add-on of Matplotlib; it registers the "3d"
    # projection with Matplotlib when it is imported, so it follows the
    # same rule as `matplotlib`.
    "mpl_toolkits",
    # Measured 2026-12-11 (stacking tests with lazy imports on). Without
    # this, `scipy.fft.fft2` raises "uarray.BackendNotImplementedError: No
    # selected backends had an implementation for this function". The
    # default FFT backend registers itself when `scipy.fft._backend` is
    # imported, and nothing else uses that module by name, so a delayed
    # import never runs it.
    "scipy.fft",
    # Measured 2026-12-17. Without these, the first photometry run after a
    # backend start ends the whole backend with "Fatal Python error:
    # Segmentation fault" while `cupy/_core/_ufuncs.py` is imported in a
    # worker thread: CuPy's compiled modules set up their GPU state when they
    # are imported and cannot be delayed.
    "cupy",
    "cupyx",
    "cupy_backends",
    # Measured 2026-12-19. Without this, the first use of pandas in a job
    # worker thread (the Hipparcos and Skiff catalog readers) fails with
    # "AttributeError: module 'pandas' has no attribute
    # '_pandas_datetime_CAPI'", then "numpy._core.multiarray failed to
    # import". Pandas' compiled modules call back into each other and into
    # NumPy's C interface while they start up, so a delayed import leaves
    # them half started.
    "pandas",
})


def should_import_lazily(
    importing_module: str, imported_module: str, from_names: Sequence[str] | None = None
) -> bool:
    """Tell Python whether one import may be delayed.

    Python calls this for each import while lazy imports are on.

    Parameters
    ----------
    importing_module : `str`
        The module that contains the ``import`` statement.
    imported_module : `str`
        The full name of the module being imported.
    from_names : `collections.abc.Sequence` [`str`] or `None`, optional
        The names in a ``from ... import ...`` statement.

    Returns
    -------
    lazy : `bool`
        `False` when the module is, or is inside, a package in
        `EAGER_PACKAGES`, so it loads at once. `True` otherwise.
    """
    parts = imported_module.split(".")
    return not any(".".join(parts[:depth]) in EAGER_PACKAGES for depth in range(1, len(parts) + 1))


def lazy_imports_supported() -> bool:
    """Tell whether this Python has lazy imports (3.15 and later).

    Returns
    -------
    supported : `bool`
        `True` when `sys.set_lazy_imports` exists.
    """
    return hasattr(sys, "set_lazy_imports") and hasattr(sys, "set_lazy_imports_filter")


def enable() -> bool:
    """Turn lazy imports on for every later import in this process.

    Call this before the first heavy import. It does nothing on a Python
    without lazy imports, and when ``ASTROMETRICS_LAZY_IMPORTS`` is ``off``.

    Returns
    -------
    enabled : `bool`
        `True` when lazy imports are now on.
    """
    if not lazy_imports_supported():
        return False
    if os.environ.get("ASTROMETRICS_LAZY_IMPORTS", "").strip().lower() in {"off", "0", "false", "no"}:
        return False
    sys.set_lazy_imports_filter(should_import_lazily)
    sys.set_lazy_imports("all")
    return True
