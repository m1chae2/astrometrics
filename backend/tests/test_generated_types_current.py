"""Purpose: Check that the committed types match the backend models.

Description: The UI's ``backendTypes.ts`` and the phone app's
``DesktopTypes.kt`` are generated from the backend's models. A model that
changes without a regeneration leaves an app checked against a stale shape.
These tests regenerate the text and compare it with the committed files, so
the mismatch fails in CI.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
GENERATOR = REPOSITORY_ROOT / "build" / "codegen" / "generate_types.py"
GENERATED = REPOSITORY_ROOT / "ui" / "common" / "types" / "backendTypes.ts"


def _load_generator() -> ModuleType:
    """Load the generator script as a module.

    Returns
    -------
    generator : `module`
        The loaded ``generate_types`` module.
    """
    spec = importlib.util.spec_from_file_location("generate_types", GENERATOR)
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    return generator


def test_the_generator_replaces_the_file_in_one_step(tmp_path: Path) -> None:
    """Write through a temporary file, never leaving a partial file."""
    target = tmp_path / "backendTypes.ts"
    target.write_text("old")

    _load_generator().write_atomically(str(target), "new")

    assert target.read_text() == "new"
    assert [path.name for path in tmp_path.iterdir()] == ["backendTypes.ts"]


def test_the_committed_types_match_a_fresh_generation() -> None:
    """Match ``backendTypes.ts`` to a fresh run of the generator."""
    spec = importlib.util.spec_from_file_location("generate_types", GENERATOR)
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)

    fresh = generator.render_types()
    assert GENERATED.read_text() == fresh, (
        "ui/common/types/backendTypes.ts is out of date. "
        "Run build/codegen/generate-types.sh and commit the result."
    )


def test_the_committed_phone_types_match_a_fresh_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Match ``DesktopTypes.kt`` to a fresh run of its generator."""
    # The Kotlin generator imports its neighbor, the TypeScript one, by name.
    monkeypatch.syspath_prepend(str(GENERATOR.parent))
    generator = importlib.import_module("generate_kotlin")

    assert (REPOSITORY_ROOT / generator.GENERATED).read_text() == generator.render(), (
        f"{generator.GENERATED} is out of date. Run build/codegen/generate-types.sh and commit the result."
    )
