"""Purpose: Tests of how a finished night's results are kept.

Description: Checks that a result comes back from the database exactly as it
was (NaN, `None` and every digit of a number too), that one that cannot be
trusted is worked out again, and that the version of the method follows the
code it stands for.
"""

import ast
import hashlib
import importlib.util
import math
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import FilterType
from wayfindinglib.drivers.control_record_store import ControlRecordStore
from wayfindinglib.models.quality.statements import (
    ActionClass,
    Confidence,
    ProposedAction,
    StatementKind,
    TargetStatement,
)
from wayfindinglib.models.session.session_quality import (
    ExposureFeasibility,
    GuidingInputQuality,
    GuidingPerformance,
    GuidingRunPerformance,
    GuidingSessionAnalysis,
)
from wayfindinglib.models.session.telemetry import (
    Alignment,
    AlignmentAttempt,
    AlignmentTrackPoint,
    PointingModel,
)
from wayfindinglib.observatory.performance.focus.focus_drift import FocusDriftResult, FocusDriftStatus
from wayfindinglib.observatory.performance.nights import stored_results

NIGHT = "2026-09-24"
UNEVEN = 0.1 + 0.2
"""A number that needs all its digits: 0.30000000000000004."""

METHOD_MODULES = (
    "wayfindinglib.observatory.performance.nights.night_analysis",
    "wayfindinglib.observatory.performance.focus.focus_drift_task",
    "wayfindinglib.observatory.performance.pointing.alignment_history",
    "wayfindinglib.observatory.performance.pointing.alignment_sessions",
    "wayfindinglib.observatory.performance.pointing.pointing_model",
)
"""Where the analyses of a night start. Every module they import counts too."""

OUTSIDE_THE_METHOD = (
    "wayfindinglib.drivers",
    "wayfindinglib.models.planning",
    "wayfindinglib.models.policy",
    "wayfindinglib.shared.data_versions",
)
"""Modules that store records, plan nights or name versions, not results."""

METHOD_FUNCTIONS = {
    "wayfindinglib.observatory.performance.nights.performance_records": (
        "_guiding",
        "_alignments",
        "_add_failed_solves",
        "_focus_drift",
        "_capture",
        "_sentences",
        "_pointing_model",
        "_guiding_record",
    ),
    "wayfindinglib.drivers.control_record_store": (
        "_night_bounds",
        "_tracking_attempt",
        "get_session_target_telemetry",
        "get_guiding_samples",
    ),
}
"""The functions that count in modules that hold much else."""

METHOD_DIGEST = (1, "1684ea11de6acbbd")
"""The method's version, and the digest of the code it stands for."""


@pytest.fixture
def records(tmp_path: Path) -> ControlRecordStore:
    """Make a record store in a program that writes the library.

    Returns
    -------
    records : `ControlRecordStore`
        The store.
    """
    store = ControlRecordStore(str(tmp_path / "wayfinding.db"))
    store.open_for_writing()
    return store


def _statement() -> TargetStatement:
    """Make a recommendation that uses every kind of field.

    Returns
    -------
    statement : `TargetStatement`
        The statement.
    """
    return TargetStatement(
        rule="focus.drift",
        kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.ADJUSTMENT,
        confidence=Confidence.MEASURED,
        message="Focus again after 1.3 °C.",
        proposed_action=ProposedAction(
            refocus_every_degc=UNEVEN, window_start=datetime(2026, 9, 24, 3, 4, 5, 678901, tzinfo=UTC)
        ),
        values={"drift": math.nan, "camera": "Main A", "missing": None},
    )


def _examples() -> dict[str, tuple[Any, Any]]:
    """Make one result of each kind that is kept, with awkward values.

    Returns
    -------
    examples : `dict` [`str`, `tuple`]
        The type and the result, by part.
    """
    guiding = GuidingSessionAnalysis(
        session_id=NIGHT,
        equipment_fingerprint="a|b|120|6.4",
        resolved_parameters={"limit": UNEVEN, "missing": None, "not a number": math.nan, "text": "1.0"},
        input_quality=GuidingInputQuality(lost_fraction=1.0 / 3.0, has_high_loss=False, frames_total=3),
        performance=GuidingPerformance(
            rms_ra_arcsec=math.nan,
            rms_dec_arcsec=5e-324,
            rms_per_axis_arcsec=math.inf,
            runs=[GuidingRunPerformance(run_id="log#0", started_at=1790217108.123457)],
            exposure_feasibility=[ExposureFeasibility(exposure_s=30.0, clean_fraction=None)],
        ),
        recommendations=[_statement()],
    )
    alignment = Alignment(
        id="session_cluster_0",
        target_name="M 81",
        frame_count=2,
        rms_ra_arcsec=UNEVEN,
        rms_dec_arcsec=-0.0,
        rms_total_arcsec=1e300,
        drift_ra_arcsec_per_min=math.pi,
        drift_dec_arcsec_per_min=-math.e,
        elapsed_s=0.0,
        time_series=[
            AlignmentTrackPoint(
                elapsed_s=0.1, delta_ra_arcsec=UNEVEN, delta_dec_arcsec=1, total_error_arcsec=2, timestamp=3
            )
        ],
        attempts=[AlignmentAttempt(status="failed", target_name=None)],
    )
    drift = FocusDriftResult(
        status=next(iter(FocusDriftStatus)), reason="µm", allowed_width_increase_fraction=0.054
    )
    return {
        "guiding": (GuidingSessionAnalysis | None, guiding),
        "no guiding": (GuidingSessionAnalysis | None, None),
        "alignments": (list[Alignment], [alignment]),
        "focus": (
            dict[FilterType, tuple[FocusDriftResult, list[TargetStatement]]],
            {FilterType.L: (drift, [_statement()]), FilterType.SPEC: (drift, [])},
        ),
        "capture": (tuple[float | None, list[str]], (UNEVEN, ["50 % of the night", ""])),
        "pointing": (
            PointingModel | None,
            PointingModel(sample_count=12, raw_rms_arcsec=UNEVEN, residual_rms_arcsec=1 / 3),
        ),
        "guide_limits": (tuple[float | None, float | None], (None, 3.76)),
    }


def _read(records: ControlRecordStore, part: str, kind: Any, result: Any, inputs: str = "a") -> Any:
    """Read a part, or work it out from `result`.

    Returns
    -------
    found : `object`
        The part.
    """
    return stored_results.read_or_build(records, part, NIGHT, inputs, kind, lambda: result, lambda: True)


@pytest.mark.parametrize("part", _examples())
def test_a_kept_result_is_the_same_in_every_field(records: ControlRecordStore, part: str) -> None:
    """The text of a value shows its type, NaN and every digit."""
    kind, result = _examples()[part]

    assert _read(records, part, kind, result) is result
    kept = _read(records, part, kind, "worked out again")

    # Pydantic has a time zone object of its own for UTC.
    assert repr(kept).replace("TzInfo(0)", "datetime.timezone.utc") == repr(result)
    assert type(kept) is type(result)


def test_a_result_of_other_inputs_is_replaced(records: ControlRecordStore) -> None:
    """Only the newest inputs' result is kept."""
    assert _read(records, "capture", tuple[float, str], (1.0, "old"), "a") == (1.0, "old")
    assert _read(records, "capture", tuple[float, str], (2.0, "new"), "b") == (2.0, "new")
    assert records.get_night_result("capture", NIGHT, "a") is None
    assert _read(records, "capture", tuple[float, str], (3.0, "unused"), "b") == (2.0, "new")


@pytest.mark.parametrize("text", ["not JSON", '{"a": 1}'])
def test_a_result_that_does_not_fit_is_worked_out_again(records: ControlRecordStore, text: str) -> None:
    """A row that cannot be used is replaced, not passed on."""
    records.keep_night_result("capture", NIGHT, "a", text)
    assert _read(records, "capture", tuple[float, str], (1.0, "right")) == (1.0, "right")
    assert _read(records, "capture", tuple[float, str], (9.0, "unused")) == (1.0, "right")


def test_a_result_of_records_that_could_not_be_read_is_not_kept(records: ControlRecordStore) -> None:
    """Missing guide samples would otherwise count as a night without them."""

    def build() -> tuple[float, str]:
        """Read from a table that is not there, then give a result.

        Returns
        -------
        result : `tuple`
            A result without the records.
        """
        assert records._read("SELECT * FROM no_such_table", ()) == []
        return 0.0, "no samples"

    found = stored_results.read_or_build(
        records, "capture", NIGHT, "a", tuple[float, str], build, lambda: True
    )
    assert found == (0.0, "no samples")
    assert records.get_night_result("capture", NIGHT, "a") is None


def test_the_fingerprint_names_the_method_and_the_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    """It is the same text for the same inputs, and changes with either."""
    first = stored_results.fingerprint(("version", 1.5, None))
    assert first == stored_results.fingerprint(("version", 1.5, None))
    assert first != stored_results.fingerprint(("version", 1.5, 0))
    monkeypatch.setattr(stored_results.time, "tzname", ("XYZ", "XYZ"))
    other_zone = stored_results.fingerprint(("version", 1.5, None))
    monkeypatch.setattr(stored_results, "NIGHT_RESULTS_VERSION", 0)
    assert len({first, other_zone, stored_results.fingerprint(("version", 1.5, None))}) == 3


def _source_of(module: str) -> Path | None:
    """Find the file of a module.

    Returns
    -------
    path : `pathlib.Path` or `None`
        The file, or `None` when the name is not a module.
    """
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        return None
    return None if spec is None or spec.origin is None else Path(spec.origin)


def _imports(tree: ast.AST) -> Iterator[str]:
    """List the `wayfindinglib` modules a file imports when it runs.

    Yields
    ------
    module : `str`
        A module. Imports for type checking only are left out.
    """
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            continue
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("wayfindinglib"):
            for name in node.names:
                inner = f"{node.module}.{name.name}"
                yield inner if _source_of(inner) else str(node.module)
        yield from _imports(node)


def _code_text(tree: ast.AST) -> str:
    """Write code without its comments, docstrings and layout.

    Returns
    -------
    text : `str`
        What is left, which changes only when the code does.
    """
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list):
            node.body = [
                item
                for item in body
                if not (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant))
            ]
    return ast.dump(tree)


def _method_digest() -> str:
    """Make a digest of the code that works out a night's results.

    Returns
    -------
    digest : `str`
        Changes when that code does.
    """
    parts: dict[str, str] = {}
    waiting = list(METHOD_MODULES)
    while waiting:
        module = waiting.pop()
        path = _source_of(module)
        if module in parts or path is None or module.startswith(OUTSIDE_THE_METHOD):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        waiting.extend(_imports(tree))
        parts[module] = _code_text(tree)
    for module, names in METHOD_FUNCTIONS.items():
        path = _source_of(module)
        assert path is not None
        found = {
            node.name: node
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.FunctionDef) and node.name in names
        }
        assert found.keys() == set(names), f"A function of {module} was renamed: update METHOD_FUNCTIONS."
        parts.update({f"{module}.{name}": _code_text(node) for name, node in found.items()})
    return hashlib.sha256(repr(sorted(parts.items())).encode()).hexdigest()[:16]


def test_the_method_version_follows_the_code() -> None:
    """A change of the code behind the results asks for a decision."""
    present = (stored_results.NIGHT_RESULTS_VERSION, _method_digest())
    assert present == METHOD_DIGEST, (
        "The code that works out a night's results changed, and the library keeps those results. If a "
        "number, a text or a field of a result can differ, add one to NIGHT_RESULTS_VERSION in "
        f"stored_results.py. Then set METHOD_DIGEST in this file to (the version, {present[1]!r})."
    )


def test_the_digest_ignores_comments_and_sees_code() -> None:
    """Only a change of the code asks for a decision."""
    first = _code_text(ast.parse('"""Text."""\nLIMIT = 3.0  # why\n"""More."""\n'))
    assert first == _code_text(ast.parse("LIMIT  =  3.0\n"))
    assert first != _code_text(ast.parse("LIMIT = 3.1\n"))
