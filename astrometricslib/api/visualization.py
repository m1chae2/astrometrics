"""Main interface for drawing pictures of images and charts of results.

Astronomical data is stored in FITS files, which hold raw measurements that
an ordinary image viewer cannot show well. `Visualization` turns them into
pictures: `render` draws one frame, stack or array, stretched so faint detail
shows, as the bytes of a PNG or JPEG file; `plot_image` draws one as a
Matplotlib figure, optionally with the detected and the named stars marked
on it; and the ``plot_<noun>`` methods draw the charts of a target's or a
star's results. Four calls measure what the image viewer shows: one star's
profile (`measure_star`), the stars in an image (`find_stars`), the same place
on another image (`map_positions`) and the frame to blink a frame against
(`get_blink_partner`). Each method is a thin wrapper of one owner function,
named in its docstring. The pictures are made in
`pipelines/shared/image_conversions.py` and in the `visualization/` package.
"""

import os
from collections.abc import Sequence
from typing import cast

import numpy as np
from matplotlib.figure import Figure

from astrometricslib._internal.drivers.catalog_access import AbstractCatalogAccess
from astrometricslib.api._target_frames import _check_target
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.quality.blink_pair import BlinkPair
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.models.quality.position_mapping import MappedPositions
from astrometricslib.models.quality.star_profile import StarProfileMeasurement
from astrometricslib.models.star_catalog import StarOverlay
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import FrameRecord, RenderedImage, Stack, Target
from astrometricslib.pipelines.shared.position_mapping import RecordCache
from astrometricslib.pipelines.shared.stack_entries import check_stack
from astrometricslib.visualization.sky_placement import SkyPicturePlacement

__all__ = ["Visualization"]


class Visualization:
    """Draw FITS images as pictures, and plot the results of the pipelines.

    An image is given as a path, a frame record (from
    ``targets.frames.query``) or an array of pixels. A file that cannot be
    drawn raises `ProcessingError`. A chart of a target that lacks what the
    chart needs (a stack, catalog stars, a focuser temperature) raises
    `InvalidArgumentError`.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the frames folder.
    storage : `AbstractCatalogAccess`
        The database the library reads and writes. It holds the stars the
        charts and the overlays draw.
    """

    def __init__(self, config: AppConfiguration, storage: AbstractCatalogAccess) -> None:
        self._config = config
        self._storage = storage
        self._record_cache = RecordCache()

    def render(
        self,
        image: str | FrameRecord | np.ndarray,
        *,
        stretch: bool = True,
        brightness: tuple[float, float] | None = None,
        crop: tuple[float, float, int] | None = None,
        max_dimensions: int | None = None,
    ) -> RenderedImage:
        """Draw a frame, a stack or an array as a picture. Nothing is saved.

        Use it to judge an image by eye: star trailing, clouds, gradients or
        a bad stack. A stretched view of a whole stack is the picture the
        enhancement stage saved beside it (a JPEG), when that picture is
        current; every other view is drawn from the pixels as a PNG. A
        Jupyter notebook shows the result as a picture.

        Owner: astrometricslib.pipelines.shared.image_conversions.render_image

        Parameters
        ----------
        image : `str`, `FrameRecord` or `numpy.ndarray`
            The FITS file's path, a frame record, or a 2-D or color array.
            A frame that stacking moved into an ``_excluded`` folder is
            found there.
        stretch : `bool`, optional
            Brighten faint detail automatically. Defaults to `True`.
            `False` draws a straight line from the darkest to the
            brightest pixel.
        brightness : `tuple` [`float`, `float`], optional
            The pixel values to draw black and white, with a straight line
            in between. It replaces ``stretch``.
        crop : `tuple` [`float`, `float`, `int`], optional
            Zoom in on one place: the column and row of its center, counted
            from 1, and the side of the square, all in full-image pixels.
            The piece is enlarged to half of ``max_dimensions``.
        max_dimensions : `int`, optional
            Longest side of the picture, from 100 to 2000 pixels. Defaults
            to 2000.

        Returns
        -------
        picture : `RenderedImage`
            The picture's bytes, its type, the brightness range shown, its
            size and the crop.

        Notes
        -----
        Raises `ProcessingError` if the file cannot be drawn. An image of
        another type, a brightness range whose black value is not below its
        white value, or a crop that is not three numbers raises
        `InvalidArgumentError`.

        Examples
        --------
        >>> target = astrometrics.targets.get("M 13")  # doctest: +SKIP
        >>> picture = astrometrics.visualization.render(
        ...     target.stacks[0].stacked_image
        ... )  # doctest: +SKIP
        """
        from astrometricslib.pipelines.shared.image_conversions import render_image

        return render_image(
            image, stretch=stretch, brightness=brightness, crop=crop, max_dimensions=max_dimensions
        )

    def plot_image(
        self,
        image: Stack | FrameRecord | str | np.ndarray,
        *,
        overlays: Sequence[str] | str | None = None,
        crop: tuple[float, float, int] | None = None,
        stretch: bool = True,
        brightness: tuple[float, float] | None = None,
    ) -> Figure:
        """Draw a frame, a stack or an array as a figure, at full resolution.

        The first row of pixels is at the top, as in the app's viewer, and
        the axes count full-image pixels from 1, even for a crop. A notebook
        shows the figure in the page; a script in VS Code shows it in the
        Interactive Window. With ``overlays`` it marks what Image Processing
        marks.

        Owner: astrometricslib.visualization.image_display.plot_image

        Parameters
        ----------
        image : `Stack`, `FrameRecord`, `str` or `numpy.ndarray`
            A stack, a frame record, a FITS file's path, or a 2-D or color
            array.
        overlays : `Sequence` [`str`], `str` or `None`, optional
            What to mark on a file. None by default. ``"detections"``: the
            stars the astrometry run's star finder detects (small cyan
            circles), from the stack's ``<stack>_detections.json`` file
            when it is still valid. ``"stars"``: the stack's named stars
            that have photometry (yellow circles with names), from its
            ``<stack>_identification.json`` file. The title counts what
            each overlay drew, or says why it drew nothing. An array has no
            saved detections or names, so it takes none.
        crop : `tuple` [`float`, `float`, `int`], optional
            Zoom in on one place: the column and row of its center, counted
            from 1, and the side of the square, in full-image pixels.
        stretch : `bool`, optional
            Brighten faint detail automatically. Defaults to `True`. A
            stack's ``_processed.fits`` file is already stretched, so it is
            drawn as it is.
        brightness : `tuple` [`float`, `float`], optional
            The pixel values to draw black and white. It replaces
            ``stretch``.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The figure.

        Notes
        -----
        Raises `InvalidArgumentError` if an overlay is unknown, overlays are
        asked for on an array, or the brightness range or the crop is not
        valid.

        Examples
        --------
        >>> stack = target.stacks[0]
        >>> figure = astrometrics.visualization.plot_image(
        ...     stack, overlays=["detections", "stars"]
        ... )  # doctest: +SKIP
        """
        from astrometricslib.visualization.image_display import plot_image

        if isinstance(image, Stack):
            image = check_stack(image).stacked_image
        return plot_image(
            image, storage=self._storage, overlays=overlays, crop=crop, stretch=stretch, brightness=brightness
        )

    def measure_star(
        self,
        path: str,
        position: Sequence[float],
        *,
        radius_px: float | None = None,
        cut_angle_deg: float = 0.0,
        cut_half_length_px: float | None = None,
        search_radius_px: float | None = None,
    ) -> StarProfileMeasurement:
        """Measure one star's radial profile and a straight cut through it.

        Owner:
            astrometricslib.pipelines.photometry.star_inspection.measure_star_profile

        Nothing is stored. The clicked position is refined to the
        brightness-weighted centroid in a small box. The sky is the
        sigma-clipped median of a ring just outside the radius. The radial
        profile lists every pixel within the radius with its distance from
        the center and its value above the sky, and fits a round Moffat curve
        and a round Gaussian curve. The cut reads values along a straight
        line through the center (bilinear interpolation), which shows a
        one-sided flare or a close pair. A color image is averaged over its
        channels, and the result says so.

        Parameters
        ----------
        path : `str`
            A FITS image.
        position : `Sequence` [`float`]
            The star's ``(x, y)`` in 1-based pixels (as in FITS and DS9):
            the center of the first pixel is (1, 1).
        radius_px : `float`, optional
            The radius of the profile, at least 3 pixels. Taken from the
            star width when left out.
        cut_angle_deg : `float`, optional
            The cut's direction, measured from +y (increasing row) toward
            +x (increasing column), in image pixel axes. 0 runs along a
            column, 90 along a row. Defaults to 0.
        cut_half_length_px : `float`, optional
            How far the cut reaches each way from the center. Taken from
            the star width when left out.
        search_radius_px : `float`, optional
            When given, the position first moves to the brightest peak of
            the lightly smoothed image within this many pixels (capped at
            50), so a click that lands beside a star still finds it. Left
            out, only the small centroid box refines the click.

        Returns
        -------
        profile : `StarProfileMeasurement`
            Fields: ``clicked_x``, ``clicked_y``, ``center_x``, ``center_y``,
            ``sky``, ``sky_noise``, ``profile_radius_px`` and
            ``profile_values``, ``peak``, ``clipped`` with ``clipped_reason``,
            ``moffat`` and ``gaussian`` (each with ``fwhm_px``, its
            ``estimator`` and ``fwhm_on_scale_px``, ``fwhm_arcsec``,
            ``peak``, ``beta``, curve points and ``r_squared``),
            ``cut_distance_px`` and ``cut_values``, then ``cutout`` (with
            ``cutout_origin_x`` and ``cutout_origin_y``), ``snapped``,
            ``snap_distance_px``, ``star_found`` and ``not_a_star_reason``.
            The ring around the star is in the ``ring_*`` fields: its radii,
            the 5 degree direction bins, the Fourier terms
            ``ring_harmonics`` (orders 1 to 8), the neighbor stars left out
            and ``ring_note``. Every angle runs from +y toward +x, like the
            cut. ``peak_over_sky_noise``, ``edge_distance_px``,
            ``coverage_fraction``, the photometry circle and sky ring radii
            and the neighbor counts say whether the star is measurable. The
            core shape is ``star_elongation`` (from the light inside a fitted
            ellipse; a whole frame's elongation comes from Siril and reads
            higher for stretched stars),
            ``star_elongation_angle_deg``,
            ``star_elongation_position_angle_deg`` (on the sky, when the
            image is plate solved), ``star_shape_judgeable`` with
            ``star_shape_note``, and ``trailing_elongation_limit`` (the
            limit for one trailed star).

        Notes
        -----
        A position outside the image, a radius under 3 pixels or a number
        that is not finite raises `InvalidArgumentError`; a missing file
        raises `NotFoundError`.
        """
        from astrometricslib.pipelines.photometry.star_inspection import measure_star_profile

        return measure_star_profile(
            path,
            position,
            radius_px=radius_px,
            cut_angle_deg=cut_angle_deg,
            cut_half_length_px=cut_half_length_px,
            search_radius_px=search_radius_px,
        )

    def find_stars(self, path: str) -> FoundStars:
        """List the stars the astrometry run's star finder detects in an image.

        Owner:
            astrometricslib.pipelines.stacking.building_blocks.find_image_stars

        The finder subtracts a sky map that follows the image, counts a star
        reported twice once, and sizes its template from the image's own star
        width. Its roundness limits leave out stretched shapes such as nebula
        filaments, and its point-source test drops galaxy cores and knots
        (each star keeps its ``point_source`` score). A saved list is used
        while it still matches the file's size and modified time: first the
        ``<stack>_detections.json`` that the run saves beside a stack, then a
        copy in the cache folder. Else the image is searched now and the list
        is saved to the cache folder. Nothing is written to the database or
        the image.

        Parameters
        ----------
        path : `str`
            A FITS image. A raw color mosaic is refused.

        Returns
        -------
        stars : `FoundStars`
            ``stars`` (brightest first, each with ``x`` and ``y`` in 1-based
            pixels, ``flux``, ``merged`` and ``point_source``) and
            ``star_count``, then how they were found: ``finder``,
            ``kernel_fwhm_px``, ``threshold_sigma``, ``binned_on_color``,
            ``star_width_px`` (this image's star width, with its
            ``star_width_estimator``) and ``aperture_radius_px`` (the radius
            of the circle photometry measures each star in).

        Notes
        -----
        Raises `NotFoundError` if the file does not exist.
        """
        from astrometricslib.pipelines.stacking.building_blocks import find_image_stars

        # Only the other finder, which this call does not use, can give None.
        return cast("FoundStars", find_image_stars(path))

    def map_positions(
        self, from_path: str, to_path: str, *, points: Sequence[tuple[float, float]] | None = None
    ) -> MappedPositions:
        """Find where positions of one image lie on another image.

        Owner:
            astrometricslib.pipelines.stacking.position_following.map_positions

        Nothing is stored. The viewer uses this to follow a measured star
        when the image on screen changes. It tries, in order: the sky
        position (both images plate solved), a stack's registration record
        (frame to stack, stack to frame, frame to frame, or those chained
        through the sky for frames of two stacks), and, between two frames
        of one size that nothing else links, matching the frames' bright
        stars the way the set-aside check's pointing check does (trying the
        second frame as it is and turned half a revolution). The first two
        read only headers and small files, so they are fast; star matching
        reads both frames' pixels. When nothing applies, the same pixel is
        given as a guess. The answer says which method was used.

        Parameters
        ----------
        from_path, to_path : `str`
            The two FITS images.
        points : `Sequence` [`tuple` [`float`, `float`]], optional
            The ``(x, y)`` positions on the first image, in 1-based pixels
            (as in FITS and DS9). The center of the first image when left
            out.

        Returns
        -------
        mapping : `MappedPositions`
            ``method`` (``"sky"``, ``"stack alignment"``, ``"stack alignment
            + sky"``, ``"star matching"``, ``"same pixel"`` or ``"none"``),
            ``note``, and ``points``, each with ``x``, ``y``, ``mapped_x``
            and ``mapped_y`` (1-based pixels on the second image, `None`
            when the position cannot be followed, such as a frame Siril left
            out of its stack) and ``inside``.

        Notes
        -----
        Raises `NotFoundError` if an image file does not exist.
        """
        from astrometricslib.pipelines.stacking.position_following import map_positions

        roots = [
            os.path.join(str(self._config.get_library_path()), "stacks"),
            str(self._config.get_stacks_path()),
        ]
        roots = list(dict.fromkeys(os.path.realpath(root) for root in roots))
        return map_positions(from_path, to_path, points, roots, self._record_cache)

    def get_blink_partner(self, target: Target, path: str) -> BlinkPair:
        """Pick a typical frame and a reference star to blink a frame against.

        Owner:
            astrometricslib.pipelines.stacking.pre_processing.blink_pair.find_blink_partner

        Nothing is stored. The typical frame is the frame of the same night
        (the batch the set-aside step judges the frame in) whose stored
        ``frame.star_elongation`` and ``frame.sky_unevenness`` lie closest to
        the medians of that night. The reference star is a bright, isolated,
        unsaturated star near the frame center, chosen with the rules of the
        star-shape measurement. Its position in the typical frame is found by
        matching the two frames' stars. The frame may be one in the stack or
        one the stacker set aside.

        Parameters
        ----------
        target : `Target`
            The target.
        path : `str`
            The frame to examine.

        Returns
        -------
        pair : `BlinkPair`
            Fields: ``found``, ``reason``, ``path``, ``typical_path``,
            ``star_x`` and ``star_y`` (the star in ``path``),
            ``typical_star_x`` and ``typical_star_y`` (the same star in the
            typical frame), all in 1-based pixels, then ``turned``,
            ``votes``, ``session_frame_count`` and the frame size ``width``
            and ``height``. When nothing could be found, ``found`` is
            `False` and ``reason`` says why.

        Notes
        -----
        Raises `NotFoundError` if the frame file does not exist.
        """
        from astrometricslib.pipelines.stacking.pre_processing.blink_pair import find_blink_partner

        return find_blink_partner(_check_target(target), path, self._config)

    def plot_target(self, target: Target, *, star: StellarObject | None = None) -> Figure:
        """Draw the combined view of a processed target.

        The stack with its catalog stars beside the light curve and the
        spectrum of the chosen star. Clicking a star in the figure
        shows its panels.

        Owner: astrometricslib.visualization.helpers.plot_target_dashboard

        Parameters
        ----------
        target : `Target`
            The target.
        star : `StellarObject`, optional
            The star to show first. Defaults to the brightest.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if the target has no stack or no catalog
        stars.
        """
        from astrometricslib.visualization.helpers import plot_target_dashboard

        return plot_target_dashboard(target, self._storage, selected_star=star)

    def plot_star(self, star: StellarObject) -> Figure:
        """Draw one star's light curve above its spectrum.

        Owner: astrometricslib.visualization.helpers.plot_stellar_analysis

        Parameters
        ----------
        star : `StellarObject`
            The star, as ``stars.get(star_id)`` gives it.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart: one panel when the star has only a light curve or
            only a spectrum.

        Notes
        -----
        Raises `InvalidArgumentError` if the star has neither a light curve nor
        a spectrum.
        """
        from astrometricslib.visualization.helpers import plot_stellar_analysis

        return plot_stellar_analysis(star)

    def plot_light_curve(self, star: StellarObject) -> Figure:
        """Draw one star's light curve.

        Owner: astrometricslib.visualization.helpers.plot_stellar_photometry

        Parameters
        ----------
        star : `StellarObject`
            The star, as ``stars.get(star_id)`` gives it.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if the star has no light curve.
        """
        from astrometricslib.visualization.helpers import plot_stellar_photometry

        return plot_stellar_photometry(star)

    def plot_spectrum(self, star: StellarObject) -> Figure:
        """Draw one star's spectrum.

        Owner: astrometricslib.visualization.helpers.plot_stellar_spectroscopy

        Parameters
        ----------
        star : `StellarObject`
            The star, as ``stars.get(star_id)`` gives it.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if the star has no spectrum.
        """
        from astrometricslib.visualization.helpers import plot_stellar_spectroscopy

        return plot_stellar_spectroscopy(star)

    def plot_astrometry(self, stack: Stack) -> Figure:
        """Draw a stack's plate-solved star field with its catalog stars.

        Owner: astrometricslib.visualization.helpers.plot_astrometry

        Parameters
        ----------
        stack : `Stack`
            The stack, one of ``target.stacks``.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if no star of the target was detected on
        the stack.
        """
        from astrometricslib.visualization.helpers import plot_astrometry

        return plot_astrometry(check_stack(stack), self._storage)

    def plot_photometry(self, stack: Stack, *, star: StellarObject | None = None) -> Figure:
        """Draw a stack's stars beside the light curve of one of them.

        Owner: astrometricslib.visualization.helpers.plot_target_photometry

        Parameters
        ----------
        stack : `Stack`
            The stack, one of ``target.stacks``.
        star : `StellarObject`, optional
            The star whose light curve to show first. Defaults to the
            brightest.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if no star of the target was detected on
        the stack.
        """
        from astrometricslib.visualization.helpers import plot_target_photometry

        return plot_target_photometry(check_stack(stack), self._storage, selected_star=star)

    def plot_spectroscopy(self, stack: Stack, *, star: StellarObject | None = None) -> Figure:
        """Draw a spectral stack beside the spectrum of one star.

        Owner: astrometricslib.visualization.helpers.plot_target_spectroscopy

        Parameters
        ----------
        stack : `Stack`
            The stack, one of ``target.stacks``.
        star : `StellarObject`, optional
            The star whose spectrum to show first. Defaults to the first
            star with an extraction box.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if the target has no extracted spectrum
        with an extraction box.
        """
        from astrometricslib.visualization.helpers import plot_target_spectroscopy

        return plot_target_spectroscopy(check_stack(stack), self._storage, selected_star=star)

    def plot_focus(self, target: Target) -> Figure:
        """Draw how the focus followed the temperature through the nights.

        The focuser position and the temperature through the night, and the
        star width against the temperature with its slope in pixels per
        degree, so a focus drift as the telescope cools is easy to see.

        Owner:
            astrometricslib.visualization.focus_plots.plot_focus_vs_temperature

        Parameters
        ----------
        target : `Target`
            The target whose frames to read.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if no frame of the target has a focuser
        temperature.
        """
        from astrometricslib.visualization.focus_plots import plot_focus_vs_temperature

        return plot_focus_vs_temperature(target)

    def plot_asteroids(self, stack: Stack) -> Figure:
        """Draw a stack with the asteroid tracks found with it.

        Owner: astrometricslib.visualization.helpers.plot_asteroid_detection

        Parameters
        ----------
        stack : `Stack`
            The stack, one of ``target.stacks``.

        Returns
        -------
        figure : `matplotlib.figure.Figure`
            The chart.

        Notes
        -----
        Raises `InvalidArgumentError` if the stack has no file.
        """
        from astrometricslib.visualization.helpers import plot_asteroid_detection

        return plot_asteroid_detection(check_stack(stack))

    def get_star_overlay(
        self, target: Target, *, image: str | None = None, limit: int | None = None
    ) -> StarOverlay:
        """Place a target's catalog stars on an image, for drawing labels.

        Each star's pixel position comes from the image's plate solution,
        or from the pixel center saved when the star was detected on the
        target's only stack. Positions count from 1, as in FITS and DS9.

        Owner:
            astrometricslib.pipelines.shared.star_overlay.place_target_stars

        Parameters
        ----------
        target : `Target`
            The target whose stars to place.
        image : `str`, optional
            The image to place them on, such as the file the app shows. By
            default, the target's current stack.
        limit : `int` or `None`, optional
            Most stars to place, at least 1, the most useful first. `None`
            (the default) places every star found.

        Returns
        -------
        overlay : `StarOverlay`
            The placed stars, and why there are none when the image has no
            sky solution.
        """
        from astrometricslib.pipelines.shared.star_overlay import place_target_stars

        return place_target_stars(self._storage, target, image_path=image, limit=limit)

    def get_sky_picture(self, target: Target) -> SkyPicturePlacement | None:
        """Say where a target's stack picture lies on the sky.

        A sky chart lays the picture over the sky. The picture is the color
        picture when the target has one, else the stack's preview. Where it
        lies comes from the stretched stack's plate solution, distortion
        terms included: a grid of points across the picture (17 along each
        side, edges included) is mapped to the sky. The answer is kept and
        worked out again only when either file changes.

        Owner: astrometricslib.visualization.sky_placement.get_sky_picture

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        placement : `SkyPicturePlacement` or `None`
            ``picture_path``, ``width``, ``height``, ``grid_size`` and
            ``grid`` (``[ra, dec]`` pairs in degrees, ICRS, row by row from
            the picture's top-left corner). `None` when the target has no
            stretched stack, no picture or no real plate solution (only the
            mount's pointing does not count); that is a status, not an
            error.
        """
        from astrometricslib.visualization.sky_placement import get_sky_picture

        return get_sky_picture(target)
