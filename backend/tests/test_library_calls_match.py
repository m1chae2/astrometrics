"""Purpose: Check that the backend calls the libraries as they are.

Description: The libraries decide what a call takes. The backend holds them
as plain objects, so no type checker sees a call with an argument that was
renamed. This test reads the backend's source instead. It finds each call such
as ``self.wayfinder.planner.sky.get_visibility(time=time)`` and compares its
arguments with the method itself. An input of an RPC method that is passed on
under its own name must also have a type the library accepts.
"""

import ast
import functools
import importlib
import inspect
import sys
import textwrap
import types
import typing
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from astrometricslib import Astrometrics
from backend.routers.rpc_router import HANDLERS
from backend.rpc_inputs import describe_inputs, handler_function
from wayfindinglib import Wayfinder

SERVICES = Path(__file__).resolve().parents[1] / "services"
ROOTS = {"astrometrics": Astrometrics, "_astrometrics": Astrometrics, "wayfinder": Wayfinder}


@functools.cache
def _part(owner: type, name: str) -> type | None:
    """Find the class of a part of a library object, without building it.

    Returns
    -------
    part : `type` or `None`
        `None` when the class sets no such part.
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(owner)))
    imported = {
        alias.asname or alias.name: line.module
        for line in ast.walk(tree)
        if isinstance(line, ast.ImportFrom)
        for alias in line.names
    }
    for line in ast.walk(tree):
        if not isinstance(line, ast.Assign | ast.AnnAssign) or not isinstance(line.value, ast.Call):
            continue
        targets = line.targets if isinstance(line, ast.Assign) else [line.target]
        made = line.value.func
        if isinstance(made, ast.Name) and any(
            isinstance(target, ast.Attribute) and target.attr == name for target in targets
        ):
            home = (
                importlib.import_module(imported[made.id])
                if made.id in imported
                else sys.modules[owner.__module__]
            )
            return getattr(home, made.id)
    return None


def _method(call: ast.Call) -> Any:
    """Find the library method that a call names.

    Returns
    -------
    method : `function` or `None`
        `None` for a call of something else.
    """
    names = ast.unparse(call.func).split(".")
    start = next((place for place, name in enumerate(names) if name in ROOTS), None)
    if start is None or not all(name.isidentifier() for name in names):
        return None
    owner: Any = ROOTS[names[start]]
    for name in names[start + 1 : -1]:
        owner = _part(owner, name)
        if owner is None:
            return None
    method = inspect.getattr_static(owner, names[-1], None)
    return method if inspect.isfunction(method) else None


def _calls(tree: ast.AST) -> Iterator[tuple[ast.Call, Any]]:
    """List the library calls in some source.

    Yields
    ------
    call, method : `tuple`
        The call and the library's method.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (method := _method(node)) is not None:
            yield node, method


def _members(kind: Any) -> set[Any]:
    """List the types a type allows, without `None`.

    Returns
    -------
    members : `set`
        The types.
    """
    if isinstance(kind, typing.TypeAliasType):
        return _members(kind.__value__)
    if typing.get_origin(kind) in (typing.Union, types.UnionType):
        return {member for item in typing.get_args(kind) for member in _members(item)}
    return set() if kind is type(None) else {kind}


def test_every_argument_exists_in_the_library() -> None:
    """A renamed or removed argument is found here, not at night."""
    wrong, seen = [], 0
    for path in sorted(SERVICES.rglob("*.py")):
        for call, method in _calls(ast.parse(path.read_text(encoding="utf-8"))):
            seen += 1
            signature = inspect.signature(method)
            given = {keyword.arg: None for keyword in call.keywords if keyword.arg}
            try:
                signature.bind_partial(
                    None, *(None for item in call.args if not isinstance(item, ast.Starred)), **given
                )
            except TypeError as error:
                wrong.append(f"{path.name}:{call.lineno} {ast.unparse(call.func)}: {error}")
    assert not wrong, "\n".join(wrong)
    # Fails when the calls are written in a way this test no longer finds.
    assert seen > 100


def test_an_input_passed_on_has_a_type_the_library_takes() -> None:
    """The library's type decides, and the backend may only narrow it."""
    seen = 0
    for name, service in HANDLERS.items():
        handler = handler_function(service)
        inputs = describe_inputs(handler).named
        for call, method in _calls(ast.parse(textwrap.dedent(inspect.getsource(handler)))):
            hints = typing.get_type_hints(method)
            for keyword in call.keywords:
                given = keyword.value.id if isinstance(keyword.value, ast.Name) else None
                if given not in inputs or given != keyword.arg:
                    continue
                seen += 1
                extra = _members(inputs[given].type) - _members(hints[given])
                # A whole number is a number.
                extra -= {int} if float in _members(hints[given]) else set()
                assert not extra, f"{name}: {ast.unparse(call.func)} does not take {given} as {extra}"
    assert seen > 10
