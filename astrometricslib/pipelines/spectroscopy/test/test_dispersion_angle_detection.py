"""Purpose: Validate the sign convention of auto-detected dispersion angles.

Description: `detect_dispersion_angle` measures a trace's tilt from image
data, and that angle is later fed back into
`SpectroscopyInstrument.get_dispersion_vector()` (via
`self.config.dispersion_angle_degrees`) to build the extraction line and
the visual overlay rectangle. The horizontal branch used to negate the
measured slope's arctan, which -- unlike the vertical branch, where the
negation is mathematically required by `get_dispersion_vector`'s 90-degree
base angle -- reproduced a dispersion vector tilted in the *opposite*
direction from the star's real streak whenever a horizontal-dispersion
camera had any real rotation. These tests catch that class of regression
directly: an angle that isn't self-consistent with
`get_dispersion_vector()` is a real, silent extraction-corrupting bug, not
just a cosmetic one.

A second, independent consumer of the same `detect_dispersion_angle()`
value -- `extract_with_flare_mask[_traced]`'s per-column tilt tracking,
used for the ZWO ASI533MM Pro flare-masking extraction path -- expects
the *opposite* sign convention from `get_dispersion_vector()` for
horizontal dispersion (the two already agree for vertical). Fixing the
`get_dispersion_vector()` side alone silently broke this second consumer,
so `_extract_via_flare_mask` applies a compensating sign flip for
horizontal orientation before calling into the extractor; the tests below
verify the actual end-to-end extracted signal follows the real trace
rather than checking an intermediate angle value in isolation.
"""

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.pipelines.spectroscopy.pipeline import (
    DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES,
    DISPERSION_ANGLE_ROI_HALF_WIDTH_PX,
    DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX,
    SpectroscopyPipeline,
    _capped_extraction_radius_px,
    _drop_spurious_trail_detections,
    _is_inside_dispersion_trail,
    _safe_dispersion_angle_roi_half_width_px,
    _star_brightness_for_comparison,
    find_neighbor_contamination_windows,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig


class MockAstrometricsImage(AstrometricsImage):
    """Mock AstrometricsImage that accepts a direct array input."""

    def __init__(self, data: np.ndarray) -> None:
        """Initialize MockAstrometricsImage with given data."""
        self._data = data
        self._header = {}
        self._wcs = None

    @property
    def data(self) -> np.ndarray:
        """Image array data."""
        return self._data

    @property
    def header(self) -> dict[str, Any]:
        """Image headers dict."""
        return self._header


def _build_pipeline(orientation: str) -> SpectroscopyPipeline:
    """Build a `SpectroscopyPipeline` with a fixed, known dispersion box.

    Returns
    -------
    pipeline : `SpectroscopyPipeline`
        The constructed pipeline.
    """
    camera = CameraConfig(
        name="TestCam",
        pixel_size_um=3.76,
        sensor_width_px=900,
        sensor_height_px=900,
        sensor_min_wavelength=350.0,
        sensor_max_wavelength=900.0,
    )
    config = SpectroscopyConfig(
        camera=camera,
        grating_distance_mm=16.5,
        dispersion_orientation=orientation,
        dispersion_direction="positive",
        dispersion_start_px=200.0,
    )
    return SpectroscopyPipeline(config=config)


def _build_tilted_trace(
    orientation: str, star_pos: tuple[float, float], offset_px: float, length_px: float, true_slope: float
) -> np.ndarray:
    """Build a synthetic image with a known-tilted trace.

    Returns
    -------
    data : `np.ndarray`
        The synthetic image array.
    """
    rng = np.random.default_rng(0)
    data = 10.0 + rng.normal(0, 0.5, size=(900, 900))
    x_star, y_star = star_pos
    data[int(y_star), int(x_star)] = 500.0

    if orientation == "horizontal":
        for x in range(int(x_star + offset_px), int(x_star + offset_px + length_px)):
            y = round(y_star + true_slope * (x - (x_star + offset_px)))
            if 5 <= y < data.shape[0] - 6:
                data[y - 5 : y + 6, x] = 100.0 + rng.normal(0, 2, size=11)
    else:
        for y in range(int(y_star + offset_px), int(y_star + offset_px + length_px)):
            x = round(x_star + true_slope * (y - (y_star + offset_px)))
            if 5 <= x < data.shape[1] - 6:
                data[y, x - 5 : x + 6] = 100.0 + rng.normal(0, 2, size=11)
    return data


@pytest.mark.parametrize("true_slope", [0.15, -0.15])
def test_horizontal_detected_angle_round_trips_through_dispersion_vector(true_slope: float) -> None:
    """A horizontal trace's detected angle must reproduce its own slope.

    Feeding the detected angle back through `get_dispersion_vector()`
    (exactly as `resolve_global_dispersion_angle` does) must reproduce
    the same slope sign and magnitude that was actually measured in the
    image, not its mirror image.
    """
    pipeline = _build_pipeline("horizontal")
    star_pos = (400.0, 400.0)
    offset_px = pipeline.instrument.zero_order_offset_px
    length_px = pipeline.instrument.expected_length_px
    data = _build_tilted_trace("horizontal", star_pos, offset_px, length_px, true_slope)
    image = MockAstrometricsImage(data)

    detected_angle = pipeline.detect_dispersion_angle(image, star_pos)

    pipeline.instrument.config.dispersion_angle_degrees = detected_angle
    vec = pipeline.instrument.get_dispersion_vector()
    implied_slope = vec[1] / vec[0]

    assert implied_slope == pytest.approx(true_slope, abs=0.05)


@pytest.mark.parametrize("true_slope", [0.15, -0.15])
def test_vertical_detected_angle_round_trips_through_dispersion_vector(true_slope: float) -> None:
    """A vertical trace's detected angle must reproduce its own slope.

    Guards the vertical branch's negation (which is mathematically
    required by `get_dispersion_vector`'s 90-degree base angle, unlike
    the horizontal branch) against ever being "corrected" away by a
    future change that assumes the same fix applies to both branches.
    """
    pipeline = _build_pipeline("vertical")
    star_pos = (400.0, 400.0)
    offset_px = pipeline.instrument.zero_order_offset_px
    length_px = pipeline.instrument.expected_length_px
    data = _build_tilted_trace("vertical", star_pos, offset_px, length_px, true_slope)
    image = MockAstrometricsImage(data)

    detected_angle = pipeline.detect_dispersion_angle(image, star_pos)

    pipeline.instrument.config.dispersion_angle_degrees = detected_angle
    vec = pipeline.instrument.get_dispersion_vector()
    implied_slope = vec[0] / vec[1]

    assert implied_slope == pytest.approx(true_slope, abs=0.05)


def _build_pipeline_asi533(orientation: str) -> SpectroscopyPipeline:
    """Build an ASI533-named `SpectroscopyPipeline` (flare-mask path).

    Returns
    -------
    pipeline : `SpectroscopyPipeline`
        The constructed pipeline.
    """
    camera = CameraConfig(
        name="ZWO ASI533MM Pro",
        pixel_size_um=3.76,
        sensor_width_px=900,
        sensor_height_px=900,
        sensor_min_wavelength=350.0,
        sensor_max_wavelength=900.0,
    )
    config = SpectroscopyConfig(
        camera=camera,
        grating_distance_mm=16.5,
        dispersion_orientation=orientation,
        dispersion_direction="positive",
        dispersion_start_px=200.0,
        extraction_method="fixed",
        use_flare_mask_extraction=True,
    )
    return SpectroscopyPipeline(config=config)


def _build_tilted_trace_from_anchor(
    orientation: str, star_pos: tuple[float, float], offset_px: float, length_px: float, true_slope: float
) -> np.ndarray:
    """Build a synthetic image whose trace runs straight through the star.

    This is the physically correct model for a real optical tilt, and
    what `extract_with_flare_mask`'s per-column dynamic centering
    assumes when following the trace outward from the anchor.

    Returns
    -------
    data : `np.ndarray`
        The synthetic image array.
    """
    rng = np.random.default_rng(3)
    data = 10.0 + rng.normal(0, 0.5, size=(900, 900))
    x_star, y_star = star_pos
    data[int(y_star), int(x_star)] = 500.0

    if orientation == "horizontal":
        for x in range(int(x_star + offset_px), int(x_star + offset_px + length_px)):
            y = round(y_star + true_slope * (x - x_star))
            if 5 <= y < data.shape[0] - 6:
                data[y - 5 : y + 6, x] = 150.0 + rng.normal(0, 3, size=11)
    else:
        for y in range(int(y_star + offset_px), int(y_star + offset_px + length_px)):
            x = round(x_star + true_slope * (y - y_star))
            if 5 <= x < data.shape[1] - 6:
                data[y, x - 5 : x + 6] = 150.0 + rng.normal(0, 3, size=11)
    return data


@pytest.mark.parametrize("orientation", ["horizontal", "vertical"])
@pytest.mark.parametrize("true_slope", [0.03, -0.03, 0.06, -0.06])
def test_flare_mask_extraction_follows_a_real_tilted_trace(orientation: str, true_slope: float) -> None:
    """The ASI533 flare-mask path must extract the real trace, not noise.

    With auto-detection enabled, the extracted intensities for a
    tilted trace must sit well above the background level -- if the
    sign convention feeding `extract_with_flare_mask[_traced]` were
    wrong, the per-column window would walk away from the real trace
    and this would silently return near-background noise instead.
    """
    pipeline = _build_pipeline_asi533(orientation)
    star_pos = (400.0, 400.0)
    offset_px = 200.0
    length_px = 250.0
    data = _build_tilted_trace_from_anchor(orientation, star_pos, offset_px, length_px, true_slope)
    image = MockAstrometricsImage(data)

    result = pipeline._process_single_star(image, star_pos, auto_detect_angle=True)
    intensities = np.array(result["intensities"])

    # Background-only columns sum to ~10 * 11 == 110; a correctly
    # followed trace (peak ~150 over an 11px window) should average
    # well above that.
    assert intensities.mean() > 300.0


def test_roi_half_width_is_unchanged_with_no_close_neighbour() -> None:
    """A neighbour far beyond the ROI leaves the default half-width alone."""
    half_width = _safe_dispersion_angle_roi_half_width_px(
        (100.0, 100.0), [(500.0, 100.0)], "vertical", trail_length_px=600.0
    )

    assert half_width == DISPERSION_ANGLE_ROI_HALF_WIDTH_PX.default


def test_roi_half_width_shrinks_to_the_midpoint_of_a_close_neighbour() -> None:
    """A close neighbour shrinks the ROI to stop exactly at its midpoint."""
    # 10 px away in x, "vertical" orientation reads the x axis: half-width
    # must stop at 5 px so the ROI's edge never reaches the neighbour. Its
    # y is identical to the star's own, well inside one trail length, so
    # its own trail really could reach into this star's strip.
    half_width = _safe_dispersion_angle_roi_half_width_px(
        (100.0, 100.0), [(110.0, 100.0)], "vertical", trail_length_px=600.0
    )

    assert half_width == pytest.approx(5.0)


def test_roi_half_width_never_shrinks_below_the_floor() -> None:
    """An extremely close neighbour still leaves a usable minimum width."""
    half_width = _safe_dispersion_angle_roi_half_width_px(
        (100.0, 100.0), [(102.0, 100.0)], "vertical", trail_length_px=600.0
    )

    assert half_width == DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX.default


def test_roi_half_width_reads_the_axis_matching_orientation() -> None:
    """Horizontal dispersion measures neighbour distance along y, not x."""
    # Same neighbour: far in x (would not shrink "vertical"), close in y
    # (must shrink "horizontal"). Its position on the other axis (108 for
    # "vertical"'s y-overlap check, 500 for "horizontal"'s x-overlap
    # check) is well within one trail length of the star's own, so its
    # trail really could reach into this star's strip either way.
    neighbor = [(500.0, 108.0)]

    vertical_half_width = _safe_dispersion_angle_roi_half_width_px(
        (100.0, 100.0), neighbor, "vertical", trail_length_px=600.0
    )
    horizontal_half_width = _safe_dispersion_angle_roi_half_width_px(
        (100.0, 100.0), neighbor, "horizontal", trail_length_px=600.0
    )

    assert vertical_half_width == DISPERSION_ANGLE_ROI_HALF_WIDTH_PX.default
    assert horizontal_half_width == pytest.approx(4.0)


def test_roi_half_width_ignores_a_neighbour_whose_trail_cannot_reach_here() -> None:
    """A neighbour whose own trail cannot reach this strip must not narrow it.

    Reproduces a real incident: reprocessing a standard star (Vega)
    measured its own dispersion angle at 2.11 degrees in isolation, but
    only 0.92 degrees as part of a real multi-star batch that happened to
    include an unrelated field star -- close to it in projection along the
    perpendicular axis, but far along the dispersion axis. Every star's
    trail is the same length, so that neighbour's own trail could never
    reach anywhere near this star's strip. The previous, perpendicular-
    axis-only distance check treated it as a contamination risk anyway,
    needlessly narrowing the ROI and degrading the standard star's own
    angle measurement (and the spectral classification that depends on
    it) for no real reason.
    """
    close_in_x_far_in_y = [(105.0, 5000.0)]

    half_width = _safe_dispersion_angle_roi_half_width_px(
        (100.0, 100.0), close_in_x_far_in_y, "vertical", trail_length_px=600.0
    )

    assert half_width == DISPERSION_ANGLE_ROI_HALF_WIDTH_PX.default


def _add_tilted_trace(
    data: np.ndarray,
    orientation: str,
    star_pos: tuple[float, float],
    offset_px: float,
    length_px: float,
    true_slope: float,
    seed: int,
) -> None:
    """Draw one more tilted trace onto an existing synthetic image, in place.

    Returns nothing; `data` is modified directly.
    """
    rng = np.random.default_rng(seed)
    x_star, y_star = star_pos
    if orientation == "horizontal":
        for x in range(int(x_star + offset_px), int(x_star + offset_px + length_px)):
            y = round(y_star + true_slope * (x - (x_star + offset_px)))
            if 5 <= y < data.shape[0] - 6:
                data[y - 5 : y + 6, x] = 100.0 + rng.normal(0, 2, size=11)
    else:
        for y in range(int(y_star + offset_px), int(y_star + offset_px + length_px)):
            x = round(x_star + true_slope * (y - (y_star + offset_px)))
            if 5 <= x < data.shape[1] - 6:
                data[y, x - 5 : x + 6] = 100.0 + rng.normal(0, 2, size=11)


def test_a_close_neighbour_no_longer_biases_the_shared_angle() -> None:
    """Two close, differently-tilted traces must not blend into one angle.

    Reproduces the real Albireo bug: two stars closer together (15 px)
    than the previous fixed 20 px ROI half-width, each with its own
    dispersed trace. Before the ROI was shrunk to respect a close
    neighbour, `detect_dispersion_angle`'s single line fit mixed pixels
    from both traces and returned neither star's true angle. With the fix,
    the angle resolved for the primary star must match its own trace, not
    some value pulled toward its neighbour's very different slope.
    """
    pipeline = _build_pipeline("vertical")
    star_a_pos = (400.0, 400.0)
    star_b_pos = (415.0, 400.0)  # 15 px away: inside the old fixed 20 px half-width.
    offset_px = pipeline.instrument.zero_order_offset_px
    length_px = pipeline.instrument.expected_length_px
    # A small, realistic tilt (matching the few degrees seen on real data):
    # large enough to detect, small enough that it stays inside the
    # narrowed ROI for most of the trace's length, the same way the
    # existing round-trip tests need their trace to stay inside a (wider)
    # ROI for theirs.
    true_slope_a = 0.02
    # Untilted, so B's trace never drifts toward A's strip and this test
    # isolates the ROI-width bug from any incidental trail crossing.
    true_slope_b = 0.0

    rng = np.random.default_rng(0)
    data = 10.0 + rng.normal(0, 0.5, size=(900, 900))
    _add_tilted_trace(data, "vertical", star_a_pos, offset_px, length_px, true_slope_a, seed=1)
    _add_tilted_trace(data, "vertical", star_b_pos, offset_px, length_px, true_slope_b, seed=2)
    image = MockAstrometricsImage(data)

    pipeline.process_image(image, target_stars=[star_a_pos, star_b_pos], auto_detect_angle=True)

    vec = pipeline.instrument.get_dispersion_vector()
    implied_slope = vec[0] / vec[1]

    assert implied_slope == pytest.approx(true_slope_a, abs=0.02)


def test_shared_angle_comes_from_the_star_with_a_visible_trail_not_the_first_star() -> None:
    """A first star with no trail must not decide the batch-wide angle.

    Reproduces the real Albireo bug: the first star listed had no visible
    dispersed trail, so its angle fit followed noise (about -0.8 degrees)
    and every star's box was drawn tilted the wrong way, while the second
    star's own trail clearly leaned the other way. The shared angle must
    come from the star whose trail is actually visible.
    """
    pipeline = _build_pipeline("vertical")
    trail_less_star_pos = (200.0, 400.0)
    trailed_star_pos = (600.0, 400.0)
    offset_px = pipeline.instrument.zero_order_offset_px
    length_px = pipeline.instrument.expected_length_px
    true_slope = -0.04

    rng = np.random.default_rng(0)
    data = 10.0 + rng.normal(0, 0.5, size=(900, 900))
    _add_tilted_trace(data, "vertical", trailed_star_pos, offset_px, length_px, true_slope, seed=1)
    image = MockAstrometricsImage(data)

    pipeline.process_image(
        image, target_stars=[trail_less_star_pos, trailed_star_pos], auto_detect_angle=True
    )

    vec = pipeline.instrument.get_dispersion_vector()
    implied_slope = vec[0] / vec[1]

    assert implied_slope == pytest.approx(true_slope, abs=0.02)


def test_shared_angle_is_left_alone_when_no_star_shows_a_trail() -> None:
    """With no visible trail anywhere, the configured angle must be kept."""
    pipeline = _build_pipeline("vertical")
    configured_angle = pipeline.instrument.config.dispersion_angle_degrees
    rng = np.random.default_rng(0)
    image = MockAstrometricsImage(10.0 + rng.normal(0, 0.5, size=(900, 900)))

    pipeline.process_image(image, target_stars=[(200.0, 400.0), (600.0, 400.0)], auto_detect_angle=True)

    assert pipeline.instrument.config.dispersion_angle_degrees == pytest.approx(configured_angle)


def test_extraction_radius_shrinks_so_a_close_neighbours_boxes_do_not_overlap() -> None:
    """Two trails 16.7 px apart must get boxes that fit between them.

    Reproduces the real Albireo pair: 21 px wide boxes (radius 10) on trails
    16.7 px apart overlapped by about 4 px. The capped radius must give a
    box `2 * radius + 1` wide that is no wider than the separation.
    """
    radius = _capped_extraction_radius_px(
        (1507.9, 1498.3), [(1524.6, 1504.7)], np.array([0.0, 1.0]), 631.8, default_radius_px=10
    )

    assert radius == 7
    assert 2 * radius + 1 <= 16.7


def test_extraction_radius_tolerates_a_separation_a_tenth_of_a_pixel_short_of_a_box() -> None:
    """Albireo B sits 8.97 to 9.07 px from A; 8.95 px must still give radius 4.

    A box of radius 4 is 9 px wide. Positions are good to about 0.1 px, so a
    shortfall of that size must not shrink the radius to 3; a larger one
    still does.
    """
    along = np.array([0.0, 1.0])
    kept = _capped_extraction_radius_px((1500.0, 1000.0), [(1508.95, 1000.0)], along, 631.8, 10)
    shrunk = _capped_extraction_radius_px((1500.0, 1000.0), [(1508.8, 1000.0)], along, 631.8, 10)

    assert kept == 4
    assert shrunk == 3


def test_extraction_radius_ignores_a_neighbour_whose_trail_is_far_along_the_axis() -> None:
    """A star more than one trail length away along the axis cannot overlap."""
    radius = _capped_extraction_radius_px(
        (1500.0, 1000.0), [(1505.0, 2000.0)], np.array([0.0, 1.0]), 631.8, default_radius_px=10
    )

    assert radius == 10


def test_extraction_radius_uses_distance_across_a_tilted_trail() -> None:
    """The gap is measured across the trail direction, not along the x axis.

    With the trails tilted, a neighbour 300 px further along the trail sits
    about 14 px further sideways in x, but is no closer across the trail.
    """
    tilt = np.radians(2.72)
    along = np.array([-np.sin(tilt), np.cos(tilt)])
    across_gap = 30.0
    star = (1500.0, 1000.0)
    across = np.array([-along[1], along[0]])
    neighbor = (
        star[0] + 300.0 * along[0] + across_gap * across[0],
        star[1] + 300.0 * along[1] + across_gap * across[1],
    )

    radius = _capped_extraction_radius_px(star, [neighbor], along, 631.8, default_radius_px=20)

    assert radius == 14


def test_the_extended_target_never_re_detects_the_tilt_on_the_nebula(monkeypatch: pytest.MonkeyPatch) -> None:
    """A nebula's own tilt fit is meaningless, so it must reuse the shared one.

    Reproduces the real M 57 bug: the nebula's extraction ran with
    `auto_detect_angle=True`, fitted a line through its ring images and
    stored -3 degrees, where the stars' trails leaned +2 degrees. The
    nebula and the ordinary stars are now processed in the very same
    batch (no separate `wide_pipeline` instance), so this checks the
    same guarantee at its new source: `resolve_global_dispersion_angle`
    must never submit the extended target's own position for its own
    tilt fit, only real stars.
    """
    pipeline = _build_pipeline("vertical")
    measured_positions: list[tuple[float, float]] = []

    def record_measurement(
        self: SpectroscopyPipeline,
        image: AstrometricsImage,
        star_pos: tuple[float, float],
        roi_half_width_px: float = DISPERSION_ANGLE_ROI_HALF_WIDTH_PX.default,
    ) -> tuple[float, float]:
        """Record which position was offered for a tilt fit, without fitting.

        Returns
        -------
        angle_deg, contrast_sigma : `tuple` [`float`, `float`]
            A fixed, confident measurement, so this position always wins.
        """
        measured_positions.append(star_pos)
        return 5.0, 50.0

    monkeypatch.setattr(SpectroscopyPipeline, "measure_dispersion_trail", record_measurement)
    nebula = SpectralPlacement(star_id="Nebula", x=700.0, y=700.0, position_source="target")
    pipeline._extended_radii = {nebula.star_id: 60}
    star = _star(400.0, 400.0)
    image = MockAstrometricsImage(np.zeros((900, 900)))

    pipeline.resolve_global_dispersion_angle(image, [nebula, star])

    assert (700.0, 700.0) not in measured_positions
    assert (400.0, 400.0) in measured_positions
    assert pipeline.config.dispersion_angle_degrees == pytest.approx(5.0)


def _build_trace_through_the_star(
    star_pos: tuple[float, float], offset_px: float, length_px: float, slope: float
) -> np.ndarray:
    """Build an image whose vertical trace leans about the star.

    Real trails start at the star's zero order and lean from there, so the
    trace's line passes through the star.

    Returns
    -------
    data : `numpy.ndarray`
        The noisy image with the trace added.
    """
    rng = np.random.default_rng(5)
    data = 10.0 + rng.normal(0, 0.5, size=(900, 900))
    x_star, y_star = star_pos
    for y in range(int(y_star + offset_px), int(y_star + offset_px + length_px)):
        x = round(x_star + slope * (y - y_star))
        data[y, x - 3 : x + 4] = 100.0 + rng.normal(0, 2, size=7)
    return data


def test_a_narrow_strip_still_finds_a_leaning_trail() -> None:
    """A strip narrower than the trail's drift must not pull the angle upright.

    Reproduces the real M 57 result: a 3 px strip fixed on the star's own
    vertical line lost the trail as it leaned away and returned 1.6 degrees
    where the trail leans about 2.9. Following the trail with the strip must
    recover the real tilt.
    """
    pipeline = _build_pipeline("vertical")
    star_pos = (400.0, 300.0)
    offset_px = pipeline.instrument.zero_order_offset_px
    length_px = pipeline.instrument.expected_length_px
    true_slope = -0.05  # dx/dy: a trail leaning left by 2.9 degrees
    data = _build_trace_through_the_star(star_pos, offset_px, length_px, true_slope)

    angle, contrast_sigma = pipeline.measure_dispersion_trail(MockAstrometricsImage(data), star_pos, 3.0)

    pipeline.instrument.config.dispersion_angle_degrees = angle
    vec = pipeline.instrument.get_dispersion_vector()
    assert vec[0] / vec[1] == pytest.approx(true_slope, abs=0.005)
    assert contrast_sigma > 5.0


def test_pure_noise_scores_low_contrast_even_with_a_narrow_strip() -> None:
    """The contrast that gates an angle must stay low on pure noise."""
    pipeline = _build_pipeline("vertical")
    rng = np.random.default_rng(6)
    image = MockAstrometricsImage(10.0 + rng.normal(0, 0.5, size=(900, 900)))

    _angle, contrast_sigma = pipeline.measure_dispersion_trail(image, (400.0, 300.0), 3.0)

    assert contrast_sigma < 5.0


def _star(x: float, y: float, sharpness: float | None = None, flux: float | None = None) -> dict[str, float]:
    """Build a detection row carrying a position, sharpness and flux.

    Returns
    -------
    star : `dict`
        A stand-in for a detected source, as `_drop_spurious_trail_detections`,
        `_is_inside_dispersion_trail` and `find_neighbor_contamination_windows`
        read it.
    """
    row = {"xcentroid": x, "ycentroid": y}
    if sharpness is not None:
        row["sharpness"] = sharpness
    if flux is not None:
        row["flux"] = flux
    return row


def test_is_inside_dispersion_trail_true_for_a_point_on_the_trail() -> None:
    """A point along the trail axis, within its length, is inside it."""
    is_inside = _is_inside_dispersion_trail(
        (1479.0, 1894.0),
        (1492.8, 1501.9),
        np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
    )

    assert is_inside


def test_is_inside_dispersion_trail_false_beyond_the_trail_length() -> None:
    """A point past where the trail ends is not inside it."""
    is_inside = _is_inside_dispersion_trail(
        (1492.8, 3000.0),
        (1492.8, 1501.9),
        np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
    )

    assert not is_inside


def test_is_inside_dispersion_trail_false_off_to_the_side() -> None:
    """A point far to the side of the trail's line is not inside it."""
    is_inside = _is_inside_dispersion_trail(
        (1600.0, 1800.0),
        (1492.8, 1501.9),
        np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
    )

    assert not is_inside


def test_drop_spurious_trail_detections_drops_a_dim_point_in_a_bright_stars_trail() -> None:
    """A low-sharpness point sitting in Vega's own trail is dropped.

    Reproduces the real incident: Vega's master stack contains a bright,
    localized spectral feature ~392 px along its own trail that
    DAOStarFinder reported as a separate "star" (sharpness 0.268), which
    then legitimately narrowed the dispersion-angle ROI as if it were a
    real, close neighbour -- degrading Vega's own angle measurement and
    spectral classification for a neighbour that was never really there.
    """
    vega = _star(1492.8, 1501.9, sharpness=0.36)
    trail_artifact = _star(1479.0, 1894.0, sharpness=0.268)

    kept = _drop_spurious_trail_detections(
        [vega, trail_artifact],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
    )

    assert kept == [vega]


def test_drop_spurious_trail_detections_keeps_a_sharp_real_companion() -> None:
    """A real, sharp star inside a brighter star's trail region is kept.

    Reproduces Albireo: its two real components are only ~17 px apart,
    so the fainter one's position legitimately falls inside the primary's
    trail region. Its detection is compact and star-like (sharpness 0.72
    on real data), unlike a spurious point on a trail, so it must survive
    this filter -- geometry inside a trail is not enough by itself to drop
    a candidate.
    """
    primary = _star(400.0, 400.0, sharpness=0.69)
    companion = _star(415.0, 400.0, sharpness=0.72)

    kept = _drop_spurious_trail_detections(
        [primary, companion],
        dispersion_vector=np.array([1.0, 0.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
    )

    assert kept == [primary, companion]


def test_drop_spurious_trail_detections_keeps_a_dim_star_outside_any_trail() -> None:
    """A low-sharpness star far from any brighter star's trail is kept.

    Low sharpness alone must not be enough to drop a candidate -- a real,
    faint field star can legitimately be less sharp than a bright one.
    Only the combination of low sharpness *and* sitting inside a brighter
    star's own trail is treated as likely spurious.
    """
    bright_star = _star(1492.8, 1501.9, sharpness=0.36)
    faint_unrelated_star = _star(80.1, 1994.8, sharpness=0.30)

    kept = _drop_spurious_trail_detections(
        [bright_star, faint_unrelated_star],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
    )

    assert kept == [bright_star, faint_unrelated_star]


def _linear_instrument() -> SimpleNamespace:
    """Build a fake instrument whose wavelength grows 1 nm per pixel of offset.

    Returns
    -------
    instrument : `SimpleNamespace`
        Stands in for `SpectroscopyInstrument`, giving
        `find_neighbor_contamination_windows` a deterministic, easy to
        hand-check `wavelength_at_pixel_offset`.
    """
    return SimpleNamespace(wavelength_at_pixel_offset=lambda px_offset: 500.0 + px_offset)


def test_find_neighbor_contamination_windows_flags_a_star_on_the_trail() -> None:
    """A neighbour whose position lands inside the box is flagged.

    The neighbour sits 300 px along the trail and dead-centre across it,
    so its own (assumed box-width-wide) image should be flagged across
    280-320 px -- 780-820 nm at 1 nm/px, i.e. 7800-8200 Angstrom -- with
    its flux read relative to the target's own.
    """
    neighbor = _star(1000.0, 1300.0, flux=50.0)

    windows = find_neighbor_contamination_windows(
        (1000.0, 1000.0),
        200.0,
        [neighbor],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert len(windows) == 1
    assert windows[0]["wavelength_low_angstrom"] == pytest.approx(7800.0)
    assert windows[0]["wavelength_high_angstrom"] == pytest.approx(8200.0)
    assert windows[0]["neighbor_flux_ratio"] == pytest.approx(0.25)


def test_find_neighbor_contamination_windows_flags_a_bright_stars_second_order_on_its_line() -> None:
    """A bright star earlier on the line puts its second order in the box.

    Vega's stack: GAT 1160 sits 558 px along Vega's line and 1 px across it,
    and its extracted spectrum was 0.57% of Vega's at half the wavelength. Here
    the bright neighbour is 500 px before this star (flux 100 times as much).
    Its second-order light starts 120 px past its zero order, 380 px before
    this star's zero order, so it covers the whole box, 620-1250 nm at 1 nm
    per px.
    """
    windows = find_neighbor_contamination_windows(
        (1000.0, 2000.0),
        1.0,
        [_star(1000.0, 1500.0, flux=100.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert len(windows) == 1
    assert windows[0]["wavelength_low_angstrom"] == pytest.approx(6200.0)
    assert windows[0]["wavelength_high_angstrom"] == pytest.approx(12500.0)
    assert windows[0]["neighbor_flux_ratio"] == pytest.approx(100.0)


def test_find_neighbor_contamination_windows_flags_a_bright_stars_negative_order() -> None:
    """A star about 900 px behind a 100 times brighter one gets a window.

    The neighbour's negative first order runs 120 to 750 px before it, so it
    covers 150 to 780 px past this star's zero order. The box runs 120 to
    750 px, so the part reached is 150 to 750 px, 650 to 1250 nm at 1 nm per
    px.
    """
    windows = find_neighbor_contamination_windows(
        (1000.0, 1000.0),
        1.0,
        [_star(1000.0, 1900.0, flux=100.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert len(windows) == 1
    assert windows[0]["wavelength_low_angstrom"] == pytest.approx(6500.0)
    assert windows[0]["wavelength_high_angstrom"] == pytest.approx(12500.0)
    assert windows[0]["neighbor_flux_ratio"] == pytest.approx(100.0)


def test_find_neighbor_contamination_windows_ignores_a_faint_neighbours_negative_order() -> None:
    """A neighbour only twice as bright puts too little light in the box."""
    windows = find_neighbor_contamination_windows(
        (1000.0, 1000.0),
        1.0,
        [_star(1000.0, 1900.0, flux=2.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert windows == []


def test_find_neighbor_contamination_windows_ignores_a_neighbours_spectra_when_it_is_not_bright_enough() -> (
    None
):
    """A neighbour too faint for its second order to matter is not flagged.

    Second-order light is at most 2% of the neighbour's brightness, so the
    neighbour must be 5 times as bright as this star to matter. At 4 times it
    does not, and a neighbour of unknown flux cannot be judged.
    """
    for neighbor_flux, star_flux in ((4.0, 1.0), (None, 1.0)):
        windows = find_neighbor_contamination_windows(
            (1000.0, 2000.0),
            star_flux,
            [_star(1000.0, 1500.0, flux=neighbor_flux)],
            dispersion_vector=np.array([0.0, 1.0]),
            offset_px=120.0,
            length_px=630.0,
            perpendicular_tolerance_px=20.0,
            instrument=_linear_instrument(),
        )
        assert windows == []


def test_find_neighbor_contamination_windows_ignores_a_bright_star_across_the_line() -> None:
    """A bright neighbour whose line is far to the side leaves no window."""
    windows = find_neighbor_contamination_windows(
        (1000.0, 2000.0),
        1.0,
        [_star(1200.0, 1500.0, flux=100.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert windows == []


def test_find_neighbor_contamination_windows_ignores_a_star_beyond_the_trail() -> None:
    """A neighbour past where the trail ends is not flagged."""
    windows = find_neighbor_contamination_windows(
        (1000.0, 1000.0),
        200.0,
        [_star(1000.0, 3000.0, flux=50.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert windows == []


def test_find_neighbor_contamination_windows_ignores_a_star_off_to_the_side() -> None:
    """A neighbour on-length but far across the trail is not flagged."""
    windows = find_neighbor_contamination_windows(
        (1000.0, 1000.0),
        200.0,
        [_star(1100.0, 1300.0, flux=50.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert windows == []


def test_find_neighbor_contamination_windows_gives_no_ratio_without_flux() -> None:
    """A flagged neighbour with no known flux gets a `None` ratio, not a guess.

    A missing input must not be silently treated as a zero or a match.
    """
    windows = find_neighbor_contamination_windows(
        (1000.0, 1000.0),
        200.0,
        [_star(1000.0, 1300.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert len(windows) == 1
    assert windows[0]["neighbor_flux_ratio"] is None


def test_find_neighbor_contamination_windows_never_flags_the_target_itself() -> None:
    """A star's own trace does not flag itself, unlike a shape-based detector.

    This is the property that makes this approach immune to the failure
    that `reject_narrow_contaminants` had: a target is never included in
    its own `neighbor_stars` list, and even if it were, its own position
    projects to `along_trail == 0`, outside `offset_px` (which starts past
    zero), so it could never be geometrically "inside its own trail".
    """
    target_pos = (1000.0, 1000.0)
    windows = find_neighbor_contamination_windows(
        target_pos,
        200.0,
        [_star(*target_pos, flux=200.0)],
        dispersion_vector=np.array([0.0, 1.0]),
        offset_px=120.0,
        length_px=630.0,
        perpendicular_tolerance_px=20.0,
        instrument=_linear_instrument(),
    )

    assert windows == []


def test_star_brightness_for_comparison_prefers_calibrated_photometry() -> None:
    """Calibrated photometry wins over the spectral image's own raw flux.

    A star carrying both a prior photometry run and this frame's own
    single-frame detection flux should compare on the calibrated,
    multi-frame value -- the more reliable one.
    """
    star = SpectralPlacement(
        star_id="HD 1", x=100.0, y=100.0, position_source="placed", flux=999.0, brightness=42.0
    )

    assert _star_brightness_for_comparison(star) == pytest.approx(42.0)


def test_star_brightness_for_comparison_falls_back_without_photometry() -> None:
    """A star with no prior photometry compares on its raw detection flux."""
    star = _star(100.0, 100.0, flux=17.0)

    assert _star_brightness_for_comparison(star) == pytest.approx(17.0)


def test_star_brightness_for_comparison_is_none_with_neither() -> None:
    """A star with no photometry and no detection flux compares as unknown."""
    star = _star(100.0, 100.0)

    assert _star_brightness_for_comparison(star) is None


def _resolve_angle_from_stars(
    monkeypatch: pytest.MonkeyPatch, star_measurements: list[tuple[float, float, float]]
) -> float:
    """Resolve the batch-wide angle for stars whose own measurements are set.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to replace the per-star trail measurement.
    star_measurements : `list` [`tuple` [`float`, `float`, `float`]]
        One `(x, angle, contrast)` per star. The star sits at `(x, 100)`
        and its measurement is looked up by that `x`.

    Returns
    -------
    angle : `float`
        The angle the pipeline adopted, in degrees.
    """
    pipeline = _build_pipeline("vertical")
    by_x = {x: (angle, contrast) for x, angle, contrast in star_measurements}

    def fixed_measurement(
        self: SpectroscopyPipeline,
        image: AstrometricsImage,
        star_pos: tuple[float, float],
        roi_half_width_px: float = DISPERSION_ANGLE_ROI_HALF_WIDTH_PX.default,
    ) -> tuple[float, float]:
        """Return the angle and contrast set for the star at `star_pos`.

        Returns
        -------
        angle_deg, contrast_sigma : `tuple` [`float`, `float`]
            The values set for this star.
        """
        return by_x[star_pos[0]]

    monkeypatch.setattr(SpectroscopyPipeline, "measure_dispersion_trail", fixed_measurement)
    stars = [_star(x, 100.0) for x, _, _ in star_measurements]
    pipeline.resolve_global_dispersion_angle(MockAstrometricsImage(np.zeros((900, 900))), stars)
    return pipeline.config.dispersion_angle_degrees


def _scattered_star_measurements() -> list[tuple[float, float, float]]:
    """Make 30 stars scattering 0.1 degree about 4.0, one of them blended.

    The 0.1 degree scatter is the star-to-star spread measured on Navi,
    M 27 and M 13. The clearest star (a blend of two trails) reads 0.4
    degree off, as the 24,000 sigma star did on Navi.

    Returns
    -------
    star_measurements : `list` [`tuple` [`float`, `float`, `float`]]
        `(x, angle, contrast)` per star.
    """
    random_generator = np.random.default_rng(236)
    star_measurements = [
        (20.0 + 25.0 * index, 4.0 + float(random_generator.normal(0.0, 0.1)), 3000.0 - 50.0 * index)
        for index in range(29)
    ]
    star_measurements.append((800.0, 4.4, 24000.0))
    return star_measurements


def test_the_batch_angle_ignores_one_blended_clearest_trail(monkeypatch: pytest.MonkeyPatch) -> None:
    """One blended trail, even the clearest, must not set the batch angle.

    Reproduces Navi (#236): the star with the clearest "trail" was two
    trails blended and read 0.4 degree off, which tilted the box of the
    target star by about 3.5 px across its length.
    """
    angle = _resolve_angle_from_stars(monkeypatch, _scattered_star_measurements())

    assert abs(angle - 4.0) < 0.05


def test_the_batch_angle_stays_within_the_tolerance_when_one_star_is_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Removing any one star moves the batch angle less than the tolerance.

    This is the #236 acceptance check: the old rule (take the clearest
    star) moved by 0.15 to 0.4 degree when the star list changed.
    """
    star_measurements = _scattered_star_measurements()
    full_angle = _resolve_angle_from_stars(monkeypatch, star_measurements)

    for removed in range(len(star_measurements)):
        kept = star_measurements[:removed] + star_measurements[removed + 1 :]
        assert (
            abs(_resolve_angle_from_stars(monkeypatch, kept) - full_angle)
            < DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES
        )


def test_the_batch_angle_stays_within_the_tolerance_when_one_star_is_added(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adding one very clear, off-angle star stays within the tolerance."""
    star_measurements = _scattered_star_measurements()
    base_angle = _resolve_angle_from_stars(monkeypatch, star_measurements)

    with_extra = [*star_measurements, (850.0, 5.0, 90000.0)]

    assert (
        abs(_resolve_angle_from_stars(monkeypatch, with_extra) - base_angle)
        < DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES
    )


def test_the_batch_angle_keeps_the_configured_angle_when_no_trail_is_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no clear trail, the configured angle stays."""
    pipeline_default = _build_pipeline("vertical").config.dispersion_angle_degrees

    angle = _resolve_angle_from_stars(monkeypatch, [(100.0, 7.0, 1.0), (200.0, 8.0, 2.0)])

    assert angle == pipeline_default


def test_resolve_global_dispersion_angle_reports_whether_it_adopted_an_angle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return True for an adopted angle and False when none is clear."""
    star = _star(400.0, 400.0)
    image = MockAstrometricsImage(np.zeros((900, 900)))
    for contrast_sigma, expected in ((50.0, True), (0.0, False)):
        pipeline = _build_pipeline("vertical")
        monkeypatch.setattr(
            SpectroscopyPipeline,
            "measure_dispersion_trail",
            lambda self, image, star_pos, roi_half_width_px=0.0, sigma=contrast_sigma: (5.0, sigma),
        )

        assert pipeline.resolve_global_dispersion_angle(image, [star]) is expected
