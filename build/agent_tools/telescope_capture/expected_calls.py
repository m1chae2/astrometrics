"""Purpose: List what the app asks of KStars, from the app's own code.

Description: `expected_calls` reads the source files that talk to Ekos and
collects every D-Bus method with its argument types, every property, every
option and every task of the closing queue. Nothing is written down by hand,
so the list cannot fall behind the code. `python expected_calls.py` prints it.
"""

import ast
import json
import sys
from pathlib import Path

__all__ = ["expected_calls"]

REPOSITORY = Path(__file__).resolve().parents[3]
#: The library whose files hold the calls to Ekos, tests left out.
FOLDER = "wayfindinglib"
#: The files that read options of KStars, and the constant that lists them.
OPTION_LISTS = {"ekos_dither": "_TYPES", "ekos_flip": "_OPTIONS", "standing_options": "_STANDING"}
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"


def _constants(tree: ast.Module) -> dict[str, object]:
    """Read a file's constants.

    Returns
    -------
    values : `dict` [`str`, `object`]
        The value of each name given a plain value at the top of the file.
    """
    values: dict[str, object] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name):
            try:
                values[statement.targets[0].id] = ast.literal_eval(statement.value)
            except ValueError:
                continue
    return values


def _value(node: ast.expr, names: dict[str, object]) -> object:
    """Work out an argument.

    Returns
    -------
    value : `object`
        Its value, or `None` when only a running program knows it.
    """
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.Tuple):
        return tuple(_value(item, names) for item in node.elts)
    if isinstance(node, ast.Subscript):
        whole = _value(node.value, names)
        if not isinstance(whole, tuple):
            return None
        if isinstance(node.slice, ast.Slice):
            return whole[: ast.literal_eval(node.slice.upper)]
        return whole[ast.literal_eval(node.slice)]
    return node.value if isinstance(node, ast.Constant) else None


def _arguments(call: ast.Call, names: dict[str, object]) -> list[object]:
    """Work out the arguments of a call, with ``*name`` written out.

    Returns
    -------
    values : `list`
        One value for each argument.
    """
    values: list[object] = []
    for argument in call.args:
        if isinstance(argument, ast.Starred):
            value = _value(argument.value, names)
            values += value if isinstance(value, tuple) else [None]
        else:
            values.append(_value(argument, names))
    return values


def expected_calls(repository: Path = REPOSITORY) -> dict[str, list]:
    """Collect what the app asks of KStars.

    Parameters
    ----------
    repository : `pathlib.Path`, optional
        The checkout to read.

    Returns
    -------
    expected : `dict` [`str`, `list`]
        ``methods`` as ``[path, interface, name, argument types]``,
        ``properties`` as ``[path, interface, name]``, ``options`` as names,
        and ``tasks`` as ``[name, [parameters]]``.

    Raises
    ------
    ValueError
        If a call in the code is written in a way this program cannot read,
        so that no call is left out in silence.
    """
    trees = {
        path: ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted((repository / FOLDER).rglob("*.py"))
        if "test" not in path.parts
    }
    shared: dict[str, object] = {}
    for tree in trees.values():
        shared.update({name: value for name, value in _constants(tree).items() if not name.startswith("_")})
    methods, properties, options, tasks = set(), set(), set(), {}

    for path, tree in trees.items():
        names = {**shared, **_constants(tree)}
        if path.stem in OPTION_LISTS:
            options.update(names[OPTION_LISTS[path.stem]])
        helpers = {
            inner
            for function in ast.walk(tree)
            if isinstance(function, ast.FunctionDef) and function.name in ("ask", "read_property")
            for inner in ast.walk(function)
        }
        for scope in ast.walk(tree):
            if isinstance(scope, ast.FunctionDef):
                names.update(_constants(ast.Module(body=scope.body, type_ignores=[])))
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call in helpers:
                continue
            kind, values = call.func.id, _arguments(call, names)
            if kind == "ask":
                tool, method, signature = values[0], values[1], values[2] if len(values) > 2 else ""
                values = ["org.kde.kstars", *(tool or (None, None)), method, signature]
                kind = "Call"
            elif kind == "read_property":
                properties.add((*(values[0] or (None, None)), values[1]))
            elif kind == "task" and path.stem == "dark_files":
                keys = [key.value for key in call.args[1].keys]
                tasks[values[0]] = sorted({*tasks.get(values[0], []), *keys})
            if kind != "Call":
                continue
            _destination, place, interface, method, *rest = values
            if interface == "org.freedesktop.DBus":
                continue  # the bus itself
            if interface == PROPERTIES_INTERFACE and method == "Set":
                # The interface and the name, then the value with its type.
                properties.add((place, *(_value(argument, names) for argument in call.args[-4:-2])))
            elif interface == PROPERTIES_INTERFACE:
                properties.add((place, *rest[1]))
            else:
                methods.add((place, interface, method, rest[0] if rest else ""))
    unread = [entry for entry in (*methods, *properties) if None in entry]
    if unread:
        raise ValueError(f"These calls cannot be read from the code: {unread}")
    return {
        "methods": [list(entry) for entry in sorted(methods)],
        "properties": [list(entry) for entry in sorted(properties)],
        "options": sorted(options),
        "tasks": [[name, parameters] for name, parameters in sorted(tasks.items())],
    }


if __name__ == "__main__":
    sys.stdout.write(json.dumps(expected_calls(), indent=1) + "\n")
