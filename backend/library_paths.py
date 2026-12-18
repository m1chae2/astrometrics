"""Purpose: Say which library calls a script may make through the backend.

Description: A script reaches the backend's own `Astrometrics` and
`Wayfinder` through ``app.astrometrics`` and ``app.wayfinder``. Each call
names a path such as ``processing.stacking.run``. This module holds the one
rule for which paths are allowed. The backend uses it to refuse a path
before anything runs, and the script's side uses it to list the names it
offers for tab completion, so both always agree.

A path is allowed when every step but the last is a public sub-API object
(an instance attribute, not starting with ``_``, whose class is in an
``astrometricslib.api`` or ``wayfindinglib.api`` module) and the last step is
a plain public method of the last object. Properties are never read: reading
one could connect a device or open a file. A method that would close the
backend's own resources is blocked by name (`BLOCKED_METHODS`). The module
uses only the Python standard library, so a script that imports the app
client loads none of the app.
"""

import types
from typing import Any

__all__ = [
    "BLOCKED_METHODS",
    "LIBRARIES",
    "LibraryPathError",
    "list_public_names",
    "resolve_public_method",
]

LIBRARIES = ("astrometrics", "wayfinder")
"""The two library objects a script can reach, by the name it uses."""

BLOCKED_METHODS: dict[str, str] = {
    "close": (
        "It stops the background work of the backend's own devices (the INDI process and the guide "
        "loop) for good; only the backend shuts them down."
    ),
}
"""Public methods of the libraries that a script cannot call, by method name,
with the reason. The backend owns these resources and ends them itself."""

_API_PACKAGES = ("astrometricslib.api", "wayfindinglib.api")
"""The modules whose classes are sub-APIs a script may walk into."""


class LibraryPathError(ValueError):
    """A path is not an allowed library call.

    Parameters
    ----------
    message : `str`
        Why the path is refused, in one sentence.
    blocked : `bool`, optional
        `True` if the method exists and is public but is blocked on
        purpose, `False` (default) if the path is simply not a public call.

    Attributes
    ----------
    blocked : `bool`
        Whether the refusal is the deliberate block.
    """

    def __init__(self, message: str, blocked: bool = False) -> None:
        """Keep the message and the kind of refusal."""
        super().__init__(message)
        self.blocked = blocked


def _is_sub_api(value: Any) -> bool:
    """Say whether an attribute value is a sub-API object.

    Parameters
    ----------
    value : `object`
        An attribute's value.

    Returns
    -------
    is_sub_api : `bool`
        `True` if its class is defined in a library ``api`` package.
    """
    return type(value).__module__.startswith(_API_PACKAGES)


def _sub_api_children(obj: Any) -> dict[str, Any]:
    """List the public sub-API objects held by an object.

    Parameters
    ----------
    obj : `object`
        A library object.

    Returns
    -------
    children : `dict` [`str`, `object`]
        Name to object, for each public instance attribute that is a
        sub-API. Properties are not read.
    """
    return {
        name: value
        for name, value in getattr(obj, "__dict__", {}).items()
        if not name.startswith("_") and _is_sub_api(value)
    }


def _method_names(obj: Any) -> list[str]:
    """List the public methods of an object that a script may call.

    Parameters
    ----------
    obj : `object`
        A library object.

    Returns
    -------
    names : `list` [`str`]
        Public plain methods of its class (and base classes), without the
        blocked ones, sorted.
    """
    names = set()
    for cls in type(obj).__mro__:
        if cls is object:
            continue
        for name, member in vars(cls).items():
            if (
                not name.startswith("_")
                and name not in BLOCKED_METHODS
                and isinstance(member, types.FunctionType)
            ):
                names.add(name)
    return sorted(names)


def list_public_names(obj: Any) -> list[str]:
    """List what a script can reach one step below an object.

    Parameters
    ----------
    obj : `object`
        A library object (the library itself or a sub-API).

    Returns
    -------
    names : `list` [`str`]
        The sub-API names and the callable method names, sorted.
    """
    return sorted({*_sub_api_children(obj), *_method_names(obj)})


def resolve_public_method(root: Any, path: str) -> Any:
    """Find the bound method a path names, if the path is allowed.

    Parameters
    ----------
    root : `object`
        The library object (`Astrometrics` or `Wayfinder`).
    path : `str`
        A dotted path of public names, such as ``"targets.get"`` or
        ``"control.mount.get_status"``.

    Returns
    -------
    method : `~collections.abc.Callable`
        The bound method.

    Raises
    ------
    LibraryPathError
        If the path is empty, a step starts with ``_``, a step is not a
        sub-API, the last step is not a plain public method, or the method
        is blocked (`BLOCKED_METHODS`).
    """
    steps = path.split(".") if isinstance(path, str) else []
    if not steps or any(not step or not step.isidentifier() or step.startswith("_") for step in steps):
        raise LibraryPathError(f"{path!r} is not a public library call: use dotted public names.")
    current = root
    for step in steps[:-1]:
        children = _sub_api_children(current)
        if step not in children:
            raise LibraryPathError(f"{path!r} is not a public library call: {step!r} is not a sub-API.")
        current = children[step]
    name = steps[-1]
    if name in BLOCKED_METHODS and any(
        isinstance(vars(cls).get(name), types.FunctionType) for cls in type(current).__mro__
    ):
        raise LibraryPathError(f"{path!r} is blocked. {BLOCKED_METHODS[name]}", blocked=True)
    if name not in _method_names(current):
        raise LibraryPathError(f"{path!r} is not a public library call: {name!r} is not a public method.")
    return getattr(current, name)
