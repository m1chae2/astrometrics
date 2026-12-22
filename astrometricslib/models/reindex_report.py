"""What a ``reindex`` call returns: what it added, updated and removed."""

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.job_queries import JobSummary

__all__ = ["ReindexReport"]


class ReindexReport(BaseModel):
    """What one ``reindex`` changed.

    Parameters
    ----------
    added : `list` [`str`]
        What is new: the paths of the frames that ``targets.frames.reindex``
        or ``calibration.frames.reindex`` found, or the ids of the
        observatory configurations that ``equipment.reindex`` created.
    updated : `list` [`str`]
        What was read again because it changed: frame paths. For
        ``calibration.frames.reindex``, the listed frames it measured.
        ``equipment.reindex`` never changes a stored configuration, so it
        leaves this empty.
    removed : `list` [`str`]
        What is no longer there: with ``prune_missing``, the paths of the
        frames whose file is gone. ``equipment.reindex`` never removes a
        configuration, so it leaves this empty.
    job : `JobSummary`
        The job that recorded the work.
    """

    model_config = ConfigDict(frozen=True)

    added: list[str] = Field(default_factory=list)
    updated: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    job: JobSummary
