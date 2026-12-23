"""Purpose: Tests of the Python API reference the backend builds.

Description: The reference is made from the libraries' public names. These
tests check that the public modules are covered and that no private name
is listed.
"""

from backend.services.infrastructure.api_doc_generator import (
    generate_astrometricslib_docs,
    generate_wayfindinglib_docs,
    get_api_topic_content,
)


def test_the_astrometricslib_reference_lists_its_public_modules() -> None:
    """Each public module has a block, with its names."""
    text = generate_astrometricslib_docs()

    for module in ("arguments", "exceptions", "reports", "jobs", "drivers"):
        assert f"### `astrometricslib.{module}`" in text
    assert "`NotFoundError`" in text
    assert "`observing_night_id" in text
    assert "_internal" not in text.split("## Public Modules")[1]


def test_the_wayfindinglib_reference_lists_its_public_modules() -> None:
    """The errors and report states appear, and the sub-APIs are covered."""
    text = generate_wayfindinglib_docs()

    assert "### `wayfindinglib.exceptions`" in text
    assert "### `wayfindinglib.reports`" in text
    assert "`DepthLevel`" in text
    assert "### `observatory.mount`" in text
    assert "### `planner.observations`" in text
    assert "_internal" not in text


def test_the_topic_lookup_serves_both_references() -> None:
    """Both library pages can be fetched by their topic ids."""
    for topic in ("api/astrometricslib", "api/wayfindinglib"):
        page = get_api_topic_content(topic)
        assert page is not None
        assert page["content"].startswith("# ")


def test_signatures_show_short_type_names() -> None:
    """A signature names a class by its short name, not its module path."""
    import astrometricslib
    from backend.services.infrastructure.api_doc_generator import format_signature, short_type_names

    signature = format_signature(astrometricslib.TargetFrames.add)

    assert "-> Page[FrameRecord]" in signature
    assert "ObservatoryConfiguration | None" in signature
    assert "Sequence[str | Path]" in signature
    assert "astrometricslib." not in signature
    assert short_type_names("dict[str, numpy.ndarray] | pathlib.Path") == "dict[str, ndarray] | Path"


def test_signatures_keep_default_values() -> None:
    """Only types are shortened: a default value with dots is kept."""
    from backend.services.infrastructure.api_doc_generator import format_signature

    def sample(name: str = "a.b.C") -> None:
        """Take a name with dots in its default value."""

    assert format_signature(sample) == "(name: str = 'a.b.C') -> None"


def test_reference_signatures_have_no_module_paths() -> None:
    """No signature in either reference prints a module path."""
    import re

    text = generate_astrometricslib_docs() + generate_wayfindinglib_docs()
    signature_lines = [line for line in text.splitlines() if line.startswith(("#### `", "- **`"))]

    assert signature_lines
    for line in signature_lines:
        signature = line.split("(", 1)[-1]
        assert not re.search(r"\b[A-Za-z_]\w*\.[A-Za-z_]\w*", signature), line
