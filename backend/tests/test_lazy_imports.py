"""Tests for `backend.lazy_imports`: eager packages and lazy mode start."""

import sys

import pytest

from backend import lazy_imports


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
