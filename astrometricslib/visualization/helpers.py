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
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path

from .interaction_handler import InteractionHandler
from .layers import (
    DispersionOverlay,
    ImageOverlay,
    PhotometryOverlay,
    SpectrumOverlay,
    StarOverlay,
    resolve_star_radius,
)
from .spectroscopy_field_access import get_spectroscopy_field
from .star_field_visualization import _AnalysisView
from .visualization_config import VisualizationConfig


def _extract_spectrum_data(star: Any) -> dict[str, Any]:
    """Pull a star's raw spectrum values out of whatever shape `star` is.

    Accepts a real `StellarObject` (reads its `spectroscopy` result), a
    dict shaped like one (a nested `"spectroscopy"` key), or a bare
    dict that already IS the spectrum data.

    Returns
    -------
    spectrum_data : `dict`
        With `"wavelengths_angstrom"`, `"intensities"`,
        `"quantum_efficiency_corrected_intensities"` and
        `"response_corrected_intensities"` if any were found, or empty if
        this star has no spectrum yet.
    """
    spectroscopy = getattr(star, "spectroscopy", None)
    if spectroscopy is not None and spectroscopy.wavelengths_angstrom:
        return {
            "wavelengths_angstrom": spectroscopy.wavelengths_angstrom,
            "intensities": spectroscopy.intensities,
            "quantum_efficiency_corrected_intensities": spectroscopy.quantum_efficiency_corrected_intensities,
            "response_corrected_intensities": spectroscopy.response_corrected_intensities,
        }
    if isinstance(star, dict):
        return star.get("spectroscopy") or star
    return {}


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
) -> plt.Axes:
    """Render a 2D FITS image with star selection circles and text labels.

    Parameters
    ----------
    image_data : `np.ndarray`, optional
        2D pixel array of the FITS image.
    stellar_objects : `list`, optional
        List of stellar objects or coordinate dicts.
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
        `image_data` is `None`.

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

    layer_image.render(image_data, percentile, title=title)
    layer_stars.render(stellar_objects, active_index=active_index, limit=limit)

    if draw_dispersion_rectangles:
        layer_dispersion = DispersionOverlay(ax, config)
        layer_dispersion.render(stellar_objects, active_index=active_index, limit=limit)

    plt.show()
    return ax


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
        or fits_path.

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
        Flexible keyword arguments for context or stellar_objects.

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
    lc_objects = [
        obj
        for obj in raw_objects
        if getattr(obj, "photometry", None) is not None
        and getattr(obj.photometry, "timestamps", None)
        and len(obj.photometry.timestamps) > 0
    ]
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
    star : `Any`
        Stellar object containing a `.photometry` attribute.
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
        If the star has no photometry attribute or data.
    """
    photometry = getattr(star, "photometry", None)
    if photometry is None:
        raise InvalidArgumentError("Provided stellar object has no photometry attribute or data.")

    if ax is None:
        plt.style.use("dark_background")
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure

    config = VisualizationConfig()
    photometry_layer = PhotometryOverlay(ax, fig, config)

    timestamps = getattr(photometry, "timestamps", None)
    fluxes = getattr(photometry, "fluxes_detrended", None) or getattr(photometry, "fluxes_normalized", None)
    star_name = getattr(star, "name", "Star")
    is_var = getattr(star, "is_variable_candidate", False)

    photometry_layer.render_light_curve(
        0,
        star_name,
        timestamps,
        fluxes,
        is_variable_candidate=is_var,
    )
    return fig


def plot_stellar_spectroscopy(
    star: Any,
    ax: plt.Axes | None = None,
    figsize: tuple[int, int] = (9, 5),
) -> plt.Figure:
    """Render a single star's 1D wavelength spectrum.

    Parameters
    ----------
    star : `Any`
        Stellar object containing spectrum data.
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
    spectrum_data = _extract_spectrum_data(star)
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

    star_name = getattr(star, "name", "Star")
    spectral_type = getattr(star, "stellar_spectral_type", "")
    qe_intensities = spectrum_data.get("quantum_efficiency_corrected_intensities")

    spectrum_layer.render_spectrum(
        0,
        star_name,
        spectral_type,
        wavelengths,
        intensities,
        quantum_efficiency_corrected_intensities=qe_intensities,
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
    star : `Any`
        Stellar object containing light curve and/or spectrum data.
    spectral_star : `Any`, optional
        Separate spectroscopy star object if spectroscopy is stored separately.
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
    has_photo = getattr(star, "photometry", None) is not None

    target_spec_star = spectral_star or star
    spec_data = _extract_spectrum_data(target_spec_star)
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
    """Sort key for visually brightest star first, robust to bad magnitudes.

    Parameters
    ----------
    obj : `Any`
        Stellar object.

    Returns
    -------
    key : `float`
        Magnitude value or float('inf').
    """
    magnitude = getattr(obj, "magnitude", None)
    if magnitude in (None, "") or float(magnitude) <= 0:
        return float("inf")
    return float(magnitude)


def _load_target_stars(
    target: Any, storage: Any, limit: int, stack_attribute: str = "stacking"
) -> tuple[list, list, dict]:
    """Fetch astrometry-identified and spectroscopy-extracted stars for target.

    Parameters
    ----------
    target : `Any`
        Target object.
    storage : `AbstractCatalogAccess`
        The catalog storage that holds the star records.
    limit : `int`
        Maximum number of astrometry stars to retrieve.
    stack_attribute : `str`, optional
        The target stack the chart draws on: ``"stacking"`` (the imaging
        stack, default) or ``"spectral_stacking"``. Only that stack must
        exist. A spectral-only chart does not need catalog-identified
        stars from the imaging stack.

    Returns
    -------
    astrometry_stars : `list`
        Astrometry catalog stars.
    spectral_stars : `list`
        Spectroscopy extracted stars.
    spectral_by_id : `dict`
        Mapping from star ID to spectroscopy star object.

    Raises
    ------
    InvalidArgumentError
        If the required stacked image or the catalog stars are missing.
    """
    if not newest_stack_path(target, spectral=stack_attribute == "spectral_stacking"):
        raise InvalidArgumentError(f"Target {getattr(target, 'id', 'unknown')!r} has no stacked_image.")
    spectral_only = stack_attribute == "spectral_stacking"

    target_id = getattr(target, "id", "")
    # Only this target's stars are read from the database, not the whole
    # catalog of every target ever imaged.
    from astrometricslib.pipelines.shared.star_catalog_queries import StarFilters, query_stars

    all_objects = list(query_stars(storage, StarFilters(target_id=target_id), include=["light_curves"]))

    astrometry_stars = sorted(
        (
            obj
            for obj in all_objects
            if target_id in getattr(obj, "target_ids", [])
            and getattr(obj, "stellar_spectral_type", "") != "Cluster"
            and not getattr(obj, "id", "").startswith("Star_")
        ),
        key=_magnitude_sort_key,
    )[:limit]

    if not astrometry_stars and not spectral_only:
        raise InvalidArgumentError(f"No catalog-identified stars found for target {target_id!r}.")

    spectral_stars = [
        obj
        for obj in all_objects
        if target_id in getattr(obj, "target_ids", [])
        and getattr(obj.spectroscopy, "dispersion_angle", None) is not None
    ]
    spectral_by_id = {getattr(star, "id", ""): star for star in spectral_stars}

    return astrometry_stars, spectral_stars, spectral_by_id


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


def _find_star_index(astrometry_stars: list, x: float, y: float, config: VisualizationConfig) -> int | None:
    """Locate the star nearest a clicked point, within the marker radius.

    Parameters
    ----------
    astrometry_stars : `list`
        Stars to search, in the same order as their drawn patches.
    x : `float`
        Click x coordinate, in the same data space as each star's
        `star_data` centroid.
    y : `float`
        Click y coordinate, in the same data space as each star's
        `star_data` centroid.
    config : `VisualizationConfig`
        Supplies the fallback hit-test radius (`fixed_radius`) for stars
        with no `radius_px`, matching what `StarOverlay` draws.

    Returns
    -------
    int | None
        Index of the nearest star within range, or `None`.
    """
    best_idx = None
    best_dist = float("inf")
    for i, obj in enumerate(astrometry_stars):
        star_data = getattr(obj, "star_data", {})
        star_x = star_data.get("xcentroid", star_data.get("x_centroid"))
        star_y = star_data.get("ycentroid", star_data.get("y_centroid"))
        if star_x is None or star_y is None:
            continue
        radius = resolve_star_radius(obj, config.fixed_radius)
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
    star_patches : `list`
        The Circle patches drawn by `StarOverlay.render`, one per star.
    config : `VisualizationConfig`
        Color configuration for active/inactive star markers.
    on_select : `Callable[[int], None]`
        Called with the newly active star's index, after its marker
        is highlighted, so the caller can re-render its own panel(s).
    """
    interaction = InteractionHandler(fig, ax_astrometry, None, config)
    interaction.on_find_star = lambda x, y: _find_star_index(astrometry_stars, x, y, config)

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
    astrometry_stars, _, _ = _load_target_stars(target, storage, limit)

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
    star_layer.render(astrometry_stars, active_index=0)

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
    astrometry_stars, _, _ = _load_target_stars(target, storage, limit)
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
    star_patches = star_layer.render(astrometry_stars, active_index=active_index)

    def render_photometry_panel(index: int) -> None:
        """Render photometry panel for star at given index."""
        star = astrometry_stars[index]
        photometry = getattr(star, "photometry", None)
        timestamps = photometry.timestamps if photometry else None
        flux = (
            (photometry.fluxes_detrended if photometry.fluxes_detrended else photometry.fluxes_normalized)
            if photometry
            else None
        )
        photometry_layer.render_light_curve(
            index,
            getattr(star, "name", ""),
            timestamps,
            flux,
            is_variable_candidate=getattr(star, "is_variable_candidate", False),
        )

    _wire_star_click_selection(
        fig, ax_astrometry, astrometry_stars, star_patches, config, render_photometry_panel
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

    _, spectral_stars, _ = _load_target_stars(target, storage, limit, stack_attribute="spectral_stacking")
    # The extraction boxes live in the spectral stack's pixel grid, so only
    # stars that actually have a box can be drawn on it.
    spectral_stars = sorted(
        (s for s in spectral_stars if get_spectroscopy_field(s, "rectangle") is not None),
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
    # Circle radius is the size source detection measured for each star
    # (`radius_px`); the box sizes were already set by the extraction pipeline.
    star_circles = []
    star_positions = []
    for star in spectral_stars:
        center_x, center_y = (
            get_spectroscopy_field(star, "star_position_px") or get_spectroscopy_field(star, "rectangle")[:2]
        )
        star_positions.append((center_x, center_y))
        radius = resolve_star_radius(star, config.fixed_radius)
        circle = Circle((center_x, center_y), radius, edgecolor=config.inactive_color, facecolor="none", lw=2)
        ax_image.add_patch(circle)
        star_circles.append(circle)
        ax_image.text(
            center_x + radius + 5,
            center_y,
            getattr(star, "name", ""),
            color=config.rectangle_color,
            fontsize=7,
            verticalalignment="center",
        )

    def render_spectrum_panel(index: int) -> None:
        """Render the extracted spectrum for the star at the given index."""
        star = spectral_stars[index]
        data = _extract_spectrum_data(star)
        spectrum_layer.render_spectrum(
            index,
            getattr(star, "name", ""),
            getattr(star, "stellar_spectral_type", ""),
            data.get("wavelengths_angstrom"),
            data.get("intensities"),
            quantum_efficiency_corrected_intensities=data.get("quantum_efficiency_corrected_intensities"),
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
            radius = resolve_star_radius(star, config.fixed_radius)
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
    astrometry_stars, spectral_stars, spectral_by_id = _load_target_stars(target, storage, limit)

    has_photometry = any(getattr(s, "photometry", None) is not None for s in astrometry_stars)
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
    star_patches = star_layer.render(astrometry_stars, active_index=active_index)

    asteroid_candidates = getattr(getattr(target, "asteroid_detection", None), "candidates", None)
    if isinstance(asteroid_candidates, list) and asteroid_candidates and stacked_image.wcs is not None:
        from .layers import TrackOverlay

        TrackOverlay(ax_astrometry, config).render(asteroid_candidates, stacked_image.wcs)

    def render_side_panels(index: int) -> None:
        """Render active side panels for star at given index."""
        star = astrometry_stars[index]

        if photometry_layer is not None:
            photometry = getattr(star, "photometry", None)
            timestamps = photometry.timestamps if photometry else None
            flux = None
            if photometry:
                flux = (
                    photometry.fluxes_detrended
                    if photometry.fluxes_detrended
                    else photometry.fluxes_normalized
                )
            photometry_layer.render_light_curve(
                index,
                getattr(star, "name", ""),
                timestamps,
                flux,
                is_variable_candidate=getattr(star, "is_variable_candidate", False),
            )

        if spectrum_layer is not None:
            spectral_star = spectral_by_id.get(getattr(star, "id", ""))
            if spectral_star is not None:
                data = _extract_spectrum_data(spectral_star)
                spectrum_layer.render_spectrum(
                    index,
                    getattr(spectral_star, "name", ""),
                    getattr(spectral_star, "stellar_spectral_type", ""),
                    data.get("wavelengths_angstrom"),
                    data.get("intensities"),
                    quantum_efficiency_corrected_intensities=data.get(
                        "quantum_efficiency_corrected_intensities"
                    ),
                    response_corrected_intensities=data.get("response_corrected_intensities"),
                )
            else:
                ax_spectrum.clear()
                ax_spectrum.text(
                    0.5, 0.5, "No spectrum available", ha="center", va="center", color="red", fontsize=12
                )
                ax_spectrum.set_title("Spectrum Not Available")

    _wire_star_click_selection(fig, ax_astrometry, astrometry_stars, star_patches, config, render_side_panels)
    render_side_panels(active_index)
    return fig
