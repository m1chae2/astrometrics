"""Purpose: Stand-ins for the libraries' objects that run in the backend.

Description: A script that writes the library or drives the telescope cannot
do it in its own process, because the running backend is the only writer and
the only owner of the hardware. ``app.astrometrics`` and ``app.wayfinder`` (of
`backend.app_client.AstrometricsApp`) are `LibraryProxy` objects. They use the
library's own names::

    app = AstrometricsApp()
    app.astrometrics.targets.get("M 13")
    app.wayfinder.observatory.get_status(parts=["mount"])

Each attribute step only extends a path. Calling the last step sends the
path and the arguments to the backend (the ``library:call`` method), which
runs that method on its own `Astrometrics` or `Wayfinder`. The backend
refuses a path that is not a public library call (`backend.library_paths`).

What a script gets back is plain data, not the library's result models: a
model becomes a dictionary, a NumPy array a list. A call that may run long
(every pipeline under ``processing``) returns
``{"status", "jobId", "result"}``; follow a running one with
`AstrometricsApp.wait_for_job`. Arguments can be plain values, library models
(sent as JSON), paths and NumPy values.

Help in an editor: ``dir()``, ``help()`` and `inspect.signature` show the real
library's names, documentation and signatures. They are read from a local
`Astrometrics` or `Wayfinder`, built on the first such request. Nothing is
built to make a call. A type checker sees only a generic object: there is no
static completion, and a misspelled name is refused by the backend when the
call is made. The module uses only the Python standard library until help
is asked for.
"""

import datetime
import inspect
import os
from collections.abc import Callable
from typing import Any

from backend.library_paths import LIBRARIES, LibraryPathError, list_public_names, resolve_public_method

__all__ = ["LibraryProxy", "to_json_value"]

_PROXY_DOCUMENT = (
    "A stand-in for the library's object that runs each call in the backend. "
    "Use the library's own names; see the library's documentation."
)


def to_json_value(value: Any) -> Any:
    """Turn a call argument into data JSON can carry.

    Parameters
    ----------
    value : `object`
        A plain value, a library model, a sky position, a NumPy value or
        array, a date, a path, or lists and dictionaries of these.

    Returns
    -------
    data : `object`
        The same content as JSON-ready data. A model becomes a dictionary
        (its ``model_dump(mode="json")``), a sky position its
        ``ra_deg`` and ``dec_deg``, an array or NumPy number its
        ``tolist()``, a date its ISO text and a path its text.

    Raises
    ------
    TypeError
        If the value is of a kind that cannot be sent.
    """
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "icrs"):  # an astropy SkyCoord
        return {"ra_deg": float(value.icrs.ra.deg), "dec_deg": float(value.icrs.dec.deg)}
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, datetime.date | datetime.time):
        return value.isoformat()
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if isinstance(value, dict):
        return {str(key): to_json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_json_value(item) for item in value]
    raise TypeError(f"A {type(value).__name__} cannot be sent to the backend; use plain values or models.")


class _RealObjects:
    """Builds, once, the real library object that supplies a proxy's help.

    Parameters
    ----------
    library : `str`
        ``"astrometrics"`` or ``"wayfinder"``.
    """

    def __init__(self, library: str) -> None:
        """Remember which library; nothing is built yet."""
        self._library = library
        self._root: Any = None
        self._tried = False

    def root(self) -> Any:
        """Give the real library object, building it on the first request.

        Returns
        -------
        root : `object` or `None`
            A local `Astrometrics` or `Wayfinder`, or `None` if it cannot be
            built (for example, there are no settings on this computer).
        """
        if not self._tried:
            self._tried = True
            try:
                if self._library == "astrometrics":
                    from astrometricslib import Astrometrics

                    self._root = Astrometrics()
                else:
                    from wayfindinglib import Wayfinder

                    self._root = Wayfinder()
            except Exception:  # ruff: ignore[blind-except] -- help only: a failure leaves no names
                self._root = None
        return self._root


class _Documentation:
    """The ``__doc__`` of a proxy: the real method's or sub-API's text."""

    def __get__(self, proxy: LibraryProxy | None, owner: type | None = None) -> str | None:
        """Give the documentation of the real object the proxy stands for.

        Parameters
        ----------
        proxy : `LibraryProxy` or `None`
            The proxy asked, or `None` when asked of the class.
        owner : `type`, optional
            The class.

        Returns
        -------
        text : `str` or `None`
            The real object's documentation, or a general sentence.
        """
        if proxy is None:
            return _PROXY_DOCUMENT
        real = proxy._real()
        return (inspect.getdoc(real) if real is not None else None) or _PROXY_DOCUMENT


class LibraryProxy:
    """One step on the path of a library call, such as ``processing.stacking``.

    Parameters
    ----------
    call : `~collections.abc.Callable`
        Sends one call to the backend: ``call(library, path, args, kwargs)``
        returns the result.
    library : `str`
        ``"astrometrics"`` or ``"wayfinder"``.
    path : `str`, optional
        The dotted path so far. Empty for the library's own object.
    objects : `_RealObjects`, optional
        Shared by every step of one library; builds the help source once.
    """

    def __init__(
        self, call: Callable[..., Any], library: str, path: str = "", objects: _RealObjects | None = None
    ) -> None:
        """Keep the sender and the path so far.

        Raises
        ------
        ValueError
            If `library` is not ``"astrometrics"`` or ``"wayfinder"``.
        """
        if library not in LIBRARIES:
            raise ValueError(f"library must be one of: {', '.join(LIBRARIES)}.")
        self._send = call
        self._library = library
        self._path = path
        self._objects = objects or _RealObjects(library)

    def __getattr__(self, name: str) -> LibraryProxy:
        """Step to a child of this path.

        Parameters
        ----------
        name : `str`
            The sub-API or method name.

        Returns
        -------
        child : `LibraryProxy`
            The proxy for ``path.name``. Whether it is an allowed call is
            decided by the backend when the call is made.

        Raises
        ------
        AttributeError
            For a name that starts with an underscore.
        """
        if name.startswith("_"):
            raise AttributeError(name)
        path = f"{self._path}.{name}" if self._path else name
        return LibraryProxy(self._send, self._library, path, self._objects)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Run the library method this path names, in the backend.

        Parameters
        ----------
        *args, **kwargs
            The method's arguments.

        Returns
        -------
        result : `object`
            The method's result as plain data (see the module description).

        Raises
        ------
        TypeError
            If this is the library's own object, which is not callable, or
            an argument cannot be sent.
        """
        if not self._path:
            raise TypeError(f"app.{self._library} is not callable; call one of its methods.")
        return self._send(self._library, self._path, to_json_value(list(args)), to_json_value(dict(kwargs)))

    def _real(self) -> Any:
        """Find the real library object or method this path names.

        Returns
        -------
        real : `object` or `None`
            The object or bound method, or `None` if it cannot be found.
        """
        root = self._objects.root()
        if root is None:
            return None
        if not self._path:
            return root
        try:
            return resolve_public_method(root, self._path)
        except LibraryPathError:
            pass
        current = root
        for step in self._path.split("."):
            current = getattr(current, "__dict__", {}).get(step)
            if current is None:
                return None
        return current

    def __dir__(self) -> list[str]:
        """List the real library's names below this step, for tab completion.

        Returns
        -------
        names : `list` [`str`]
            The public sub-API and method names, or none if this step is a
            method or the library's help source is unavailable.
        """
        real = self._real()
        return list_public_names(real) if real is not None and not inspect.ismethod(real) else []

    @property
    def __signature__(self) -> inspect.Signature:
        """The real method's signature, for ``inspect.signature`` and editors.

        Returns
        -------
        signature : `inspect.Signature`
            The signature of the method this path names.

        Raises
        ------
        AttributeError
            If this step is not a method or its help source is unavailable.
        """
        real = self._real()
        if real is None or not inspect.ismethod(real):
            raise AttributeError("__signature__")
        return inspect.signature(real)

    def __repr__(self) -> str:
        """Show the path, such as ``<app.astrometrics.processing.stacking>``.

        Returns
        -------
        text : `str`
            The path.
        """
        return f"<app.{self._library}{'.' + self._path if self._path else ''}>"


LibraryProxy.__doc__ = _Documentation()  # type: ignore[assignment]
