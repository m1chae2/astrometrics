"""Turn Siril's star list of an image into its star width and roundness.

This is the one measurement of how wide and how round the stars of a raw frame
or a finished stack are. Siril finds the stars and measures each one
(`siril.stacking.star_lists`). This module takes the middle star:

- The width is the median, over the 400 brightest unsaturated stars, of each
  star's width (the geometric mean of its long and short axis).
- The elongation is the median, over the same stars, of the long axis divided
  by the short one. The stars that Siril calls exactly round are left out: on
  some trailed frames Siril gives up on the shape and writes two equal widths.

A middle star is used, and not the average Siril stores when it lines frames
up, because a few big blobs of a nebula pull the average far off (M 42: 20.6
pixels on average, about 6 for the middle star).
"""

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from astrometricslib._internal.drivers.siril.stacking.star_lists import (
    IMAGES_PER_SIRIL_RUN,
    ListedStar,
    StarList,
    measure_star_lists,
)
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.frame_statistics import (
    BOOTSTRAP_SEED,
    bootstrap_median_error,
)

logger = logging.getLogger(__name__)

__all__ = [
    "IMAGES_PER_SIRIL_RUN",
    "STAR_LIST_FAILED_REASON_PREFIX",
    "StarShapes",
    "measure_star_shapes",
    "summarize_star_list",
]

STAR_LIST_FAILED_REASON_PREFIX = "Siril did not run"
"""What the reason starts with when Siril itself failed, not the image. The
frame measurement tests for it, so such a frame is measured again next time."""

STAR_SHAPE_STAR_COUNT = TunedParameter(
    name="shared.star_shape_star_count",
    default=400,
    unit="stars",
    description="How many of the brightest unsaturated stars give an image's star width and roundness.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
    status=EvidenceStatus.MEASURED,
    measured_on=("519 frames of the library", "50 stacks"),
)
"""How many stars the medians are taken over.

Compared with 100, 200 and 1,000 stars on 519 library frames. Faint stars read
wide on a noisy frame, and the brightest hundred of a nebula hold many blobs.
"""

# The fewest stars that give a median and a bootstrap uncertainty worth
# storing. With fewer, a resample has too few distinct medians to say anything.
STAR_SHAPE_MINIMUM_STAR_COUNT = TunedParameter(
    name="shared.star_shape_minimum_star_count",
    default=5,
    unit="stars",
    description="Fewest stars of Siril's list that give a median width and a bootstrap uncertainty.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-17",
)


@dataclass(frozen=True)
class StarShapes:
    """How wide, how round and how stretched the stars of one image are.

    Attributes
    ----------
    width_px : `float` or `None`
        The middle star's full width at half maximum, in pixels. `None` when
        it could not be measured.
    width_px_uncertainty : `float` or `None`
        The bootstrap standard error of `width_px`.
    elongation : `float` or `None`
        The middle star's long axis divided by its short axis (1 is round).
    elongation_uncertainty : `float` or `None`
        The bootstrap standard error of `elongation`.
    star_count : `int`
        The stars behind the width.
    stretched_star_count : `int`
        The stars behind the elongation: those of
        `star_count` that Siril did not call exactly round.
    listed_star_count : `int`
        All the stars of Siril's list, the saturated ones included.
    saturated_star_count : `int`
        Those of `listed_star_count` that are clipped.
    reason : `str`
        Why values are missing, or an empty string.
    """

    width_px: float | None = None
    width_px_uncertainty: float | None = None
    elongation: float | None = None
    elongation_uncertainty: float | None = None
    star_count: int = 0
    stretched_star_count: int = 0
    listed_star_count: int = 0
    saturated_star_count: int = 0
    reason: str = ""

    @property
    def siril_failed(self) -> bool:
        """Whether Siril could not be run at all, so a later try may work."""
        return self.reason.startswith(STAR_LIST_FAILED_REASON_PREFIX)

    def describe(self) -> str:
        """Say how many stars the values rest on.

        Returns
        -------
        text : `str`
            For example ``"400 stars of the 1000 Siril listed"``.
        """
        return f"{self.star_count} stars of the {self.listed_star_count} Siril listed"


def measure_star_shapes(paths: Sequence[str], *, wait_for_slot: bool = True) -> dict[str, StarShapes]:
    """Measure the stars of images with Siril, many in each Siril run.

    Parameters
    ----------
    paths : `Sequence` [`str`]
        The FITS files: raw frames or stacks. They are only read.
    wait_for_slot : `bool`, optional
        Whether to wait while another Siril runs. `False` is for one image that
        a person waits for.

    Returns
    -------
    shapes : `dict` [`str`, `StarShapes`]
        One entry for each path. An image that could not be measured has no
        values and a reason. When Siril itself fails, every image not yet
        measured says so (`StarShapes.siril_failed`).
    """
    unique_paths = list(dict.fromkeys(paths))
    shapes: dict[str, StarShapes] = {}
    if not unique_paths:
        return shapes
    try:
        lists = measure_star_lists(
            unique_paths, get_configuration().get_siril_executable(), wait_for_slot=wait_for_slot
        )
        for path, star_list in zip(unique_paths, lists, strict=True):
            shapes[path] = summarize_star_list(star_list)
    except ProcessingError as error:
        logger.warning("The stars of %d image(s) were not measured: %s", len(unique_paths), error)
        failed = StarShapes(reason=f"{STAR_LIST_FAILED_REASON_PREFIX}: {error}")
        for path in unique_paths:
            shapes.setdefault(path, failed)
    return shapes


def summarize_star_list(star_list: StarList | None) -> StarShapes:
    """Take the middle star of Siril's list.

    Parameters
    ----------
    star_list : `StarList` or `None`
        The list, or `None` for an image Siril could not open.

    Returns
    -------
    shapes : `StarShapes`
        The medians with their bootstrap errors, or a reason.
    """
    if star_list is None:
        return StarShapes(reason="Siril could not open the image")
    minimum_star_count = resolve(STAR_SHAPE_MINIMUM_STAR_COUNT).value
    unsaturated = sorted(
        (star for star in star_list.stars if not star.is_saturated), key=lambda star: star.peak, reverse=True
    )
    saturated_count = len(star_list.stars) - len(unsaturated)
    stars = tuple(unsaturated[: resolve(STAR_SHAPE_STAR_COUNT).value])
    if len(stars) < minimum_star_count:
        return StarShapes(
            star_count=len(stars),
            listed_star_count=len(star_list.stars),
            saturated_star_count=saturated_count,
            reason=(
                f"Siril found {len(star_list.stars)} stars, {len(stars)} of them not saturated; at least "
                f"{minimum_star_count} are needed"
            ),
        )
    generator = np.random.default_rng(BOOTSTRAP_SEED)
    widths = np.array([_star_width_px(star) for star in stars])
    # Two equal widths mean Siril gave up on the shape, not a round star.
    stretched = [star for star in stars if star.width_major_px > star.width_minor_px]
    elongation = elongation_error = None
    reason = ""
    if len(stretched) < minimum_star_count:
        reason = (
            f"Siril calls all but {len(stretched)} of the {len(stars)} stars exactly round, so their shape "
            "is not known"
        )
    else:
        elongations = np.array([star.width_major_px / star.width_minor_px for star in stretched])
        elongation = float(np.median(elongations))
        elongation_error = bootstrap_median_error(elongations, generator)
    return StarShapes(
        width_px=float(np.median(widths)),
        width_px_uncertainty=bootstrap_median_error(widths, generator),
        elongation=elongation,
        elongation_uncertainty=elongation_error,
        star_count=len(stars),
        stretched_star_count=len(stretched),
        listed_star_count=len(star_list.stars),
        saturated_star_count=saturated_count,
        reason=reason,
    )


def _star_width_px(star: ListedStar) -> float:
    """Give one star's width: the geometric mean of its two axes.

    Returns
    -------
    width_px : `float`
        The full width at half maximum of a round star that covers as much sky.
    """
    return math.sqrt(star.width_major_px * star.width_minor_px)
