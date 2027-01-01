"""Tests for `backend.lazy_imports`: eager packages and lazy mode start."""

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a fresh program is the point
import sys
import tomllib
from pathlib import Path

import pytest

from backend import lazy_imports

REPOSITORY = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "module_name",
    ["astropy", "astropy.utils.metadata", "matplotlib.pyplot", "mpl_toolkits.mplot3d", "scipy.fft._backend"],
)
def test_packages_that_need_an_eager_import_are_not_delayed(module_name: str) -> None:
    """A package in the eager list, or inside one, loads at once."""
    assert lazy_imports.should_import_lazily("backend.container", module_name) is False


@pytest.mark.parametrize("module_name", ["scipy", "scipy.signal", "numpy", "scipyx.fft"])
def test_other_packages_may_be_delayed(module_name: str) -> None:
    """A package outside the eager list may be delayed."""
    assert lazy_imports.should_import_lazily("backend.container", module_name) is True


def test_enable_does_nothing_on_a_python_without_lazy_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Python 3.14 and earlier `enable` returns `False`."""
    monkeypatch.delattr(sys, "set_lazy_imports", raising=False)
    assert lazy_imports.enable() is False


def test_enable_respects_the_off_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ASTROMETRICS_LAZY_IMPORTS=off`` keeps imports eager."""
    calls: list[str] = []
    monkeypatch.setattr(sys, "set_lazy_imports", calls.append, raising=False)
    monkeypatch.setattr(sys, "set_lazy_imports_filter", lambda _filter: None, raising=False)
    monkeypatch.setenv("ASTROMETRICS_LAZY_IMPORTS", "off")
    assert lazy_imports.enable() is False
    assert calls == []


def test_enable_installs_the_filter_and_turns_on_all_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    """`enable` installs the filter, then sets the mode to ``all``."""
    filters: list[object] = []
    modes: list[str] = []
    monkeypatch.setattr(sys, "set_lazy_imports_filter", filters.append, raising=False)
    monkeypatch.setattr(sys, "set_lazy_imports", modes.append, raising=False)
    monkeypatch.delenv("ASTROMETRICS_LAZY_IMPORTS", raising=False)
    assert lazy_imports.enable() is True
    assert filters == [lazy_imports.should_import_lazily]
    assert modes == ["all"]


@pytest.mark.parametrize(
    "module_name", ["cupy", "cupy._core._ufuncs", "cupyx.scipy.ndimage", "cupy_backends.cuda"]
)
def test_cupy_is_imported_at_once(module_name: str) -> None:
    """CuPy crashes the process when its import is delayed: it stays eager."""
    assert lazy_imports.should_import_lazily("astrometricslib.processing", module_name) is False


@pytest.mark.parametrize("module_name", ["pandas", "pandas._libs.lib", "pandas.io.parsers"])
def test_pandas_is_imported_at_once(module_name: str) -> None:
    """Pandas fails in a job thread when delayed: it stays eager."""
    assert lazy_imports.should_import_lazily("astrometricslib.processing", module_name) is False


@pytest.mark.skipif(not lazy_imports.lazy_imports_supported(), reason="this Python has no lazy imports")
def test_the_backend_and_pandas_load_with_lazy_imports_here() -> None:
    """The installed packages load the way the running backend loads them.

    A package that pandas picks up when it is present (``pyarrow``) once made
    the backend fail to start, so this runs a fresh program in the environment
    of the test run.
    """
    code = (
        "from backend import lazy_imports\n"
        "assert lazy_imports.enable()\n"
        "import backend.main_backend\n"
        "import pandas\n"
        "pandas.Series(['a']).str.upper()\n"
    )
    environment = {**os.environ, "ASTROMETRICS_OFFLINE": "1"}
    environment.pop("ASTROMETRICS_LAZY_IMPORTS", None)
    finished = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed arguments
        [sys.executable, "-c", code],
        cwd=REPOSITORY,
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert finished.returncode == 0, finished.stderr[-3000:]


def test_no_normal_install_brings_pyarrow() -> None:
    """``pyarrow`` is no dependency of any kind, and no setup installs it.

    With it in the app's environment, pandas fails to import while lazy
    imports are on. Only the Gaia catalog download uses it, in an environment
    of its own (``build/linux/setup_offline_catalogs.sh --gaia``).
    """
    project = tomllib.loads((REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = list(project["project"]["dependencies"])
    for table in (project["project"].get("optional-dependencies", {}), project.get("dependency-groups", {})):
        requirements += [entry for entries in table.values() for entry in entries if isinstance(entry, str)]
    assert not [entry for entry in requirements if entry.lower().startswith("pyarrow")]
    lock = tomllib.loads((REPOSITORY / "uv.lock").read_text(encoding="utf-8"))
    assert "pyarrow" not in {package["name"] for package in lock["package"]}
    for script in (
        "build/linux/setup_venv.sh",
        "build/windows/setup_windows.ps1",
        "build/windows/build_astrometrics.ps1",
    ):
        assert "pyarrow" not in (REPOSITORY / script).read_text(encoding="utf-8"), script
