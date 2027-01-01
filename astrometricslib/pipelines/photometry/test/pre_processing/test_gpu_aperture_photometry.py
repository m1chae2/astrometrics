"""Tests of the GPU measurement and of its fall back to the CPU.

The test that runs the kernel is skipped on a machine with no usable NVIDIA
card. The others run everywhere: they check the probe, the fall back when
CuPy cannot be imported, and the fall back when the card fails during a frame.
"""

import importlib
import logging
import sys

import numpy as np
import pytest

from astrometricslib._internal.drivers import gpu as gpu_driver
from astrometricslib.foundation.warn_once import warn_once
from astrometricslib.pipelines.photometry.pre_processing import gpu_aperture_photometry as gpu_module
from astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry import (
    FrameBatchMeasurement,
    measure_frame_batch,
    resolve_geometry,
)
from astrometricslib.pipelines.photometry.pre_processing.gpu_aperture_photometry import (
    GpuPhotometryUnavailableError,
    gpu_photometry_is_available,
    measure_frame_batch_on_gpu,
    measure_frame_batch_preferring_gpu,
)
from astrometricslib.pipelines.photometry.test.pre_processing.test_batch_aperture_photometry import (
    NOISE,
    SATURATION_ADU,
    build_scene,
    detections_of,
)

# How far the GPU's flux may differ from the CPU's, in flux errors. The pixels
# go to the card as 32-bit floats, which hold every whole-number ADU exactly
# and a measured frame to 6e-8 relative, far below the noise.
GPU_FLUX_TOLERANCE_IN_ERRORS = 0.01

needs_gpu = pytest.mark.skipif(not gpu_photometry_is_available(), reason="no usable NVIDIA GPU with CuPy")


def run_both(scene: dict, with_neighbors: bool = True) -> tuple[dict, dict]:
    """Make the arguments of one call and the CPU result that goes with them.

    Parameters
    ----------
    scene : `dict`
        The scene from `build_scene`.
    with_neighbors : `bool`, optional
        Give the call the detected-star list.

    Returns
    -------
    arguments, cpu : `dict`, `dict`
        The keyword arguments, and the CPU batch's fields as a dict.
    """
    arguments = {
        "saturation_threshold_adu": SATURATION_ADU,
        "noise": NOISE,
        "neighbors": detections_of(scene) if with_neighbors else None,
    }
    cpu = measure_frame_batch(scene["data"], scene["start_x"], scene["start_y"], scene["refine"], **arguments)
    return arguments, {name: getattr(cpu, name) for name in FrameBatchMeasurement.__dataclass_fields__}


@needs_gpu
@pytest.mark.parametrize("with_neighbors", [False, True])
def test_gpu_agrees_with_the_cpu_batch_within_a_hundredth_of_an_error(with_neighbors: bool) -> None:
    """The kernel is within 0.01 flux errors of the CPU batch."""
    scene = build_scene()
    arguments, cpu = run_both(scene, with_neighbors)
    gpu = measure_frame_batch_on_gpu(
        scene["data"].astype(np.float32), scene["start_x"], scene["start_y"], scene["refine"], **arguments
    )

    for name in ("centroid_refined", "was_measured", "is_saturated", "crowded"):
        assert np.array_equal(getattr(gpu, name), cpu[name]), name
    measured = cpu["was_measured"]
    flux_difference = np.abs(gpu.flux_adu - cpu["flux_adu"])[measured] / cpu["flux_error_adu"][measured]
    assert flux_difference.max() < GPU_FLUX_TOLERANCE_IN_ERRORS
    assert np.allclose(gpu.sky_adu_per_pixel[measured], cpu["sky_adu_per_pixel"][measured], atol=1e-3)
    assert np.allclose(gpu.masked_sky_fraction, cpu["masked_sky_fraction"])
    assert np.allclose(gpu.x, cpu["x"], atol=1e-4)


@needs_gpu
def test_gpu_agrees_with_the_cpu_batch_on_a_calibrated_frame() -> None:
    """With raw pixels and a flat beside it, both measure the same."""
    scene = build_scene()
    raw = scene["data"]
    rows, columns = raw.shape
    y, x = np.mgrid[0:rows, 0:columns]
    flat = (1.0 - 0.2 * (((x - columns / 2) / columns) ** 2 + ((y - rows / 2) / rows) ** 2)).astype(
        np.float32
    )
    arguments = {
        "saturation_threshold_adu": SATURATION_ADU,
        "noise": NOISE,
        "neighbors": detections_of(scene),
        "raw": raw,
        "flat": flat,
        "dark_current_e_per_pixel": 3.0,
    }
    positions = (scene["start_x"], scene["start_y"], scene["refine"])

    cpu = measure_frame_batch(raw / flat, *positions, **arguments)
    gpu = measure_frame_batch_on_gpu((raw / flat).astype(np.float32), *positions, **arguments)

    measured = cpu.was_measured
    assert np.array_equal(gpu.is_saturated, cpu.is_saturated)
    assert np.array_equal(gpu.centroid_refined, cpu.centroid_refined)
    assert np.allclose(gpu.peak_adu[measured], cpu.peak_adu[measured])
    difference = np.abs(gpu.flux_adu - cpu.flux_adu)[measured] / cpu.flux_error_adu[measured]
    assert difference.max() < GPU_FLUX_TOLERANCE_IN_ERRORS
    assert np.allclose(gpu.flux_error_adu[measured], cpu.flux_error_adu[measured], rtol=1e-4)


def test_the_probe_is_false_when_cuda_finds_no_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no CUDA device, the probe says no and gives no kernel."""
    monkeypatch.setattr(gpu_driver, "count_cuda_devices", lambda: 0)

    assert not gpu_photometry_is_available()
    assert gpu_driver.compile_kernel("", "aperture_batch", ()) is None


def test_the_probe_is_false_for_a_window_too_wide_for_the_cards_shared_memory() -> None:
    """A window needing a sort of over 2,048 values uses the CPU."""
    wide = resolve_geometry(radius=15.0, annulus_inner=25.0, annulus_outer=40.0)

    assert not gpu_photometry_is_available(wide)


def test_without_cupy_the_probe_is_false_and_the_cpu_batch_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """When `import cupy` fails, the frame is measured on the CPU."""
    scene = build_scene()
    arguments, cpu = run_both(scene)
    try:
        monkeypatch.setitem(sys.modules, "cupy", None)
        importlib.reload(gpu_driver)
        assert not gpu_driver.HAS_CUPY
        assert gpu_driver.count_cuda_devices() == 0
        assert not gpu_photometry_is_available()
        result = measure_frame_batch_preferring_gpu(
            scene["data"], scene["start_x"], scene["start_y"], scene["refine"], **arguments
        )
    finally:
        monkeypatch.undo()
        importlib.reload(gpu_driver)

    assert np.array_equal(result.flux_adu, cpu["flux_adu"])


@pytest.mark.parametrize(
    "error", [RuntimeError("CUDA out of memory"), GpuPhotometryUnavailableError("no card")]
)
def test_a_failure_on_the_card_falls_back_to_the_cpu_and_warns_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    """A card error sends the frame to the CPU with one warning in all."""
    scene = build_scene()
    arguments, cpu = run_both(scene)
    monkeypatch.setattr(gpu_driver, "HAS_CUPY", True)
    monkeypatch.setattr(gpu_driver, "count_cuda_devices", lambda: 1)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Stand in for the card failing in the middle of a frame."""
        raise error

    monkeypatch.setattr(gpu_module, "measure_frame_batch_on_gpu", fail)
    warn_once.cache_clear()
    with caplog.at_level(logging.WARNING, logger=gpu_module.logger.name):
        first = measure_frame_batch_preferring_gpu(
            scene["data"], scene["start_x"], scene["start_y"], scene["refine"], **arguments
        )
        second = measure_frame_batch_preferring_gpu(
            scene["data"], scene["start_x"], scene["start_y"], scene["refine"], **arguments
        )

    assert np.array_equal(first.flux_adu, cpu["flux_adu"])
    assert np.array_equal(second.flux_adu, cpu["flux_adu"])
    assert len([record for record in caplog.records if record.levelno == logging.WARNING]) == 1


@pytest.mark.parametrize(
    ("radius", "inner", "outer"), [(4.0, 7.0, 12.0), (3.7, 6.3, 11.4), (6.0, 10.5, 18.0), (2.0, 3.0, 4.5)]
)
def test_the_ring_sort_is_large_enough_for_every_position_of_the_star(
    radius: float, inner: float, outer: float
) -> None:
    """The ring sort holds the ring pixels at any fraction of a pixel."""
    geometry = resolve_geometry(radius, inner, outer)
    size = gpu_module._ring_sort_size(geometry)
    half = geometry.window_half_width
    offsets = np.arange(-half, half + 1)
    rng = np.random.default_rng(3)
    most = 0
    for fraction_x, fraction_y in rng.uniform(-0.5, 0.5, (400, 2)):
        squared = (offsets[None, :] - fraction_x) ** 2 + (offsets[:, None] - fraction_y) ** 2
        most = max(most, int(((squared >= inner**2) & (squared < outer**2)).sum()))

    assert size >= most
    assert size & (size - 1) == 0
