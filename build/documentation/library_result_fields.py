"""Purpose: Sphinx extension that lists the fields of a library's results.

Description: A call on a public sub-API returns a model (a Python class with
typed fields) that the library keeps private. A script reads the fields by
name and never imports the class, so the API reference page lists the fields
and shows no import path. The ``library-result-fields`` directive finds every
private model that the calls of one library return, including the models
nested inside them, and writes one table of fields for each.

Usage in a page::

    .. library-result-fields:: astrometricslib
"""

import ast
import importlib
import inspect
import logging
import types
import typing
from typing import Any

from docutils import nodes
from docutils.statemachine import StringList
from pydantic import BaseModel
from sphinx.application import Sphinx
from sphinx.util.docutils import SphinxDirective

logger = logging.getLogger(__name__)

_PUBLIC_MODULES = {
    "astrometricslib": (
        "astrometricslib",
        "astrometricslib.arguments",
        "astrometricslib.exceptions",
        "astrometricslib.reports",
        "astrometricslib.jobs",
        "astrometricslib.drivers",
        "astrometricslib.parameters",
    ),
    "wayfindinglib": ("wayfindinglib", "wayfindinglib.exceptions", "wayfindinglib.reports"),
}
"""For each library, the root and the public modules."""

_SUB_API_CLASSES = {
    "astrometricslib": (
        ("astrometricslib", "TargetCatalog"),
        ("astrometricslib", "StellarCatalog"),
        ("astrometricslib", "ProcessingPipelines"),
        ("astrometricslib", "CalibrationCatalog"),
        ("astrometricslib", "Equipment"),
        ("astrometricslib", "QualityRecords"),
        ("astrometricslib", "Visualization"),
        ("astrometricslib.jobs", "Jobs"),
    ),
    "wayfindinglib": (
        ("wayfindinglib.api.observatory", "Observatory"),
        ("wayfindinglib.api.planner.packages", "PlannerPackages"),
        ("wayfindinglib.api.planner.observations", "PlannerObservations"),
        ("wayfindinglib.api.planner.sky", "PlannerSky"),
        ("wayfindinglib.api.planner.catalogs", "PlannerCatalogs"),
        ("wayfindinglib", "ObservationExecution"),
        ("wayfindinglib", "ObservationReview"),
        ("wayfindinglib.api.review", "ReviewNights"),
        ("wayfindinglib.api.review", "ReviewTargets"),
        ("wayfindinglib.api.review", "ReviewGuiding"),
        ("wayfindinglib.api.review", "ReviewPerformance"),
        ("wayfindinglib.api.review", "ReviewAlignment"),
        ("wayfindinglib.api.observatory.mount", "MountControl"),
        ("wayfindinglib.api.observatory.imaging", "ImagingControl"),
        ("wayfindinglib.api.observatory.guiding", "GuidingControl"),
        ("wayfindinglib.api.observatory.safety", "SafetyControl"),
        ("wayfindinglib.api.observatory.equipment", "EquipmentControl"),
        ("wayfindinglib.api.observatory.remote", "RemoteControl"),
    ),
}
"""For each library, the sub-API classes whose calls return the results."""

_MODEL_MODULES = {
    "astrometricslib": ("astrometricslib.models", "astrometricslib.pipelines", "astrometricslib.api"),
    "wayfindinglib": ("wayfindinglib.models", "wayfindinglib.api"),
}
"""For each library, the packages imported so every model class is known."""


def json_shape_of(annotation: Any) -> Any:
    """Find the astropy JSON shape an annotation carries, if any.

    The library's model package is private, so it is loaded by name here
    instead of being imported.

    Parameters
    ----------
    annotation : `Any`
        A field annotation, such as ``SkyCoordField``.

    Returns
    -------
    shape : `Any`
        The shape marker (it has a ``python_name``), or `None`.
    """
    fields = importlib.import_module("astrometricslib.models.astropy_fields")
    return fields.json_shape_of(annotation)


def _public_names(library: str) -> set[str]:
    """Collect the names a library offers publicly.

    Parameters
    ----------
    library : `str`
        ``astrometricslib`` or ``wayfindinglib``.

    Returns
    -------
    names : `set` [`str`]
        The names in ``__all__`` of the root and of every public module.
    """
    names: set[str] = set()
    for module_name in _PUBLIC_MODULES[library]:
        module = importlib.import_module(module_name)
        names.update(getattr(module, "__all__", ()))
    return names


def _known_models(library: str) -> dict[str, type[BaseModel]]:
    """Find every model class of a library by name.

    A call's return annotation can name a class that is only imported for type
    checkers, so the annotation is resolved against this table.

    Parameters
    ----------
    library : `str`
        ``astrometricslib`` or ``wayfindinglib``.

    Returns
    -------
    models : `dict` [`str`, `type` [`pydantic.BaseModel`]]
        The model classes, keyed by class name.
    """
    import pkgutil

    for package_name in _MODEL_MODULES[library]:
        package = importlib.import_module(package_name)
        for info in pkgutil.walk_packages(getattr(package, "__path__", []), package_name + "."):
            try:
                importlib.import_module(info.name)
            except ImportError, OSError, RuntimeError:  # a module that needs absent hardware code
                logger.debug("Skipped %s while listing result models", info.name)
    found: dict[str, type[BaseModel]] = {}
    pending = list(BaseModel.__subclasses__())
    while pending:
        cls = pending.pop()
        pending.extend(cls.__subclasses__())
        if cls.__module__.startswith(library):
            found.setdefault(cls.__name__, cls)
    return found


def _models_in(annotation: Any) -> list[type[BaseModel]]:
    """List the model classes an annotation names.

    Parameters
    ----------
    annotation : `Any`
        A resolved type annotation, such as ``list[Foo] | None``.

    Returns
    -------
    models : `list` [`type` [`pydantic.BaseModel`]]
        The model classes inside the annotation.
    """
    if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
        return [annotation]
    found: list[type[BaseModel]] = []
    for argument in typing.get_args(annotation):
        found.extend(_models_in(argument))
    return found


def _type_text(annotation: Any) -> str:
    """Write an annotation as plain text with no module path.

    Parameters
    ----------
    annotation : `Any`
        A resolved type annotation.

    Returns
    -------
    text : `str`
        For example ``list[Foo] | None``.
    """
    if annotation is type(None):
        return "None"
    shape = json_shape_of(annotation)
    if shape is not None:
        return shape.python_name
    if annotation is Ellipsis:
        return "..."
    arguments = typing.get_args(annotation)
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        return _type_text(arguments[0])
    if origin in (typing.Union, types.UnionType):
        return " | ".join(_type_text(argument) for argument in arguments)
    if origin is typing.Literal:
        return "one of " + ", ".join(repr(argument) for argument in arguments)
    if inspect.isclass(annotation):
        return annotation.__name__
    if origin is not None and arguments:
        name = getattr(origin, "__name__", str(origin))
        return f"{name}[{', '.join(_type_text(argument) for argument in arguments)}]"
    return str(annotation).replace("typing.", "")


def _return_models(method: Any, namespace: dict[str, Any]) -> list[type[BaseModel]]:
    """List the models a method returns.

    Parameters
    ----------
    method : `Callable`
        A public method of a sub-API.
    namespace : `dict` [`str`, `Any`]
        Names used to resolve annotations that only type checkers import.

    Returns
    -------
    models : `list` [`type` [`pydantic.BaseModel`]]
        The model classes in the return annotation.
    """
    try:
        annotation = typing.get_type_hints(method, localns=namespace).get("return")
    except NameError, TypeError, AttributeError:  # an annotation naming something absent
        return []
    return _models_in(annotation)


def _field_comments(model: type[BaseModel]) -> dict[str, str]:
    """Read the comment above each field in a model's source.

    Parameters
    ----------
    model : `type` [`pydantic.BaseModel`]
        The model class.

    Returns
    -------
    comments : `dict` [`str`, `str`]
        The comment text of each field that has one, keyed by field name. A
        string right after the field counts as well.
    """
    try:
        source_lines, _ = inspect.getsourcelines(model)
        tree = ast.parse(_dedent(source_lines))
    except OSError, TypeError, SyntaxError:
        return {}
    class_node = tree.body[0]
    if not isinstance(class_node, ast.ClassDef):
        return {}
    comments: dict[str, str] = {}
    body = class_node.body
    for index, node in enumerate(body):
        if not (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)):
            continue
        parts: list[str] = []
        line_index = node.lineno - 2
        while line_index >= 0 and source_lines[line_index].strip().startswith("#"):
            parts.insert(0, source_lines[line_index].strip().lstrip("#").strip())
            line_index -= 1
        following = body[index + 1] if index + 1 < len(body) else None
        if (
            isinstance(following, ast.Expr)
            and isinstance(following.value, ast.Constant)
            and isinstance(following.value.value, str)
        ):
            parts.append(" ".join(following.value.value.split()))
        if parts:
            comments[node.target.id] = " ".join(parts)
    return comments


def _attribute_docs(model: type[BaseModel]) -> dict[str, str]:
    """Read the Attributes and Parameters sections of a model's docstring.

    Parameters
    ----------
    model : `type` [`pydantic.BaseModel`]
        The model class.

    Returns
    -------
    docs : `dict` [`str`, `str`]
        The description of each documented attribute, keyed by name. A line
        such as ``a, b : float`` gives both names the same text. The base
        classes are read too; the nearest class wins.
    """
    from numpydoc.docscrape import NumpyDocString

    docs: dict[str, str] = {}
    for cls in reversed(model.__mro__):
        if cls is BaseModel or not issubclass(cls, BaseModel) or not cls.__doc__:
            continue
        try:
            parsed = NumpyDocString(inspect.cleandoc(cls.__doc__))
        except ValueError, TypeError:
            continue
        for parameter in [*parsed["Parameters"], *parsed["Attributes"]]:
            text = " ".join(" ".join(parameter.desc).split())
            if not text:
                continue
            for name in parameter.name.split(","):
                docs[name.strip()] = text
    return docs


def _dedent(source_lines: list[str]) -> str:
    """Join source lines and remove the common indentation.

    Parameters
    ----------
    source_lines : `list` [`str`]
        The lines of a class.

    Returns
    -------
    source : `str`
        The class source, ready for ``ast.parse``.
    """
    import textwrap

    return textwrap.dedent("".join(source_lines))


def _summary(model: type[BaseModel]) -> str:
    """Take the first paragraph of a model's docstring.

    Parameters
    ----------
    model : `type` [`pydantic.BaseModel`]
        The model class.

    Returns
    -------
    summary : `str`
        The paragraph on one line, or an empty string.
    """
    doc = inspect.getdoc(model) or ""
    if doc.startswith("Usage docs:") or doc.startswith("!!! abstract"):
        return ""
    return " ".join(doc.split("\n\n")[0].split())


def _cell(text: str) -> str:
    """Make text safe for one table cell.

    Parameters
    ----------
    text : `str`
        The cell text.

    Returns
    -------
    cell : `str`
        The text on one line, with backticks closed off from the markup.
    """
    return " ".join(text.split())


def collect_result_models(library: str) -> list[type[BaseModel]]:
    """Find the private models that the calls of a library return.

    Parameters
    ----------
    library : `str`
        ``astrometricslib`` or ``wayfindinglib``.

    Returns
    -------
    models : `list` [`type` [`pydantic.BaseModel`]]
        Each private model once, sorted by name. A model the library offers
        publicly is left out, because the module sections document it. The
        models nested inside the fields of a returned model are included.
    """
    public = _public_names(library)
    namespace: dict[str, Any] = dict(_known_models(library))
    queue: list[type[BaseModel]] = []
    for module_name, class_name in _SUB_API_CLASSES[library]:
        sub_api = getattr(importlib.import_module(module_name), class_name)
        module_namespace = {**vars(importlib.import_module(sub_api.__module__)), **namespace}
        for name, member in inspect.getmembers(sub_api, callable):
            if name.startswith("_"):
                continue
            queue.extend(_return_models(member, module_namespace))
    seen: dict[str, type[BaseModel]] = {}
    while queue:
        model = queue.pop()
        if model.__name__ in seen:
            continue
        seen[model.__name__] = model
        for field in model.model_fields.values():
            queue.extend(_models_in(field.annotation))
    return sorted(
        (model for name, model in seen.items() if name not in public),
        key=lambda model: model.__name__.lower(),
    )


def _field_hints(model: type[BaseModel]) -> dict[str, Any]:
    """Read a model's field annotations, keeping the `Annotated` markers.

    Parameters
    ----------
    model : `type` [`pydantic.BaseModel`]
        The model class.

    Returns
    -------
    hints : `dict` [`str`, `Any`]
        Field name to annotation, with astropy field markers intact (pydantic
        removes them from ``model_fields``). Empty when the annotations
        cannot be resolved.
    """
    try:
        return typing.get_type_hints(model, include_extras=True)
    except NameError, TypeError, AttributeError:  # an annotation naming something absent
        return {}


def _holds_table(annotation: Any) -> bool:
    """Say whether an annotation is a table type (`QTable` or `TimeSeries`).

    Parameters
    ----------
    annotation : `Any`
        A field annotation, possibly ``X | None``.

    Returns
    -------
    holds_table : `bool`
        True when the annotation, or a member of its union, is a table field.
    """
    shape = json_shape_of(annotation)
    if shape is not None:
        return shape.python_name in ("QTable", "TimeSeries")
    return any(_holds_table(argument) for argument in typing.get_args(annotation))


def _column_tables(model: type[BaseModel], hints: dict[str, Any]) -> list[str]:
    """Write a column table for each table field a model declares columns of.

    A model declares its columns in the class variable ``table_columns``
    (see `AstropyRecord`): field name to rows of ``(name, unit, meaning)``.

    Parameters
    ----------
    model : `type` [`pydantic.BaseModel`]
        The model class.
    hints : `dict` [`str`, `Any`]
        The model's field annotations with the astropy markers.

    Returns
    -------
    lines : `list` [`str`]
        A rubric and a table of columns for each table field that has
        declared columns, in field order. Empty when there is none.
    """
    declared = getattr(model, "table_columns", {})
    lines: list[str] = []
    for name in model.model_fields:
        if not _holds_table(hints.get(name)) or name not in declared:
            continue
        lines += [
            f".. rubric:: {model.__name__}.{name} columns",
            "",
            ".. list-table::",
            "   :header-rows: 1",
            "   :widths: 22 18 60",
            "",
            "   * - Column",
            "     - Unit",
            "     - Meaning",
        ]
        for column, unit, meaning in declared[name]:
            lines += [
                f"   * - ``{column}``",
                f"     - {_cell(unit) or '(none)'}",
                f"     - {_cell(meaning)}",
            ]
        lines.append("")
    return lines


def render_model(model: type[BaseModel]) -> list[str]:
    """Write the reStructuredText for one model's fields.

    Parameters
    ----------
    model : `type` [`pydantic.BaseModel`]
        The model class.

    Returns
    -------
    lines : `list` [`str`]
        A rubric with the model's summary, then a table with one row per field.
        The class's module is not shown.
    """
    lines = [f".. rubric:: {model.__name__}", "", _summary(model) or "", ""]
    comments = {**_attribute_docs(model), **_field_comments(model)}
    hints = _field_hints(model)
    if not model.model_fields:
        return [*lines, "This result has no fields of its own.", ""]
    lines += [
        ".. list-table::",
        "   :header-rows: 1",
        "   :widths: 22 28 50",
        "",
        "   * - Field",
        "     - Type",
        "     - Meaning",
    ]
    for name, field in model.model_fields.items():
        meaning = field.description or comments.get(name, "")
        lines += [
            f"   * - ``{name}``",
            f"     - ``{_cell(_type_text(hints.get(name, field.annotation)))}``",
            f"     - {_cell(meaning)}",
        ]
    lines.append("")
    return lines + _column_tables(model, hints)


_INTRODUCTION = (
    "A call returns a result model. The model classes are private, so this section",
    "shows no import path: read the fields by name from what the call returns. A",
    "result that the package root or one of the public modules above documents is",
    "not repeated here.",
    "",
)


class LibraryResultFields(SphinxDirective):
    """List the fields of every private result model of one library."""

    required_arguments = 1
    has_content = False

    def run(self) -> list[nodes.Node]:
        """Write one field table for each result model.

        Returns
        -------
        result : `list` [`docutils.nodes.Node`]
            The parsed tables, or an error node when the library is unknown.
        """
        library = self.arguments[0]
        if library not in _PUBLIC_MODULES:
            return [self.state_machine.reporter.error(f"Unknown library {library!r}", line=self.lineno)]
        lines: list[str] = list(_INTRODUCTION)
        for model in collect_result_models(library):
            lines += render_model(model)
        container = nodes.container()
        self.state.nested_parse(StringList(lines, source=self.get_source_info()[0]), 0, container)
        return list(container.children)


def setup(app: Sphinx) -> dict[str, Any]:
    """Register the ``library-result-fields`` directive.

    Parameters
    ----------
    app : `sphinx.application.Sphinx`
        The running Sphinx application.

    Returns
    -------
    metadata : `dict`
        Sphinx extension metadata (version and parallel-safety flags).
    """
    app.add_directive("library-result-fields", LibraryResultFields)
    return {"version": "0.1", "parallel_read_safe": True, "parallel_write_safe": True}
