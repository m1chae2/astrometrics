"""StarOverlay: Draws star centroids and selection circles.

Includes name labels with limit filtering. A star's center and circle size
come from the stack's detections (`StarPixels`) and the type beside its name
is the type of its own best spectrum.
"""

from matplotlib.patches import Circle

from astrometricslib.visualization.star_values import StarPixels, spectral_type_label


class StarOverlay:
    """Draws star selection circles and text labels onto a 2D FITS image axis.

    Parameters
    ----------
    axis : `matplotlib.axes.Axes`
        The Matplotlib axis to render star overlays onto.
    config : `VisualizationConfig`
        Color and size configuration.
    """

    def __init__(self, axis, config) -> None:  # ruff: ignore[missing-type-function-argument]
        self.ax = axis
        self.config = config

    def render(
        self,
        stellar_objects: list,
        pixels: StarPixels,
        active_index: int = 0,
        limit: int | None = None,
    ) -> list[Circle | None]:
        """Draw star selection circles and text labels.

        Parameters
        ----------
        stellar_objects : `list` [`StellarObject`]
            The stars.
        pixels : `StarPixels`
            The pixel center and circle size of each star on the image.
        active_index : `int`, optional
            Active star index to highlight, default `0`.
        limit : `int` or `None`, optional
            Maximum number of stars to display overlays for. If `None`,
            displays all.

        Returns
        -------
        star_patches : `list` [`Circle` or `None`]
            One entry per star drawn, in order: the circle patch, or `None`
            for a star the stack has no detection of.
        """
        star_patches: list[Circle | None] = []
        target_list = stellar_objects[:limit] if limit is not None else stellar_objects

        for i, obj in enumerate(target_list):
            center = pixels.center(obj.id)
            if center is None:
                star_patches.append(None)
                continue
            x, y = center
            is_active = i == active_index
            color = self.config.active_color if is_active else self.config.inactive_color
            lw = 3 if is_active else 2
            radius = pixels.radius(obj.id, self.config.fixed_radius)

            circle = Circle(
                (x, y),
                radius,
                edgecolor=color,
                facecolor="none",
                lw=lw,
                picker=True,
                clip_on=True,
            )
            self.ax.add_patch(circle)
            star_patches.append(circle)

            if obj.name:
                label = obj.name
                spectral_type = spectral_type_label(obj)
                if spectral_type:
                    label += f" ({spectral_type})"
                self.ax.text(
                    x + radius + 5,
                    y,
                    label,
                    color=color,
                    fontsize=10,
                    verticalalignment="center",
                    clip_on=True,
                )

        return star_patches
