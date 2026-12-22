"""One file that a delete could not remove."""

from pydantic import BaseModel, ConfigDict

__all__ = ["FailedDeletion"]


class FailedDeletion(BaseModel):
    """One file that could not be removed.

    Parameters
    ----------
    path : `str`
        The file's path.
    reason : `str`
        Why the file could not be removed.
    """

    model_config = ConfigDict(frozen=True)

    path: str
    reason: str
