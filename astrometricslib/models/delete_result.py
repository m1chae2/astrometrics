"""What a ``delete`` call returns: what was removed, or what would be."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.image_deletion import FailedDeletion
from astrometricslib.models.job_queries import JobSummary

__all__ = ["DeleteItem", "DeleteResult"]


class DeleteItem(BaseModel):
    """One thing a delete removed, or would remove.

    Parameters
    ----------
    kind : `str`
        What it is, such as ``"job"`` or ``"log file"``.
    name : `str`
        Its id, or the path of a file.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    name: str


class DeleteResult(BaseModel):
    """The answer of a delete.

    Parameters
    ----------
    outcome : `str`
        ``"deleted"``, or ``"needs_token"`` when nothing was deleted yet: the
        call listed what would go, and deletes it when it is made again with
        ``token``.
    items : `list` [`DeleteItem`]
        What was, or would be, removed.
    token : `str` or `None`
        Stands for exactly this list. `None` unless ``outcome`` is
        ``"needs_token"``.
    failed : `list` [`FailedDeletion`]
        Each file that could not be removed, with the reason.
    job : `JobSummary` or `None`
        The job that recorded the delete. `None` when nothing was deleted,
        and for the delete of a job, which records none.
    """

    model_config = ConfigDict(frozen=True)

    outcome: Literal["deleted", "needs_token"]
    items: list[DeleteItem] = Field(default_factory=list)
    token: str | None = None
    failed: list[FailedDeletion] = Field(default_factory=list)
    job: JobSummary | None = None
