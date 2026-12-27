"""Purpose: Correction Configuration Domain Model.

Description: How many tries the centering of a target may take. Ekos does the
centering with its own settings, and guiding and focusing are its own too.
"""

from pydantic import BaseModel, ConfigDict, Field


class CorrectionConfig(BaseModel):
    """Configuration parameters for centering."""

    model_config = ConfigDict(populate_by_name=True)

    alignment_iteration_limit: int = Field(default=3, gt=0)
