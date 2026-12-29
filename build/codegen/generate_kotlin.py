"""Purpose: Generate the phone app's Kotlin types of the backend's answers.

Description: This writes one Kotlin file for the phone app (``android/``) from
the same descriptions as the desktop's TypeScript (`generate_types`): the
answers of the methods the phone calls, and the events it listens to. The
backend sends every field, so an answer without one is an error on the phone.

Run it with ``build/codegen/generate-types.sh``.
"""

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
from typing_extensions import is_typeddict

from backend.rpc_answers import FromLibrary
from backend.services.infrastructure.system_status_service import SystemState

GENERATED = "android/desktop/src/main/kotlin/desktop/wire/DesktopTypes.kt"
"""The file it writes, seen from the root of the repository."""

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
// Written by build/codegen/generate_kotlin.py.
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


def _fields(kind: Any) -> list[tuple[str, Any, bool, str]]:
    """List a class's fields.

    Returns
    -------
    fields : `list` [`tuple`]
        Each field's name, type, whether it is always sent, and comment. The
        backend sends every field of a model, also one with a default.
    """
    hints = get_type_hints(kind, include_extras=True) | desktop.FIELD_TYPE_OVERRIDES.get(kind.__name__, {})
    if is_typeddict(kind):
        comments = desktop._field_comments(kind)
        return [
            (name, hint, get_origin(hint) is not NotRequired, comments.get(name, ""))
            for name, hint in hints.items()
        ]
    found = []
    for name, field in kind.model_fields.items():
        if field.exclude is True:
            continue
        found.append((name, hints[name], True, field.description or ""))
    for name, computed in kind.model_computed_fields.items():
        found.append((name, computed.return_type, True, computed.description or ""))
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
    for name, hint, is_sent, comment in _fields(kind):
        kotlin = kotlin_type(hint)
        if not is_sent and not kotlin.endswith("?"):
            kotlin += "?"
        if comment:
            lines.append(f"    /** {' '.join(comment.split()).replace('*/', '* /')} */")
        property_name = _property_name(name)
        serial = "" if property_name == name else f'@SerialName("{name}") '
        end = "" if is_sent else " = null"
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
        pending.extend(found for _name, hint, _is_sent, _comment in _fields(kind) for found in _nested(hint))
    return "\n\n".join([HEADER.rstrip(), *(written[name] for name in sorted(written))]) + "\n"


if __name__ == "__main__":
    desktop.write_atomically(GENERATED, render())
    print(f"Successfully generated {GENERATED}")
