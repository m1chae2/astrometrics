"""Purpose: Tests for the rule of which library calls a script may make.

Description: `backend.library_paths.resolve_public_method` accepts only a
dotted path of public names that walks through sub-API objects to a plain
method. These tests use the backend's real `Astrometrics` and `Wayfinder` and
check that public methods resolve, and that private names, dunder names,
properties, data attributes, sub-APIs, modules, unknown names and the
blocked `close` are refused.
"""

import pytest

from backend.container import Container
from backend.library_paths import BLOCKED_METHODS, LibraryPathError, list_public_names, resolve_public_method


@pytest.mark.parametrize(
    ("library", "path"),
    [
        ("astrometrics", "targets.get"),
        ("astrometrics", "targets.frames.query"),
        ("astrometrics", "processing.stacking.run"),
        ("astrometrics", "jobs.query"),
        ("wayfinder", "observatory.get_status"),
        ("wayfinder", "observatory.performance.get_limits"),
        ("wayfinder", "planner.sky.get_visibility"),
    ],
)
def test_a_public_method_resolves(initialized_container: Container, library: str, path: str) -> None:
    """A public method of a sub-API gives its bound method."""
    root = getattr(initialized_container, library)
    method = resolve_public_method(root, path)
    assert callable(method)
    assert method.__name__ == path.rsplit(".", 1)[-1]


@pytest.mark.parametrize(
    ("library", "path"),
    [
        ("astrometrics", ""),
        ("astrometrics", "targets"),  # a sub-API, not a method
        ("astrometrics", "targets..get"),
        ("astrometrics", "targets.get."),
        ("astrometrics", "_catalog_access"),
        ("astrometrics", "_build"),
        ("astrometrics", "config"),  # a data attribute
        ("astrometrics", "config.get_logs_path"),  # a configuration object is not a sub-API
        ("astrometrics", "targets._resolve"),
        ("astrometrics", "targets.__init__"),
        ("astrometrics", "targets.__class__"),
        ("astrometrics", "__dict__"),
        ("astrometrics", "targets.get.__call__"),  # past a method
        ("astrometrics", "targets.get.get"),
        ("astrometrics", "targets.nothing_like_this"),
        ("astrometrics", "nothing.get"),
        ("astrometrics", "targets.get; import os"),
        ("wayfinder", "astrometrics.targets.get"),  # the Wayfinder's own handle is not a sub-API
        ("wayfinder", "config.get_logs_path"),
        ("wayfinder", "observatory._driver"),
        ("wayfinder", "observatory._context"),
        ("wayfinder", "_internal.predict_sky_rate"),  # for the simulator only
        ("wayfinder", "observatory.mount._context.close"),
    ],
)
def test_a_path_that_is_not_a_public_call_is_refused(
    initialized_container: Container, library: str, path: str
) -> None:
    """Private, dunder, data, property, sub-API and unknown are refused."""
    root = getattr(initialized_container, library)
    with pytest.raises(LibraryPathError) as refused:
        resolve_public_method(root, path)
    assert not refused.value.blocked


def test_a_path_that_is_not_text_is_refused(initialized_container: Container) -> None:
    """A path that is not text is refused, not a different error."""
    with pytest.raises(LibraryPathError):
        resolve_public_method(initialized_container.astrometrics, None)  # type: ignore[arg-type]


def test_close_is_blocked_on_purpose(initialized_container: Container) -> None:
    """``close`` is public but blocked, with a reason."""
    assert "close" in BLOCKED_METHODS
    assert callable(initialized_container.wayfinder.close)
    with pytest.raises(LibraryPathError, match="blocked") as refused:
        resolve_public_method(initialized_container.wayfinder, "close")
    assert refused.value.blocked


def test_the_listed_names_are_the_callable_ones(initialized_container: Container) -> None:
    """Completion lists sub-APIs and methods, not private names."""
    top = list_public_names(initialized_container.astrometrics)
    assert {"targets", "processing", "jobs"} <= set(top)
    assert "config" not in top
    assert not any(name.startswith("_") for name in top)
    observatory = list_public_names(initialized_container.wayfinder.observatory)
    assert {"get_status", "mount", "imaging", "guiding"} <= set(observatory)
    assert "close" not in list_public_names(initialized_container.wayfinder)
    mount = list_public_names(initialized_container.wayfinder.observatory.mount)
    assert "slew" in mount
    for name in mount:
        resolve_public_method(initialized_container.wayfinder.observatory.mount, name)
