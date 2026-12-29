"""Purpose: Run a script's library call on the backend's own library objects.

Description: The backend is the only writer of the library and the only
owner of the hardware. A script in VS Code therefore does not write or drive
the telescope in its own process. It sends each such call here, through the
``library:call`` RPC method, as a library name (``astrometrics`` or
``wayfinder``), a dotted path such as ``processing.stacking.run`` and the
call's arguments as JSON. `LibraryCallService` finds the method on the
backend's `Astrometrics` or `Wayfinder` and runs it there, so the sequencer,
the safety checks and the screens see the call.

Only public library calls run. `backend.library_paths` decides which paths
are allowed: every step must be a public name, the steps before the last must
be sub-API objects and the last a plain method. A method that would close the
backend's own resources is blocked.

What crosses the wire:

* Arguments are JSON. Each is checked against the method's type hint, so a
  model sent as a dictionary becomes the model, and a target, star or job
  sent as an id, or a stack sent as its path, becomes the object it names.
  A sky position and a number with a unit arrive as astropy's own objects.
* The result is plain data (models become dictionaries, NumPy values lists
  and numbers), the same conversion every RPC result gets.
* A call that may run long (a method marked ``background_job``, and every
  pipeline under ``processing``) runs as a background job: the reply is
  ``{"status", "job_id", "result"}`` with the result if the job ended within
  a few seconds, else ``"status": "running"``. Follow the job with
  ``jobs:query`` or read it with ``astrometrics.jobs``.
"""

import asyncio
import inspect
import logging
import typing
from collections.abc import Callable, Collection, Sequence
from typing import Any, Literal

from astropy.coordinates import SkyCoord
from astropy.units import Quantity
from pydantic import BaseModel, TypeAdapter
from pydantic.errors import PydanticSchemaGenerationError

from astrometricslib import Camera, JobSummary, Stack, StellarObject, Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError, PermissionDeniedError
from astrometricslib.jobs import run_as_background_job
from backend.library_paths import LIBRARIES, LibraryPathError, resolve_public_method
from backend.services.subject_resolver import SubjectResolver

logger = logging.getLogger(__name__)

BACKGROUND_PATH_PREFIXES = ("processing.",)
"""Paths that always run as a background job, because the pipelines under
them run for minutes. They record their own job."""

DEFAULT_GRACE_SECONDS = 5.0
"""How long a background call is waited for before the reply gives its job."""

READ_NAME_PREFIXES = (
    "get",
    "query",
    "count",
    "check",
    "list",
    "find",
    "plot",
    "render",
    "predict",
    "resolve",
)
"""A method whose name starts with one of these only reads. Any other call
tells the app that library data may have changed."""

_SUBJECT_KINDS = (Target, Stack, StellarObject, Camera, JobSummary)
"""The types a script may send as an id; `SubjectResolver` looks them up."""


class LibraryCallService:
    """Runs public library calls for scripts on the backend's library objects.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The backend's science library.
    wayfinder : `Wayfinder`
        The backend's observatory library.
    announce : `~collections.abc.Callable`, optional
        Called as ``announce(domain, reason)`` after a call that may have
        changed data, so the app's screens read it again. Nothing is
        announced when omitted.
    on_plan_write : `~collections.abc.Callable`, optional
        Called after a call that may have changed the plan of a night, so
        that every app reads it again at once.
    """

    def __init__(
        self,
        astrometrics: Any,
        wayfinder: Any,
        announce: Callable[[str, str], None] | None = None,
        on_plan_write: Callable[[], None] | None = None,
    ) -> None:
        """Keep the library objects a call can reach."""
        self._roots = {"astrometrics": astrometrics, "wayfinder": wayfinder}
        self._subjects = SubjectResolver(astrometrics)
        self._announce = announce
        self._on_plan_write = on_plan_write

    def call(
        self,
        library: Literal["astrometrics", "wayfinder"],
        path: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
    ) -> Any:
        """Run one public library method.

        Parameters
        ----------
        library : `str`
            ``"astrometrics"`` or ``"wayfinder"``.
        path : `str`
            The dotted path of the method below that object, such as
            ``"targets.get"`` or ``"observatory.get_status"``.
        args : `list`, optional
            The positional arguments, as JSON values.
        kwargs : `dict`, optional
            The keyword arguments, as JSON values.

        Returns
        -------
        result : `~typing.Any`
            What the method returns (the RPC layer turns it into plain
            data). For a call that runs as a background job, a dictionary
            with ``status`` (``"completed"`` or ``"running"``), ``job_id``
            and, once finished, ``result``.

        Raises
        ------
        InvalidArgumentError
            If the library name or the path is not allowed, or an argument
            does not fit the method.
        PermissionDeniedError
            If the method is one the backend blocks.
        """
        if library not in LIBRARIES:
            raise InvalidArgumentError(
                f"library must be one of: {', '.join(LIBRARIES)}.", details={"library": library}
            )
        try:
            method = resolve_public_method(self._roots[library], path)
        except LibraryPathError as error:
            details = {"library": library, "path": path}
            if error.blocked:
                raise PermissionDeniedError(str(error), details=details) from error
            raise InvalidArgumentError(str(error), details=details) from error
        arguments = self._bind(method, path, list(args or []), dict(kwargs or {}))
        background = self._background_grace(method, path)
        if background is None:
            result = self._run(method, arguments)
            self._announce_if_changed(library, path)
            return result
        outcome = run_as_background_job(
            lambda: self._run(method, arguments),
            grace_period_seconds=background,
            follow_hint="follow it with jobs:query using this job id",
        )
        if "result" in outcome:
            self._announce_if_changed(library, path)
            return {"status": "completed", **outcome}
        # A start that is still going stored the schedule already.
        if (library, path) == ("wayfinder", "observatory.start"):
            self._announce_if_changed(library, path)
        return outcome

    @staticmethod
    def _background_grace(method: Callable[..., Any], path: str) -> float | None:
        """Say if a call runs as a background job, and how long to wait.

        Parameters
        ----------
        method : `~collections.abc.Callable`
            The bound method.
        path : `str`
            Its path.

        Returns
        -------
        grace_seconds : `float` or `None`
            The seconds to wait for the result before answering with the
            job, or `None` if the call runs to its end in the request.
        """
        marked = getattr(method, "__background_job_grace_period__", None)
        if marked is not None:
            return float(marked)
        if path.startswith(BACKGROUND_PATH_PREFIXES):
            return DEFAULT_GRACE_SECONDS
        return None

    @staticmethod
    def _run(method: Callable[..., Any], arguments: inspect.BoundArguments) -> Any:
        """Call the method; a coroutine runs in an event loop of its own.

        Parameters
        ----------
        method : `~collections.abc.Callable`
            The bound method.
        arguments : `inspect.BoundArguments`
            The checked arguments.

        Returns
        -------
        result : `~typing.Any`
            What the method returns.
        """
        if inspect.iscoroutinefunction(method):
            return asyncio.run(method(*arguments.args, **arguments.kwargs))
        return method(*arguments.args, **arguments.kwargs)

    def _announce_if_changed(self, library: str, path: str) -> None:
        """Tell the app that data may have changed, unless the call only reads.

        Parameters
        ----------
        library : `str`
            ``"astrometrics"`` or ``"wayfinder"``.
        path : `str`
            The path that ran.
        """
        if path.rsplit(".", 1)[-1].startswith(READ_NAME_PREFIXES):
            return
        is_plan = path.startswith("planner.") or path == "observatory.start"
        if library == "wayfinder" and is_plan and self._on_plan_write is not None:
            self._on_plan_write()
        if self._announce is not None:
            self._announce("jobs", f"library:call {path}")

    def _bind(
        self, method: Callable[..., Any], path: str, args: list[Any], kwargs: dict[str, Any]
    ) -> inspect.BoundArguments:
        """Check the arguments against the method's signature and type hints.

        Parameters
        ----------
        method : `~collections.abc.Callable`
            The bound method.
        path : `str`
            Its path, for messages.
        args : `list` [`~typing.Any`]
            Positional arguments from JSON.
        kwargs : `dict` [`str`, `~typing.Any`]
            Keyword arguments from JSON.

        Returns
        -------
        arguments : `inspect.BoundArguments`
            The arguments with each value converted to its declared type.

        Raises
        ------
        InvalidArgumentError
            If the arguments do not fit the signature or a value does not
            fit its type.
        """
        try:
            bound = inspect.signature(method).bind(*args, **kwargs)
        except TypeError as error:
            raise InvalidArgumentError(f"{path}: {error}", details={"path": path}) from error
        try:
            hints = typing.get_type_hints(method)
        except NameError, TypeError, AttributeError:
            logger.debug("Type hints of %s cannot be read; its arguments pass as sent.", path)
            hints = {}
        # The record a change is made to, as in ``update(record, **changes)``.
        record: BaseModel | None = None
        for name, value in list(bound.arguments.items()):
            kind = inspect.signature(method).parameters[name].kind
            if kind == inspect.Parameter.VAR_KEYWORD and record is not None:
                bound.arguments[name] = self._convert_fields(path, record, value)
                continue
            hint = hints.get(name)
            if hint is None or value is None:
                continue
            if kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            bound.arguments[name] = self._convert(path, name, hint, value)
            if record is None and isinstance(bound.arguments[name], BaseModel):
                record = bound.arguments[name]
        return bound

    def _convert_fields(self, path: str, record: BaseModel, changes: dict[str, Any]) -> dict[str, Any]:
        """Turn the new values of a record's fields into the fields' types.

        Parameters
        ----------
        path : `str`
            The method's path, for messages.
        record : `~pydantic.BaseModel`
            The record that is changed.
        changes : `dict` [`str`, `~typing.Any`]
            New values by name, as sent.

        Returns
        -------
        converted : `dict` [`str`, `~typing.Any`]
            The same names. A list sent for a field of the record holds the
            records of that field, not plain dictionaries. A name that is no
            field of the record is left for the method to judge. A value that
            does not fit its field is refused as `_convert` refuses it.
        """
        fields = type(record).model_fields
        converted = dict(changes)
        for name, value in changes.items():
            if name in fields and isinstance(value, list | dict | str):
                converted[name] = self._convert(path, name, fields[name].annotation, value)
        return converted

    def _make_object(self, kinds: Collection[Any], value: Any) -> Any:
        """Make the object that a script sent as a marked dictionary.

        Parameters
        ----------
        kinds : `~collections.abc.Collection`
            The types the method takes in this place.
        value : `~typing.Any`
            The JSON value (see `backend.library_proxy.to_json_value`).

        Returns
        -------
        made : `~typing.Any`
            The library's record of a target, stack, star or job, a number
            with its unit, or a sky position. Any other value as it is.

        Raises
        ------
        NotFoundError
            If the library has no such record.
        """
        if not isinstance(value, dict):
            return value
        keys = set(value)
        if keys in ({"subject", "id"}, {"subject", "id", "target_id"}):
            kind = next((kind for kind in _SUBJECT_KINDS if kind.__name__ == value["subject"]), None)
            if kind in kinds:
                try:
                    return self._subjects.resolve(kind, value["id"])
                except NotFoundError:
                    if kind is not Stack:
                        raise
                    # One made with ``save=False`` is in no library. The
                    # pipelines find it by its file, or say it is gone.
                    return Stack(target_id=value["target_id"], stacked_image=value["id"])
        if keys == {"value", "unit"} and Quantity in kinds:
            return Quantity(value["value"], value["unit"])
        if keys == {"ra_deg", "dec_deg"} and SkyCoord in kinds:
            return SkyCoord(value["ra_deg"], value["dec_deg"], unit="deg")
        return value

    def _convert(self, path: str, name: str, hint: Any, value: Any) -> Any:
        """Turn one JSON argument into the type the method declares.

        Parameters
        ----------
        path : `str`
            The method's path, for messages.
        name : `str`
            The parameter.
        hint : `~typing.Any`
            The parameter's type hint.
        value : `~typing.Any`
            The JSON value.

        Returns
        -------
        converted : `~typing.Any`
            The value as the hinted type. A hint pydantic cannot build a
            schema for (a SkyCoord, a callable) leaves the value as sent.

        Raises
        ------
        InvalidArgumentError
            If the value does not fit the hint.
        """
        members = typing.get_args(hint) or (hint,)
        made = self._make_object(members, value)
        if made is not value:
            return made
        if isinstance(value, list):
            kinds = {
                kind
                for member in (hint, *members)
                if typing.get_origin(member) in (list, Sequence)
                for item in typing.get_args(member)
                for kind in (typing.get_args(item) or (item,))
            }
            value = [self._make_object(kinds, item) for item in value]
        if isinstance(value, str) and str not in members:
            for kind in _SUBJECT_KINDS:
                if kind in members:
                    return self._subjects.resolve(kind, value)
        try:
            return TypeAdapter(hint).validate_python(value)
        except PydanticSchemaGenerationError:
            return value
        except ValueError as error:  # pydantic's ValidationError is a ValueError
            raise InvalidArgumentError(
                f"{path}: argument {name!r} does not fit its type: {error}",
                details={"path": path, "parameter": name},
            ) from error
