"""Purpose: Draw the charts of a target's or a star's results.

Description: The owners of ``Visualization.plot_target``, ``plot_star``,
``plot_astrometry``, ``plot_photometry``, ``plot_spectroscopy`` and
``plot_asteroids``: star fields, light curves, spectra and multi-panel target
dashboards, drawn with Matplotlib. A target's stars are read from the catalog
storage with the star query owner, never through the public star catalog.
"""

from collections.abc import Callable
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Circle

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.pipelines.shared.stack_entries import newest_stack_of, newest_stack_path
from astrometricslib.pipelines.shared.star_overlay import is_cluster_label

from .interaction_handler import InteractionHandler
from .layers import (
    DispersionOverlay,
    ImageOverlay,
    PhotometryOverlay,
    SpectrumOverlay,
    StarOverlay,
)
from .star_field_visualization import _AnalysisView
from .star_values import (
    StarPixels,
    dispersion_values,
    light_curve_values,
    spectral_type_label,
    spectrum_values,
)
from .visualization_config import VisualizationConfig


def plot_fits_star_field(
    image_data: np.ndarray | None = None,
    stellar_objects: list | None = None,
    ax: plt.Axes | None = None,
    active_index: int = 0,
    percentile: float = 99.5,
    title: str = "FITS Image with Detected Stars",
    draw_dispersion_rectangles: bool = True,
    limit: int | None = None,
    fits_path: str | None = None,
    target: Any | None = None,
    pixels: StarPixels | None = None,
) -> plt.Axes:
    """Render a 2D FITS image with star selection circles and text labels.

    Parameters
    ----------
    image_data : `np.ndarray`, optional
        2D pixel array of the FITS image.
    stellar_objects : `list` [`StellarObject`], optional
        The stars to draw.
    ax : `plt.Axes`, optional
        Matplotlib axis to render into. Creates figure if `None`.
    active_index : `int`, optional
        Active star index, default `0`.
    percentile : `float`, optional
        Percentile intensity clipping for black/white image scaling,
        default `99.5`.
    title : `str`, optional
        Axis title.
    draw_dispersion_rectangles : `bool`, optional
        Whether to render green dispersion trace boxes, default `True`.
    limit : `int` or `None`, optional
        Maximum number of stars to display overlays for. If `None`,
        displays all.
    fits_path : `str`, optional
        Path to FITS file to load image data from if `image_data` is `None`.
    target : `Target`, optional
        Target instance to load `stacked_image` FITS file from if
        `image_data` is `None`. Its newest imaging stack also gives the
        stars' pixel centers when `pixels` is `None`.
    pixels : `StarPixels`, optional
        The pixel center of each star on the image. By default the
        detections of the target's newest imaging stack.

    Returns
    -------
    ax : `plt.Axes`
        Matplotlib axis rendering the FITS star field.
    """
    if stellar_objects is None:
        stellar_objects = []

    if image_data is None and target is not None:
        fits_path = newest_stack_path(target, spectral=False) or fits_path

    if image_data is None and fits_path:
        from astrometricslib._internal.drivers.fits_access import read_data

        image_data = read_data(fits_path, first_hdu_only=True)

    if ax is None:
        _fig, ax = plt.subplots(figsize=(8, 8))
        plt.style.use("dark_background")

    config = VisualizationConfig()
    layer_image = ImageOverlay(ax, config)
    layer_stars = StarOverlay(ax, config)

    if pixels is None:
        pixels = StarPixels.from_stack(None if target is None else newest_stack_of(target, spectral=False))

    layer_image.render(image_data, percentile, title=title)
    layer_stars.render(stellar_objects, pixels, active_index=active_index, limit=limit)

    if draw_dispersion_rectangles:
        layer_dispersion = DispersionOverlay(ax, config)
        layer_dispersion.render(stellar_objects, active_index=active_index, limit=limit)

    plt.show()
    return ax


def _pixels_of(arguments: dict[str, Any]) -> StarPixels:
    """Pick the pixel centers of the stars from a call's keyword arguments.

    Parameters
    ----------
    arguments : `dict`
        The keyword arguments. ``pixels`` is used as it is; otherwise the
        detections of ``stack`` are read; otherwise no star has a center.

    Returns
    -------
    pixels : `StarPixels`
        The stars' pixel centers.
    """
    pixels = arguments.get("pixels")
    return pixels if pixels is not None else StarPixels.from_stack(arguments.get("stack"))


def plot_spectroscopy_analysis(
    spectroscopy_analysis_results: dict | None = None,
    figsize: tuple[int, int] = (9, 11),
    hspace: float = 0.45,
    show_balmer_lines: bool = True,
    limit: int | None = None,
    **kwargs,  # ruff: ignore[missing-type-kwargs]
) -> _AnalysisView:
    """Create interactive 2-panel composite plot (2D Star Field + 1D Spectrum).

    Parameters
    ----------
    spectroscopy_analysis_results : `dict`, optional
        Result dictionary returned from `analyze_target` with
        `type="spectroscopy"`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(9, 11)`.
    hspace : `float`, optional
        Subplot vertical spacing, default `0.45`.
    show_balmer_lines : `bool`, optional
        Whether Balmer line overlays are visible by default, default `True`.
    limit : `int` or `None`, optional
        Maximum number of stars to display overlays for. If `None`,
        displays all.
    **kwargs
        Flexible keyword arguments for context, stellar_object, image_data,
        fits_path, and ``pixels`` (a `StarPixels`) or ``stack`` (the stack
        whose detections give the stars' pixel centers).

    Returns
    -------
    visualization : `_AnalysisView`
        Interactive visualization controller instance.
    """
    if spectroscopy_analysis_results is None:
        spectroscopy_analysis_results = {}

    context = kwargs.get("context") or spectroscopy_analysis_results.get("context")
    stellar_objects = kwargs.get("stellar_objects") or spectroscopy_analysis_results.get(
        "stellar_objects", []
    )
    if not stellar_objects and "stellar_object" in kwargs:
        stellar_objects = [kwargs["stellar_object"]]

    if context is None and kwargs.get("fits_path"):
        from astrometricslib.pipelines.shared.analysis_context import AnalysisContext

        context = AnalysisContext(image=AstrometricsImage(kwargs["fits_path"]))

    plt.close("all")
    plt.style.use("dark_background")

    fig, (ax_image, ax_spectrum) = plt.subplots(
        2, 1, figsize=figsize, gridspec_kw={"height_ratios": [2, 1], "hspace": hspace}
    )

    visualization = _AnalysisView(
        context=context,
        enriched_objects=stellar_objects,
        fig=fig,
        ax_image=ax_image,
        ax_spectrum=ax_spectrum,
        mode="spectroscopy",
        pixels=_pixels_of(kwargs),
    )
    if show_balmer_lines and hasattr(visualization, "renderer_spectrum"):
        visualization.renderer_spectrum.balmer_lines_visible = True

    visualization.plot(block=False, add_buttons=True, limit=limit)
    plt.show()

    return visualization


def plot_photometry_analysis(
    photometry_analysis_results: dict | None = None,
    figsize: tuple[int, int] = (9, 11),
    hspace: float = 0.45,
    limit: int | None = None,
    **kwargs,  # ruff: ignore[missing-type-kwargs]
) -> _AnalysisView:
    """Create interactive 2-panel plot (2D Star Field + 1D Light Curve).

    Parameters
    ----------
    photometry_analysis_results : `dict`, optional
        Result dictionary returned from `analyze_target` with
        `type="photometry"`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(9, 11)`.
    hspace : `float`, optional
        Subplot vertical spacing, default `0.45`.
    limit : `int` or `None`, optional
        Maximum number of stars to display overlays for. If `None`,
        displays all.
    **kwargs
        Flexible keyword arguments for context, stellar_objects, and
        ``pixels`` (a `StarPixels`) or ``stack`` (the stack whose
        detections give the stars' pixel centers).

    Returns
    -------
    visualization : `_AnalysisView`
        Interactive visualization controller instance.
    """
    if photometry_analysis_results is None:
        photometry_analysis_results = {}

    context = kwargs.get("context") or photometry_analysis_results.get("context")
    raw_objects = (
        kwargs.get("stellar_objects")
        or photometry_analysis_results.get("variable_candidates")
        or photometry_analysis_results.get("variableCandidates")
        or photometry_analysis_results.get("stellar_objects")
        or photometry_analysis_results.get("stellarObjects")
        or (context.stellar_objects if context and getattr(context, "stellar_objects", None) else [])
    )
    # Prioritize stars that have populated light curve timestamps
    lc_objects = [obj for obj in raw_objects if obj._holds_part("light_curve")]
    stellar_objects = lc_objects if lc_objects else raw_objects

    plt.close("all")
    plt.style.use("dark_background")

    fig, (ax_image, ax_spectrum) = plt.subplots(
        2, 1, figsize=figsize, gridspec_kw={"height_ratios": [2, 1], "hspace": hspace}
    )

    visualization = _AnalysisView(
        context=context,
        enriched_objects=stellar_objects,
        fig=fig,
        ax_image=ax_image,
        ax_spectrum=ax_spectrum,
        mode="photometry",
        pixels=_pixels_of(kwargs),
    )

    visualization.plot(block=False, add_buttons=False, limit=limit)
    plt.show()

    return visualization


def plot_stellar_photometry(
    star: Any,
    ax: plt.Axes | None = None,
    figsize: tuple[int, int] = (9, 5),
) -> plt.Figure:
    """Render a single star's differential light curve.

    Parameters
    ----------
    star : `StellarObject`
        The star, with its `light_curve`.
    ax : `plt.Axes`, optional
        Existing Matplotlib axis to render into. Creates figure if `None`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions if creating a new figure, default `(9, 5)`.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure object containing the plot.

    Raises
    ------
    InvalidArgumentError
        If the star has no light curve.
    """
    timestamps, fluxes = light_curve_values(star)
    if timestamps is None:
        raise InvalidArgumentError("Provided stellar object has no photometry attribute or data.")

    if ax is None:
        plt.style.use("dark_background")
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure

    config = VisualizationConfig()
    photometry_layer = PhotometryOverlay(ax, fig, config)

    photometry_layer.render_light_curve(0, star.name or "Star", timestamps, fluxes)
    return fig


def plot_stellar_spectroscopy(
    star: Any,
    ax: plt.Axes | None = None,
    figsize: tuple[int, int] = (9, 5),
) -> plt.Figure:
    """Render a single star's 1D wavelength spectrum.

    Parameters
    ----------
    star : `StellarObject`
        The star, with a spectrum in `spectra`.
    ax : `plt.Axes`, optional
        Existing Matplotlib axis to render into. Creates figure if `None`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions if creating a new figure, default `(9, 5)`.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure object containing the plot.

    Raises
    ------
    InvalidArgumentError
        If the star has no processed spectrum data.
    """
    spectrum_data = spectrum_values(star)
    wavelengths = spectrum_data.get("wavelengths_angstrom")
    intensities = spectrum_data.get("intensities")

    if wavelengths is None or intensities is None:
        raise InvalidArgumentError("Provided stellar object has no processed spectrum data.")

    if ax is None:
        plt.style.use("dark_background")
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure

    config = VisualizationConfig()
    spectrum_layer = SpectrumOverlay(ax, fig, config)

    spectrum_layer.render_spectrum(
        0,
        star.name or "Star",
        spectral_type_label(star),
        wavelengths,
        intensities,
        response_corrected_intensities=spectrum_data.get("response_corrected_intensities"),
    )
    return fig


def plot_stellar_analysis(
    star: Any,
    spectral_star: Any | None = None,
    figsize: tuple[int, int] = (9, 8),
) -> plt.Figure:
    """Render a single star's differential light curve and spectrum stacked.

    Parameters
    ----------
    star : `StellarObject`
        The star, with a light curve and/or spectra.
    spectral_star : `StellarObject`, optional
        Another star record to take the spectrum from.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(9, 8)`.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure object containing the plot(s).

    Raises
    ------
    InvalidArgumentError
        If neither light curve nor spectrum data is available.
    """
    has_photo = light_curve_values(star)[0] is not None

    target_spec_star = spectral_star or star
    spec_data = spectrum_values(target_spec_star)
    has_spec = spec_data.get("wavelengths_angstrom") is not None and spec_data.get("intensities") is not None

    if not has_photo and not has_spec:
        raise InvalidArgumentError("Provided stellar object has neither photometry nor spectrum data.")

    if has_photo and has_spec:
        plt.style.use("dark_background")
        fig, (ax_photo, ax_spec) = plt.subplots(2, 1, figsize=figsize)

        plot_stellar_photometry(star, ax=ax_photo)
        plot_stellar_spectroscopy(target_spec_star, ax=ax_spec)
        fig.tight_layout()
        return fig

    if has_photo:
        return plot_stellar_photometry(star, figsize=figsize)

    return plot_stellar_spectroscopy(target_spec_star, figsize=figsize)


# Convenient alias for plural usage
plot_stellar_analyses = plot_stellar_analysis


def _magnitude_sort_key(obj: Any) -> float:
    """Sort key for visually brightest star first, by catalog magnitude.

    Parameters
    ----------
    obj : `Any`
        Stellar object.

    Returns
    -------
    key : `float`
        The catalog magnitude, or infinity when the catalog gave none.
    """
    magnitude = None if obj.catalog is None else obj.catalog.mag
    return float("inf") if magnitude is None else float(magnitude)


def _load_target_stars(
    target: Any, storage: Any, limit: int, spectral: bool = False
) -> tuple[list, list, dict, StarPixels]:
    """Fetch astrometry-identified and spectroscopy-extracted stars for target.

    Parameters
    ----------
    target : `Any`
        Target object.
    storage : `AbstractCatalogAccess`
        The catalog storage that holds the star records.
    limit : `int`
        Maximum number of astrometry stars to retrieve.
    spectral : `bool`, optional
        `True` when the chart draws on the target's spectral stack, `False`
        (default) for its imaging stack. Only that stack must exist. A
        spectral-only chart does not need catalog-identified stars from the
        imaging stack.

    Returns
    -------
    astrometry_stars : `list`
        The target's stars the newest imaging stack detected, brightest
        catalog magnitude first.
    spectral_stars : `list`
        Stars that have a spectrum with an extraction angle.
    spectral_by_id : `dict`
        Mapping from star ID to spectroscopy star object.
    pixels : `StarPixels`
        The pixel center and circle size of each astrometry star on the
        newest imaging stack.

    Raises
    ------
    InvalidArgumentError
        If the required stacked image or the stars are missing.
    """
    if not newest_stack_path(target, spectral=spectral):
        raise InvalidArgumentError(f"Target {getattr(target, 'id', 'unknown')!r} has no stacked_image.")
    spectral_only = spectral

    target_id = getattr(target, "id", "")
    # Only this target's stars are read from the database, not the whole
    # catalog of every target ever imaged.
    from astrometricslib.pipelines.shared.star_catalog_queries import query_star_summaries, read_stars

    summaries = query_star_summaries(storage, target_id=target_id).items
    all_objects = read_stars(storage, [summary.id for summary in summaries])

    # A star is drawn where the newest imaging stack detected it, so a star
    # the stack has no detection of is left out.
    stack = newest_stack_of(target, spectral=False)
    centers = StarPixels.from_stack(stack)
    astrometry_stars = sorted(
        (
            obj
            for obj in all_objects
            if target_id in obj.target_ids
            and not is_cluster_label(obj)
            and not obj.id.startswith("Star_")
            and centers.center(obj.id) is not None
        ),
        key=_magnitude_sort_key,
    )[:limit]
    pixels = StarPixels.from_stack(stack, storage, [obj.id for obj in astrometry_stars])

    if not astrometry_stars and not spectral_only:
        raise InvalidArgumentError(f"No detected stars found for target {target_id!r}.")

    spectral_stars = [
        obj
        for obj in all_objects
        if target_id in obj.target_ids
        and obj.spectrum is not None
        and obj.spectrum.extraction.dispersion_angle_deg is not None
    ]
    spectral_by_id = {star.id: star for star in spectral_stars}

    return astrometry_stars, spectral_stars, spectral_by_id, pixels


def _selected_index(stars: list, selected_star: Any | None) -> int:
    """Find the star to show first in a chart's side panel.

    Parameters
    ----------
    stars : `list`
        The stars the chart lists.
    selected_star : `StellarObject`, `str` or `None`
        The star to show first, by record, id or name.

    Returns
    -------
    index : `int`
        Its position in ``stars``, or 0 when it is not there or none is
        given.
    """
    if selected_star is None:
        return 0
    wanted_id = getattr(selected_star, "id", str(selected_star)).lower()
    wanted_name = (getattr(selected_star, "name", None) or str(selected_star)).lower()
    for index, star in enumerate(stars):
        star_id = getattr(star, "id", "").lower()
        star_name = (getattr(star, "name", None) or "").lower()
        if (
            wanted_id in (star_id, star_name)
            or wanted_name in (star_id, star_name)
            or star_id.startswith(wanted_id)
            or wanted_id.startswith(star_id)
        ):
            return index
    return 0


def _find_star_index(
    astrometry_stars: list, pixels: StarPixels, x: float, y: float, config: VisualizationConfig
) -> int | None:
    """Locate the star nearest a clicked point, within the marker radius.

    Parameters
    ----------
    astrometry_stars : `list`
        Stars to search, in the same order as their drawn patches.
    pixels : `StarPixels`
        The pixel center and circle size of each star.
    x : `float`
        Click x coordinate, in the same data space as the star centers.
    y : `float`
        Click y coordinate, in the same data space as the star centers.
    config : `VisualizationConfig`
        Supplies the fallback hit-test radius (`fixed_radius`) for stars
        with no measured radius, matching what `StarOverlay` draws.

    Returns
    -------
    int | None
        Index of the nearest star within range, or `None`.
    """
    best_idx = None
    best_dist = float("inf")
    for i, obj in enumerate(astrometry_stars):
        center = pixels.center(obj.id)
        if center is None:
            continue
        star_x, star_y = center
        radius = pixels.radius(obj.id, config.fixed_radius)
        hit_radius = max(radius * 2.5, 30.0)
        dist = ((x - star_x) ** 2 + (y - star_y) ** 2) ** 0.5
        if dist <= hit_radius and dist < best_dist:
            best_dist = dist
            best_idx = i
    return best_idx


def _highlight_active_star(star_patches: list, index: int, config: VisualizationConfig) -> None:
    """Recolor star patches so only the one at `index` reads as active.

    Parameters
    ----------
    star_patches : `list`
        The Circle patches drawn by `StarOverlay.render`, one per star.
    index : `int`
        Index of the star to mark active.
    config : `VisualizationConfig`
        Supplies the active/inactive marker colors.
    """
    for i, patch in enumerate(star_patches):
        if patch is None:
            continue
        is_active = i == index
        patch.set_edgecolor(config.active_color if is_active else config.inactive_color)
        patch.set_linewidth(3 if is_active else 2)


def _wire_star_click_selection(
    fig: plt.Figure,
    ax_astrometry: plt.Axes,
    astrometry_stars: list,
    pixels: StarPixels,
    star_patches: list,
    config: VisualizationConfig,
    on_select: Callable[[int], None],
) -> None:
    """Wire click-to-select behavior onto an interactive star field axis.

    Every interactive target-level plot in this module (photometry,
    spectroscopy, the combined dashboard) needs the same thing: click
    near a star, highlight it, and re-render whatever side panel(s)
    show that star's data. Rather than hand-roll that a fourth time,
    this reuses `InteractionHandler`, the same event-dispatch class
    `_AnalysisView` already relies on for the spectroscopy/photometry
    analysis views -- passed `None` for its spectrum axis, since these
    callers have no crosshair-sync panel for it to route clicks to.

    Parameters
    ----------
    fig : `plt.Figure`
        The figure whose canvas receives the click event.
    ax_astrometry : `plt.Axes`
        The axis showing the star field; clicks outside it are ignored.
    astrometry_stars : `list`
        Stars in the same order as `star_patches`.
    pixels : `StarPixels`
        The pixel center and circle size of each star.
    star_patches : `list`
        The Circle patches drawn by `StarOverlay.render`, one per star.
    config : `VisualizationConfig`
        Color configuration for active/inactive star markers.
    on_select : `Callable[[int], None]`
        Called with the newly active star's index, after its marker
        is highlighted, so the caller can re-render its own panel(s).
    """
    interaction = InteractionHandler(fig, ax_astrometry, None, config)
    interaction.on_find_star = lambda x, y: _find_star_index(astrometry_stars, pixels, x, y, config)

    def _on_star_select(index: int) -> None:
        _highlight_active_star(star_patches, index, config)
        on_select(index)
        fig.canvas.draw_idle()

    interaction.on_star_select = _on_star_select
    interaction.connect_events()
    # matplotlib's callback registry only weak-references a bound
    # method, so with nothing else holding `interaction` alive, it
    # (and its click handling) would silently be garbage-collected
    # the moment this function returns.
    fig._star_click_interaction = interaction


def plot_astrometry(
    target: Any,
    storage: Any,
    limit: int = 15,
    figsize: tuple[int, int] = (10, 10),
) -> plt.Figure:
    """Render a target's astrometry-solved star field, with no side panel.

    Parameters
    ----------
    target : `Target`
        Target object.
    storage : `AbstractCatalogAccess`
        The catalog storage that holds the target's stars.
    limit : `int`, optional
        Maximum number of catalog stars to overlay, default `15`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(10, 10)`.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure instance.
    """
    astrometry_stars, _, _, pixels = _load_target_stars(target, storage, limit)

    # Close any figures left open by a previous call (e.g. from a
    # long-running scripting console) before creating this one, so repeated
    # calls don't accumulate Figures in pyplot's global state.
    plt.close("all")

    config = VisualizationConfig()
    plt.style.use("dark_background")

    fig, ax_astrometry = plt.subplots(figsize=figsize)
    image_layer = ImageOverlay(ax_astrometry, config)
    star_layer = StarOverlay(ax_astrometry, config)

    image_layer.render(
        AstrometricsImage(newest_stack_path(target, spectral=False)).data,
        config.default_percentile,
        title=f"{target.id} - Astrometry Solved Star Field",
    )
    star_layer.render(astrometry_stars, pixels, active_index=0)

    return fig


def plot_asteroid_detection(target: Any, figsize: tuple[int, int] = (10, 10)) -> plt.Figure:
    """Render a target's detected moving-object candidates on its star field.

    Each candidate's detections come from the raw light frames, not
    the stacked image being displayed here, so they carry no usable
    pixel coordinates of their own -- this projects their RA/Dec into
    the stack's own WCS before drawing.

    Parameters
    ----------
    target : `Target`
        Target object. Must already have a `stacked_image`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(10, 10)`.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure instance.

    Raises
    ------
    InvalidArgumentError
        If the target has no `stacked_image`.
    """
    from .layers import TrackOverlay

    if not newest_stack_path(target, spectral=False):
        raise InvalidArgumentError(f"Target {getattr(target, 'id', 'unknown')!r} has no stacked_image.")

    # Close any figures left open by a previous call before creating this
    # one, so repeated calls don't accumulate Figures in pyplot's global
    # state.
    plt.close("all")

    config = VisualizationConfig()
    plt.style.use("dark_background")

    fig, ax = plt.subplots(figsize=figsize)
    image_layer = ImageOverlay(ax, config)

    stacked_image = AstrometricsImage(newest_stack_path(target, spectral=False))
    image_layer.render(
        stacked_image.data,
        config.default_percentile,
        title=f"{target.id} - Asteroid Detection Candidates",
    )
    if stacked_image.wcs is not None:
        candidates = getattr(getattr(target, "asteroid_detection", None), "candidates", None) or []
        TrackOverlay(ax, config).render(candidates, stacked_image.wcs)

    return fig


def plot_target_photometry(
    target: Any,
    storage: Any,
    limit: int = 15,
    figsize: tuple[int, int] = (16, 9),
    selected_star: Any | None = None,
) -> plt.Figure:
    """Create interactive 2-panel photometry dashboard.

    Parameters
    ----------
    target : `Target`
        Target object.
    storage : `AbstractCatalogAccess`
        The catalog storage that holds the target's stars.
    limit : `int`, optional
        Maximum number of stars to highlight, default `15`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(16, 9)`.
    selected_star : `StellarObject` or `str` or `None`, optional
        The star whose light curve to show first.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure instance.
    """
    astrometry_stars, _, _, pixels = _load_target_stars(target, storage, limit)
    active_index = _selected_index(astrometry_stars, selected_star)

    # Close any figures left open by a previous call before creating this
    # one, so repeated calls don't accumulate Figures in pyplot's global
    # state.
    plt.close("all")

    config = VisualizationConfig()
    plt.style.use("dark_background")

    fig = plt.figure(figsize=figsize)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.4, 1.0], wspace=0.28)

    ax_astrometry = fig.add_subplot(gs[0, 0])
    ax_photometry = fig.add_subplot(gs[0, 1])

    image_layer = ImageOverlay(ax_astrometry, config)
    star_layer = StarOverlay(ax_astrometry, config)
    photometry_layer = PhotometryOverlay(ax_photometry, fig, config)

    image_layer.render(
        AstrometricsImage(newest_stack_path(target, spectral=False)).data,
        config.default_percentile,
        title=f"{target.id} - Astrometry Solved Star Field",
    )
    star_patches = star_layer.render(astrometry_stars, pixels, active_index=active_index)

    def render_photometry_panel(index: int) -> None:
        """Render photometry panel for star at given index."""
        star = astrometry_stars[index]
        timestamps, flux = light_curve_values(star)
        photometry_layer.render_light_curve(index, star.name, timestamps, flux)

    _wire_star_click_selection(
        fig, ax_astrometry, astrometry_stars, pixels, star_patches, config, render_photometry_panel
    )
    render_photometry_panel(active_index)
    return fig


def plot_target_spectroscopy(
    target: Any,
    storage: Any,
    limit: int = 15,
    figsize: tuple[int, int] = (16, 9),
    selected_star: Any | None = None,
) -> plt.Figure:
    """Create interactive 2-panel spectroscopy dashboard.

    Parameters
    ----------
    target : `Target`
        Target object.
    storage : `AbstractCatalogAccess`
        The catalog storage that holds the target's stars.
    limit : `int`, optional
        Maximum number of stars to highlight, default `15`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(16, 9)`.
    selected_star : `StellarObject` or `str` or `None`, optional
        The star whose spectrum to show first.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure instance.

    Raises
    ------
    InvalidArgumentError
        If the target has no stacked spectral image, or no extracted
        spectrum has an extraction box.
    """
    if not newest_stack_path(target, spectral=True):
        raise InvalidArgumentError(
            f"Target {getattr(target, 'id', 'unknown')!r} has no stacked_spectral_target."
        )

    _, spectral_stars, _, _ = _load_target_stars(target, storage, limit, spectral=True)
    # The extraction boxes live in the spectral stack's pixel grid, so only
    # stars that actually have a box can be drawn on it.
    spectral_stars = sorted(
        (s for s in spectral_stars if dispersion_values(s)[1] is not None),
        key=_magnitude_sort_key,
    )[:limit]
    if not spectral_stars:
        raise InvalidArgumentError(f"No extracted spectra with extraction boxes for target {target.id!r}.")

    # Close any figures left open by a previous call before creating this
    # one, so repeated calls don't accumulate Figures in pyplot's global
    # state.
    plt.close("all")

    config = VisualizationConfig()
    plt.style.use("dark_background")

    fig = plt.figure(figsize=figsize)
    gs = fig.add_gridspec(2, 2, width_ratios=[1.4, 1.0], hspace=0.4, wspace=0.28)

    ax_image = fig.add_subplot(gs[:, 0])
    ax_spectrum = fig.add_subplot(gs[0, 1])
    ax_spectrum_corrected = fig.add_subplot(gs[1, 1])

    image_layer = ImageOverlay(ax_image, config)
    dispersion_layer = DispersionOverlay(ax_image, config)
    spectrum_layer = SpectrumOverlay(ax_spectrum, fig, config, corrected_axis=ax_spectrum_corrected)

    image_layer.render(
        AstrometricsImage(newest_stack_path(target, spectral=True)).data,
        config.default_percentile,
        title=f"{target.id} - Stacked Spectral Image (extraction boxes)",
    )
    active_index = _selected_index(spectral_stars, selected_star)
    box_patches = dispersion_layer.render(spectral_stars, active_index=active_index)
    # Circle radius is the size source detection measured for each star; the
    # box sizes were already set by the extraction pipeline.
    radii = storage.read_star_radii([star.id for star in spectral_stars])
    star_circles = []
    star_positions = []
    for star in spectral_stars:
        center_x, center_y = star.spectrum.extraction.star_position_px or dispersion_values(star)[1][:2]
        star_positions.append((center_x, center_y))
        radius = float(radii.get(star.id) or config.fixed_radius)
        circle = Circle((center_x, center_y), radius, edgecolor=config.inactive_color, facecolor="none", lw=2)
        ax_image.add_patch(circle)
        star_circles.append(circle)
        ax_image.text(
            center_x + radius + 5,
            center_y,
            star.name,
            color=config.rectangle_color,
            fontsize=7,
            verticalalignment="center",
        )

    def render_spectrum_panel(index: int) -> None:
        """Render the extracted spectrum for the star at the given index."""
        star = spectral_stars[index]
        data = spectrum_values(star)
        spectrum_layer.render_spectrum(
            index,
            star.name,
            spectral_type_label(star),
            data.get("wavelengths_angstrom"),
            data.get("intensities"),
            response_corrected_intensities=data.get("response_corrected_intensities"),
        )

    def highlight_active_box(index: int) -> None:
        """Mark only the box and circle at `index` as active."""
        for i, (box, circle) in enumerate(zip(box_patches, star_circles, strict=True)):
            is_active = i == index
            if box is not None:
                box.set_edgecolor(config.active_color if is_active else config.rectangle_color)
                box.set_linewidth(3 if is_active else 2)
            if circle is not None:
                circle.set_edgecolor(config.active_color if is_active else config.inactive_color)
                circle.set_linewidth(3 if is_active else 2)

    interaction = InteractionHandler(fig, ax_image, None, config)

    def find_star_or_box(x: float, y: float) -> int | None:
        """Find the star marker or extraction box under a click.

        Checks both star circle proximity / centroid distance and
        extraction box containment.

        Parameters
        ----------
        x : `float`
            Click x-coordinate in data space.
        y : `float`
            Click y-coordinate in data space.

        Returns
        -------
        index : `int` or `None`
            Index of the matched star, or `None`.
        """
        display_point = ax_image.transData.transform((x, y))

        # 1. Direct star circle containment hit-test
        for i, circle in enumerate(star_circles):
            if circle is not None and circle.contains_point(display_point):
                return i

        # 2. Nearest star centroid hit-test with generous tolerance
        best_idx = None
        best_dist = float("inf")
        for i, (star, (cx, cy)) in enumerate(zip(spectral_stars, star_positions, strict=True)):
            radius = float(radii.get(star.id) or config.fixed_radius)
            hit_radius = max(radius * 2.5, 35.0)
            dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            if dist <= hit_radius and dist < best_dist:
                best_dist = dist
                best_idx = i

        if best_idx is not None:
            return best_idx

        # 3. Extraction box hit-test
        for i, box in enumerate(box_patches):
            if box is not None and box.contains_point(display_point):
                return i

        return None

    def on_select(index: int) -> None:
        """Highlight the clicked box and show its star's spectrum."""
        highlight_active_box(index)
        render_spectrum_panel(index)
        fig.canvas.draw_idle()

    interaction.on_find_star = find_star_or_box
    interaction.on_star_select = on_select
    interaction.connect_events()
    # matplotlib only weak-references bound-method callbacks; keep the
    # handler alive for the figure's lifetime.
    fig._star_click_interaction = interaction
    highlight_active_box(active_index)
    render_spectrum_panel(active_index)
    return fig


def plot_target_dashboard(
    target: Any,
    storage: Any,
    limit: int = 15,
    figsize: tuple[int, int] = (16, 9),
    selected_star: Any | None = None,
) -> plt.Figure:
    """Create interactive combined dashboard for a fully-processed target.

    Parameters
    ----------
    target : `Target`
        Target object.
    storage : `AbstractCatalogAccess`
        The catalog storage that holds the target's stars.
    limit : `int`, optional
        Maximum number of catalog stars to retrieve, default `15`.
    figsize : `tuple[int, int]`, optional
        Figure dimensions, default `(16, 9)`.
    selected_star : `StellarObject` or `str` or `None`, optional
        Specific star object or star ID/name to set as active selection.

    Returns
    -------
    fig : `plt.Figure`
        Matplotlib figure instance.
    """
    astrometry_stars, spectral_stars, spectral_by_id, pixels = _load_target_stars(target, storage, limit)

    has_photometry = any(s._holds_part("light_curve") for s in astrometry_stars)
    has_spectroscopy = len(spectral_stars) > 0

    active_index = _selected_index(astrometry_stars, selected_star)

    # Close any figures left open by a previous call before creating this
    # one, so repeated calls don't accumulate Figures in pyplot's global
    # state.
    plt.close("all")

    config = VisualizationConfig()
    plt.style.use("dark_background")

    fig = plt.figure(figsize=figsize)

    if has_photometry and has_spectroscopy:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.4, 1.0], height_ratios=[1, 1], wspace=0.28, hspace=0.4)
        ax_astrometry = fig.add_subplot(gs[:, 0])
        ax_photometry = fig.add_subplot(gs[0, 1])
        ax_spectrum = fig.add_subplot(gs[1, 1])
    elif has_photometry:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.4, 1.0], wspace=0.28)
        ax_astrometry = fig.add_subplot(gs[0, 0])
        ax_photometry = fig.add_subplot(gs[0, 1])
        ax_spectrum = None
    elif has_spectroscopy:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.4, 1.0], wspace=0.28)
        ax_astrometry = fig.add_subplot(gs[0, 0])
        ax_photometry = None
        ax_spectrum = fig.add_subplot(gs[0, 1])
    else:
        ax_astrometry = fig.add_subplot(1, 1, 1)
        ax_photometry = None
        ax_spectrum = None

    image_layer = ImageOverlay(ax_astrometry, config)
    star_layer = StarOverlay(ax_astrometry, config)
    photometry_layer = PhotometryOverlay(ax_photometry, fig, config) if ax_photometry is not None else None
    spectrum_layer = SpectrumOverlay(ax_spectrum, fig, config) if ax_spectrum is not None else None

    stacked_image = AstrometricsImage(newest_stack_path(target, spectral=False))
    image_layer.render(
        stacked_image.data,
        config.default_percentile,
        title=f"{target.id} - Astrometry Solved Star Field",
    )
    star_patches = star_layer.render(astrometry_stars, pixels, active_index=active_index)

    asteroid_candidates = getattr(getattr(target, "asteroid_detection", None), "candidates", None)
    if isinstance(asteroid_candidates, list) and asteroid_candidates and stacked_image.wcs is not None:
        from .layers import TrackOverlay

        TrackOverlay(ax_astrometry, config).render(asteroid_candidates, stacked_image.wcs)

    def render_side_panels(index: int) -> None:
        """Render active side panels for star at given index."""
        star = astrometry_stars[index]

        if photometry_layer is not None:
            timestamps, flux = light_curve_values(star)
            photometry_layer.render_light_curve(index, star.name, timestamps, flux)

        if spectrum_layer is not None:
            spectral_star = spectral_by_id.get(star.id)
            if spectral_star is not None:
                data = spectrum_values(spectral_star)
                spectrum_layer.render_spectrum(
                    index,
                    spectral_star.name,
                    spectral_type_label(spectral_star),
                    data.get("wavelengths_angstrom"),
                    data.get("intensities"),
                    response_corrected_intensities=data.get("response_corrected_intensities"),
                )
            else:
                ax_spectrum.clear()
                ax_spectrum.text(
                    0.5, 0.5, "No spectrum available", ha="center", va="center", color="red", fontsize=12
                )
                ax_spectrum.set_title("Spectrum Not Available")

    _wire_star_click_selection(
        fig, ax_astrometry, astrometry_stars, pixels, star_patches, config, render_side_panels
    )
    render_side_panels(active_index)
    return fig
