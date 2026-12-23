"""Star lists and star shapes for tests, as if Siril had measured them."""

from collections.abc import Callable, Sequence

from astrometricslib._internal.drivers.siril.stacking.star_lists import ListedStar, StarList
from astrometricslib.pipelines.shared.quality.star_shapes import StarShapes, summarize_star_list

FIELD_SHAPE_PX = (700, 700)


def listed_star(
    width_px: float = 3.0,
    elongation: float = 1.05,
    *,
    x_px: float = 350.0,
    y_px: float = 350.0,
    angle_deg: float = 30.0,
    peak: float = 1000.0,
    is_saturated: bool = False,
) -> ListedStar:
    """Make one star of a list.

    Returns
    -------
    star : `ListedStar`
        A star whose geometric-mean width is `width_px`.
    """
    return ListedStar(
        x_px=x_px,
        y_px=y_px,
        width_major_px=width_px * elongation**0.5,
        width_minor_px=width_px / elongation**0.5,
        angle_deg=angle_deg,
        peak=peak,
        is_saturated=is_saturated,
    )


def star_shapes_of(stars: Sequence[ListedStar], shape_px: tuple[int, int] = FIELD_SHAPE_PX) -> StarShapes:
    """Summarize some stars.

    Returns
    -------
    shapes : `StarShapes`
        The result for a frame with these stars.
    """
    return summarize_star_list(StarList(tuple(stars), shape_px))


def even_star_shapes(width_px: float = 3.0, elongation: float = 1.05, star_count: int = 100) -> StarShapes:
    """Give the shapes of a frame whose stars are all alike and spread evenly.

    Returns
    -------
    shapes : `StarShapes`
        The result, with every value and every field region measured.
    """
    side = round(star_count**0.5)
    step = FIELD_SHAPE_PX[0] / side
    return star_shapes_of([
        listed_star(width_px, elongation, x_px=(column + 0.5) * step, y_px=(row + 0.5) * step)
        for row in range(side)
        for column in range(side)
    ])


def stand_in_measurer(
    width_of: Callable[[str], float | None], measured: list[str] | None = None, elongation: float = 1.05
) -> Callable[..., dict[str, StarShapes]]:
    """Make a stand-in for ``measure_star_shapes`` that needs no Siril.

    Parameters
    ----------
    width_of : `Callable`
        Gives each path's star width, or `None` for an image with no stars.
    measured : `list` [`str`], optional
        Filled with the paths that were asked for.
    elongation : `float`, optional
        The elongation of every image.

    Returns
    -------
    measure : `Callable`
        Takes paths and gives their shapes.
    """

    def measure(paths: Sequence[str], **options: object) -> dict[str, StarShapes]:
        """Give each path's shapes.

        Returns
        -------
        shapes : `dict` [`str`, `StarShapes`]
            One entry for each path.
        """
        if measured is not None:
            measured.extend(paths)
        widths = {path: width_of(path) for path in paths}
        return {
            path: star_shapes_of([]) if width is None else even_star_shapes(width, elongation)
            for path, width in widths.items()
        }

    return measure
