"""Purpose: Keep what was worked out for a finished night in the database.

Description: A finished night never changes by itself, so each part of what
is worked out for it (the guiding analysis, the alignments, the focus drift,
the captures and the guiding limits) is kept in ``wayfinding.db`` and read back
by the next program (`performance_records` asks for them).

A kept part is used only while its inputs are the same. Its fingerprint
(`fingerprint`) covers three things:

* the data version of the night, which is also what the parts are kept with in
  memory: the finished nights' frames, sessions, guiding runs and samples, the
  equipment, the site and the settings;
* `NIGHT_RESULTS_VERSION`, the version of the method;
* the time zone, because it decides where a night begins.

A part with another fingerprint is worked out again and replaced.

A part is not kept while the night in progress has something recorded. The
limits of the equipment rest on every frame and guiding run there is, so such
an answer holds a little of tonight, which its fingerprint does not name.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import time
from collections.abc import Callable, Hashable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter, ValidationError

if TYPE_CHECKING:
    from wayfindinglib.drivers.control_record_store import ControlRecordStore

logger = logging.getLogger(__name__)

__all__ = ["NIGHT_RESULTS_VERSION", "fingerprint", "read_or_build"]

NIGHT_RESULTS_VERSION = 2
"""The version of the method behind the kept results.

Add one when a change of the code can change a number, a text or a field of a
night's result. Every night is then worked out again once. The test
``test_the_method_version_follows_the_code`` fails when the code behind the
results changes, so that this is not forgotten.
"""


def fingerprint(version: Hashable) -> str:
    """Make a short text that changes when a night's result could.

    Parameters
    ----------
    version : `~collections.abc.Hashable`
        The data version of the night. It is made of plain values, so its
        text is the same in every program.

    Returns
    -------
    inputs : `str`
        A hash of the version, the method's version and the time zone.
    """
    text = repr((NIGHT_RESULTS_VERSION, time.timezone, time.tzname, version))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@functools.cache
def _adapter(kind: Any) -> TypeAdapter[Any]:
    """Give the reader and writer of one type of result, made once.

    Returns
    -------
    adapter : `pydantic.TypeAdapter`
        The adapter.
    """
    return TypeAdapter(kind)


def _to_text(kind: Any, result: Any) -> str:
    """Write a result as text that gives the same result back.

    Python's own JSON writer keeps NaN and every digit of a number. Pydantic's
    turns a NaN into nothing, so only the plain values come from it.

    Returns
    -------
    text : `str`
        The JSON text.
    """

    def plain(value: Any) -> Any:
        """Write a value that JSON has no form for.

        Returns
        -------
        written : `object`
            A time as text, or a NumPy number as a plain one.
        """
        return value.isoformat() if isinstance(value, datetime) else value.item()

    return json.dumps(_adapter(kind).dump_python(result, by_alias=True), default=plain)


def read_or_build[Result](
    records: ControlRecordStore,
    part: str,
    night: str,
    inputs: str,
    kind: Any,
    build: Callable[[], Result],
    may_keep: Callable[[], bool],
) -> Result:
    """Read a kept part of a finished night, or work it out and keep it.

    Parameters
    ----------
    records : `ControlRecordStore`
        Keeps the results.
    part : `str`
        What is worked out, such as ``"guiding"``.
    night : `str`
        The finished night.
    inputs : `str`
        What it is worked out from (`fingerprint`).
    kind : `object`
        The type of the result, for example ``list[Alignment]``.
    build : `~collections.abc.Callable`
        Works the result out. An error it raises goes to the caller, and
        nothing is kept.
    may_keep : `~collections.abc.Callable`
        Asked after the work: whether the result rests on everything it
        should, and on nothing else.

    Returns
    -------
    result : `object`
        The result. A kept one equals the one that `build` gave.
    """
    text = records.get_night_result(part, night, inputs)
    if text is not None:
        try:
            return _adapter(kind).validate_python(json.loads(text))
        except (ValidationError, ValueError) as error:
            logger.warning("The kept %s result of %s does not fit its type: %s", part, night, error)
    failed_reads = records.failed_reads
    result = build()
    if records.failed_reads == failed_reads and may_keep():
        records.keep_night_result(part, night, inputs, _to_text(kind, result))
    return result
