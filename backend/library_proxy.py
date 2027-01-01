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

A script gives a call the same arguments as the library itself takes, and gets
the same kind of result. The answer comes as JSON and is built again as the
type the library's method declares. A target or star is read from the
library the app uses, so its frames, light curve and spectra can be read as
usual. A
picture (a Matplotlib figure) cannot be sent: make it with the library
itself. A call that runs long, such as a stack, returns when it is done.

Help in an editor: ``dir()``, ``help()`` and `inspect.signature` show the real
library's names, documentation and signatures. They are read from a local
`Astrometrics` or `Wayfinder`, built on the first such request. Nothing is
built to make a call. A type checker sees only a generic object: there is no
static completion, and a misspelled name is refused by the backend when the
call is made. The module uses only the Python standard library until help
is asked for or a result is built.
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


_SUBJECT_IDS = {"Target": "id", "StellarObject": "id", "JobSummary": "id", "Stack": "stacked_image"}
"""The library's records that the backend looks up, and the field that names
each."""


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
        ``ra_deg`` and ``dec_deg``, a number with a unit its ``value`` and
        ``unit``, an array or NumPy number its ``tolist()``, a date its ISO
        text and a path its text. A target, stack, star or job is sent as
        its id, because the backend uses its own record of it.

    Raises
    ------
    TypeError
        If the value is of a kind that cannot be sent.
    """
    if value is None or isinstance(value, bool | int | float | str):
        return value
    id_field = _SUBJECT_IDS.get(type(value).__name__)
    if id_field is not None and hasattr(value, "model_dump"):
        marked = {"subject": type(value).__name__, "id": getattr(value, id_field)}
        # A stack made with ``save=False`` is in no library, so its target is
        # needed too.
        return marked | ({"target_id": value.target_id} if type(value).__name__ == "Stack" else {})
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "icrs"):  # an astropy SkyCoord
        return {"ra_deg": float(value.icrs.ra.deg), "dec_deg": float(value.icrs.dec.deg)}
    if hasattr(value, "unit") and hasattr(value, "to_value"):  # an astropy Quantity
        return {"value": to_json_value(value.value), "unit": value.unit.to_string()}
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
    app_folders : `~collections.abc.Callable`, optional
        Gives the folders of the library that the app uses, by the name of
        their setting.
    """

    def __init__(self, library: str, app_folders: Callable[[], dict[str, str]] | None = None) -> None:
        """Remember which library; nothing is built yet."""
        self._library = library
        self._app_folders = app_folders
        self._app_library: Any = None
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
            except Exception:  # ruff: ignore[catch-exception-or-base-exception] -- help only: a failure leaves no names
                self._root = None
        return self._root

    def app_library(self) -> Any:
        """Give the library that the app uses, to read results from.

        With the simulator the app works on a copy, so this opens the app's
        own folders and not those of the script's settings. The folders are
        changed for this object only and never saved.

        Returns
        -------
        library : `~astrometricslib.Astrometrics` or `None`
            `None` when the app's folders are not known.
        """
        if self._app_library is None and self._app_folders is not None:
            from astrometricslib import AppConfiguration, Astrometrics

            configuration = AppConfiguration()
            for name, folder in self._app_folders().items():
                configuration.app_config.set("Image Library", name, folder)
            self._app_library = Astrometrics(configuration)
        return self._app_library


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
    app_folders : `~collections.abc.Callable`, optional
        Gives the folders of the library that the app uses, by the name of
        their setting.
    """

    def __init__(
        self,
        call: Callable[..., Any],
        library: str,
        path: str = "",
        objects: _RealObjects | None = None,
        app_folders: Callable[[], dict[str, str]] | None = None,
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
        self._objects = objects or _RealObjects(library, app_folders)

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
            The method's result, of the type the library declares.

        Raises
        ------
        TypeError
            If this is the library's own object, which is not callable, or
            an argument cannot be sent.
        """
        if not self._path:
            raise TypeError(f"app.{self._library} is not callable; call one of its methods.")
        answer = self._send(self._library, self._path, to_json_value(list(args)), to_json_value(dict(kwargs)))
        return self._as_library_result(answer)

    def _as_library_result(self, answer: Any) -> Any:
        """Build the library's result again from the plain data of an answer.

        Parameters
        ----------
        answer : `object`
            The data.

        Returns
        -------
        result : `object`
            The result, as the type the library's method declares. The data
            as it is when the method cannot be found here.

        Raises
        ------
        TypeError
            If the result is a picture.
        """
        if answer is None or isinstance(answer, bool | int | float):
            return answer
        method = self._real()
        if method is None:
            return answer
        import typing

        from pydantic import TypeAdapter
        from pydantic.errors import PydanticSchemaGenerationError

        from astrometricslib import StellarObject, Target

        try:
            result = TypeAdapter(typing.get_type_hints(method)["return"]).validate_python(answer)
        except PydanticSchemaGenerationError as error:
            raise TypeError(
                f"{self._path} makes a picture, which cannot come through the app. "
                "Make it with the library itself."
            ) from error
        library = self._objects.app_library() if isinstance(result, Target | StellarObject) else None
        if library is None:
            return result
        # These two read their frames, light curve and spectra when asked.
        if isinstance(result, Target):
            return library.targets.get(result.id) or result
        return library.stars.get(result.id) or result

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
