"""Purpose: Say whether the guiding error is good or high, once for every app.

Description: The limit is one pixel of the main imaging camera on the sky, in
arcseconds, from the equipment in use, so it follows an equipment change.
Guiding is high only when its total error (right ascension and declination
combined) is above the limit. The desktop app and the phone app show this
judgment and make none of their own.
"""

import logging
import math
import sqlite3
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.exceptions import AstrometricsError

logger = logging.getLogger(__name__)

SAMPLE_MAX_AGE_SECONDS = 60.0
"""A guide sample older than this is not the guiding going on now."""


class GuidingVerdict(BaseModel):
    """The total guiding error, its limit and the judgment."""

    model_config = ConfigDict(populate_by_name=True)

    guiding_rms_total: float | None = Field(default=None, alias="guidingRmsTotal")
    guiding_limit_arcsec: float | None = Field(default=None, alias="guidingLimitArcsec")
    guiding_level: str | None = Field(default=None, alias="guidingLevel")


def main_pixel_limit_arcsec(astrometrics: Any) -> float | None:
    """Read the size of one main camera pixel on the sky.

    Parameters
    ----------
    astrometrics : `~typing.Any`
        The library object, whose default equipment is the one in use.

    Returns
    -------
    limit : `float` or `None`
        Arcseconds, or `None` when the equipment is not known.
    """
    try:
        configuration = astrometrics.equipment.get_default()
        if configuration is None:
            return None
        scale = float(configuration.plate_scale_arcsec_per_px)
    except (AstrometricsError, sqlite3.Error, AttributeError, TypeError, ValueError, ZeroDivisionError) as e:
        logger.debug("The main camera's pixel scale is not known: %s", e)
        return None
    return scale if math.isfinite(scale) and scale > 0 else None


def judge(total_arcsec: float | None, limit_arcsec: float | None) -> GuidingVerdict:
    """Judge a total guiding error against the limit.

    Parameters
    ----------
    total_arcsec : `float` or `None`
        The error of both axes together, or `None` when not guiding.
    limit_arcsec : `float` or `None`
        The limit, or `None` when not known.

    Returns
    -------
    verdict : `GuidingVerdict`
        The level is `None` when either number is missing.
    """
    level: str | None = None
    if total_arcsec is not None and limit_arcsec is not None:
        level = "high" if total_arcsec > limit_arcsec else "good"
    return GuidingVerdict(guidingRmsTotal=total_arcsec, guidingLimitArcsec=limit_arcsec, guidingLevel=level)


def judge_live(
    history: list[dict[str, Any]],
    limit_arcsec: float | None,
    now: float | None = None,
    state: str | None = None,
) -> GuidingVerdict:
    """Judge the guiding going on now from its newest sample.

    Parameters
    ----------
    history : `list` [`dict`]
        Guide samples, oldest first, each with ``time``, ``rmsRa`` and
        ``rmsDec`` as `GuidingService.get_status` gives them.
    limit_arcsec : `float` or `None`
        The limit, or `None` when not known.
    now : `float`, optional
        The current Unix time. The clock when omitted.
    state : `str`, optional
        What the guider says it does. Only while it is ``"guiding"`` is there
        an error to judge.

    Returns
    -------
    verdict : `GuidingVerdict`
        With no total when there is no sample, the newest one is too old or
        it has no error yet.
    """
    newest = history[-1] if history else {}
    ra, dec, taken = newest.get("rmsRa"), newest.get("rmsDec"), newest.get("time")
    now = time.time() if now is None else now
    total = None
    if state != "guiding":
        return judge(None, limit_arcsec)
    if ra is not None and dec is not None and taken is not None and now - taken <= SAMPLE_MAX_AGE_SECONDS:
        total = math.hypot(ra, dec) or None
    return judge(total, limit_arcsec)
