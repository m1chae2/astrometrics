"""Purpose: Write the library's answer to a delete as the app reads it.

Description: A delete that would remove files or results answers first with a
list and a token. The delete window shows how many things of each kind would
go and the files among them, then sends the token to go on.
"""

import os
from collections import Counter
from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

__all__ = ["DeleteAnswer", "DeleteCount", "DeleteFailure", "delete_answer"]


class _CamelModel(BaseModel):
    """Base of the app's records: camelCase keys, never changed."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel, frozen=True)


class DeleteCount(_CamelModel):
    """How many things of one kind a delete removed, or would remove."""

    # Such as "stack", "picture", "star" or "frame".
    kind: str
    count: int


class DeleteFailure(_CamelModel):
    """A file that could not be deleted, and why."""

    path: str
    reason: str


class DeleteAnswer(_CamelModel):
    """What a delete removed, or would remove."""

    # True when the delete was done. False when it waits for `token`.
    deleted: bool
    token: str | None = None
    counts: list[DeleteCount]
    # The files among them, in the library's order.
    files: list[str]
    failed: list[DeleteFailure]


def delete_answer(result: Any) -> DeleteAnswer:
    """Write a `DeleteResult` for the app.

    Parameters
    ----------
    result : `DeleteResult`
        The library's answer.

    Returns
    -------
    answer : `DeleteAnswer`
        The same, with the things counted by kind.
    """
    counts = Counter(item.kind for item in result.items)
    return DeleteAnswer(
        deleted=result.outcome == "deleted",
        token=result.token,
        counts=[DeleteCount(kind=kind, count=count) for kind, count in counts.items()],
        files=[item.name for item in result.items if os.path.isabs(item.name)],
        failed=[DeleteFailure(path=failure.path, reason=failure.reason) for failure in result.failed],
    )
