"""Purpose: The answer of a delete in the planner.

Description: `DeleteResult` has the fields a delete in the science library
answers with, so a caller reads both the same way.
"""

from typing import Literal

from pydantic import BaseModel, Field

__all__ = ["DeleteResult"]


class DeleteResult(BaseModel):
    """What a delete removed. Frame files are never touched."""

    outcome: Literal["deleted"] = "deleted"
    items: list[str] = Field(default_factory=list, description="The ids of the records removed.")
