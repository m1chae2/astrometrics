"""Purpose: Generate the phone app's Kotlin types of the backend's answers.

Description: The phone app lives in a repository of its own. This writes one
Kotlin file for it from the same descriptions as the desktop's TypeScript
(`generate_types`): the answers of the methods the phone calls, and the
events it listens to. A field that is always sent has no default, so an answer
without it is an error on the phone.

Run it with the file to write::

    python build/codegen/generate_kotlin.py <phone app>/DesktopTypes.kt
"""

import json
import sys
import types
from datetime import date, datetime
from enum import Enum
from typing import (
    Annotated,
    Any,
    Literal,
    NotRequired,
    TypeAliasType,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

import generate_types as desktop
from pydantic import BaseModel
from pydantic_core import PydanticUndefined
from typing_extensions import is_typeddict

from backend.rpc_answers import FromLibrary
from backend.services.infrastructure.system_status_service import SystemState

METHODS = (
    "analysis:analyze_image",
    "analysis:cancel",
    "analysis:get_stack_identification",
    "handoff:get_state",
    "images:convert_fits",
    "images:last",
    "images:list_pictures",
    "jobs:query",
    "observatory:get_source",
    "observatory:safety_status",
    "plan:current_schedule",
    "processing:cancel",
    "processing:stack",
    "target:get",
    "target:get_camera_index",
)
"""The calls whose answers the phone reads."""

EVENTS = (SystemState,)
"""What the phone reads of the events."""

HEADER = """// Purpose: The desktop's answers as Kotlin types. Generated: do not edit.
// Written by build/codegen/generate_kotlin.py of the Astrometrics repository.
@file:Suppress("ktlint", "MaxLineLength", "LongParameterList")

package org.astrometrics.remote.desktop.wire

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
"""

_KEYWORDS = {"object", "in", "is", "when", "val", "var", "fun", "class", "interface", "typealias"}


def kotlin_type(kind: Any) -> str:
    """Give the Kotlin type of a Python type.

    Parameters
    ----------
    kind : `Any`
        The annotation.

    Returns
    -------
    name : `str`
        The Kotlin type. A choice of words is a ``String``, because a later
        backend may know more words. What has no one shape is a
        ``JsonElement``.
    """
    if isinstance(kind, TypeAliasType):
        return kotlin_type(kind.__value__)
    origin, args = get_origin(kind), get_args(kind)
    if origin is NotRequired:
        return kotlin_type(args[0])
    if origin is Annotated:
        return kotlin_type(desktop.library_type(args[1]) if isinstance(args[1], FromLibrary) else args[0])
    if origin in (Union, types.UnionType):
        members = {kotlin_type(item) for item in args if item is not type(None)}
        name = members.pop() if len(members) == 1 else "JsonElement"
        return f"{name}?" if type(None) in args and not name.endswith("?") else name
    if origin is Literal:
        return "String?" if None in args else "String"
    if origin in (list, set, frozenset) or (origin is tuple and args[-1] is Ellipsis):
        return f"List<{kotlin_type(args[0])}>"
    if origin is dict:
        return f"Map<String, {kotlin_type(args[1])}>"
    if isinstance(kind, type):
        if is_typeddict(kind) or issubclass(kind, BaseModel):
            return kind.__name__
        if issubclass(kind, bool):
            return "Boolean"
        if issubclass(kind, (str, Enum, datetime, date)):
            return "String"
        if issubclass(kind, int):
            return "Long"
        if issubclass(kind, float):
            return "Double"
    return "JsonElement"


def _property_name(name: str) -> str:
    """Write a field's name the way Kotlin does.

    Returns
    -------
    name : `str`
        Such as ``frameCount`` for ``frame_count``.
    """
    first, *others = name.split("_")
    joined = first + "".join(part.capitalize() for part in others)
    return f"`{joined}`" if joined in _KEYWORDS else joined


def _default(kotlin: str, default: Any) -> str | None:
    """Write a field's default value.

    Returns
    -------
    text : `str` or `None`
        `None` when the default cannot be written, so the field is required.
    """
    if default is None:
        return "null" if kotlin.endswith("?") else None
    if isinstance(default, Enum):
        default = default.value
    if isinstance(default, str | bool):
        return json.dumps(default).replace("$", "\\$")
    if isinstance(default, int | float):
        return repr(float(default)) if kotlin.startswith("Double") else str(default)
    if default == [] or default == ():
        return "emptyList()"
    return "emptyMap()" if default == {} else None


def _fields(kind: Any) -> list[tuple[str, Any, str | None, str]]:
    """List a class's fields.

    Returns
    -------
    fields : `list` [`tuple`]
        Each field's name, type, default as text and comment.
    """
    hints = get_type_hints(kind, include_extras=True) | desktop.FIELD_TYPE_OVERRIDES.get(kind.__name__, {})
    if is_typeddict(kind):
        comments = desktop._field_comments(kind)
        return [
            (name, hint, "null" if get_origin(hint) is NotRequired else None, comments.get(name, ""))
            for name, hint in hints.items()
        ]
    found = []
    for name, field in kind.model_fields.items():
        if field.exclude is True:
            continue
        default = field.default_factory() if field.default_factory is not None else field.default
        text = None if default is PydanticUndefined else _default(kotlin_type(hints[name]), default)
        found.append((name, hints[name], text, field.description or ""))
    for name, computed in kind.model_computed_fields.items():
        found.append((name, computed.return_type, None, computed.description or ""))
    return found


def _nested(kind: Any) -> list[Any]:
    """List the classes a type names.

    Returns
    -------
    classes : `list` [`type`]
        Each `TypedDict` and model in it.
    """
    if isinstance(kind, TypeAliasType):
        return _nested(kind.__value__)
    if get_origin(kind) is Annotated and isinstance(get_args(kind)[1], FromLibrary):
        return _nested(desktop.library_type(get_args(kind)[1]))
    if is_typeddict(kind) or (isinstance(kind, type) and issubclass(kind, BaseModel)):
        return [kind]
    return [found for item in get_args(kind) for found in _nested(item)]


def generate_class(kind: Any) -> str:
    """Write one class.

    Parameters
    ----------
    kind : `type`
        A `TypedDict` or a model.

    Returns
    -------
    text : `str`
        The Kotlin data class.
    """
    summary = " ".join((kind.__doc__ or kind.__name__).strip().split("\n\n")[0].split())
    lines = [f"/** {summary} */", "@Serializable", f"data class {kind.__name__}("]
    for name, hint, default, comment in _fields(kind):
        kotlin = kotlin_type(hint)
        if default == "null" and not kotlin.endswith("?"):
            kotlin += "?"
        if comment:
            lines.append(f"    /** {' '.join(comment.split()).replace('*/', '* /')} */")
        property_name = _property_name(name)
        serial = "" if property_name == name else f'@SerialName("{name}") '
        end = "" if default is None else f" = {default}"
        lines.append(f"    {serial}val {property_name}: {kotlin}{end},")
    lines.append(")")
    return "\n".join(lines)


def render() -> str:
    """Write the whole file.

    Returns
    -------
    text : `str`
        The Kotlin source.
    """
    pending: list[Any] = [kind for method in METHODS for kind in _nested(desktop.answer_type(method))]
    pending.extend(EVENTS)
    written: dict[str, str] = {}
    while pending:
        kind = pending.pop(0)
        if kind.__name__ in written:
            continue
        written[kind.__name__] = generate_class(kind)
        pending.extend(
            found for _name, hint, _default_text, _comment in _fields(kind) for found in _nested(hint)
        )
    return "\n\n".join([HEADER.rstrip(), *(written[name] for name in sorted(written))]) + "\n"


if __name__ == "__main__":
    desktop.write_atomically(sys.argv[1], render())
    print(f"Wrote {sys.argv[1]}")
