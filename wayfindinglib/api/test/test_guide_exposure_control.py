"""Purpose: Tests for the guide exposure test on the facade.

Description: Runs `observatory.guiding._run_exposure_test` with a simulated
guide camera in place of the real one. It checks that the plate scale and
limits come from the configured equipment, that a good star gives a short
recommended exposure, and that an unreachable telescope is refused before any
exposure is sent. The real guide camera is not used.
"""

import numpy as np
import pytest

from astrometricslib.exceptions import ExternalServiceError
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.capture_night_helpers import Library, add_frames
from wayfindinglib.api.test.guiding_night_helpers import record_guiding_night
from wayfindinglib.observatory.control import hardware_operations, remote_transfer_tasks
from wayfindinglib.observatory.performance.guiding.guide_exposure_ladder import FRAMES_PER_EXPOSURE_TEST
from wayfindinglib.shared.performance_envelope import SensorLimits

_SIZE = 64
"""Width and height of the simulated guide frame, in pixels."""


class _SimulatedCamera:
    """A guide camera showing one star, brighter at longer exposures."""

    def __init__(self, flux_per_s: float) -> None:
        """Start with an empty frame."""
        self.flux_per_s = flux_per_s
        self.exposures: list[float] = []
        self._frame = np.zeros((_SIZE, _SIZE))
        self._generator = np.random.default_rng(0)

    def expose(self, seconds: float, gain: float | None = None) -> bool:
        """Take an exposure and keep the frame it makes.

        Returns
        -------
        sent : `bool`
            Always `True`.
        """
        self.exposures.append(seconds)
        rows, columns = np.mgrid[:_SIZE, :_SIZE]
        index = len(self.exposures)
        centre = (
            32.0 + 0.03 * index + self._generator.normal(0, 0.03),
            30.0 + self._generator.normal(0, 0.03),
        )
        profile = np.exp(-((columns - centre[0]) ** 2 + (rows - centre[1]) ** 2) / (2.0 * 0.7**2))
        profile /= profile.sum()
        signal = self.flux_per_s * seconds * profile
        self._frame = 100.0 + signal + self._generator.normal(0.0, 4.0, signal.shape)
        return True

    def image(self) -> np.ndarray:
        """Return the latest frame.

        Returns
        -------
        frame : `numpy.ndarray`
            The latest frame.
        """
        return self._frame


@pytest.fixture
def camera(observatory: Observatory, monkeypatch: pytest.MonkeyPatch) -> _SimulatedCamera:
    """Replace the real guide camera and its checks with a simulation.

    Returns
    -------
    camera : `_SimulatedCamera`
        The simulated guide camera, with a bright star.
    """
    simulated = _SimulatedCamera(flux_per_s=60000.0)
    monkeypatch.setattr(remote_transfer_tasks, "check_remote_connection", lambda context: True)
    monkeypatch.setattr(
        hardware_operations,
        "guide_expose",
        lambda context, seconds, gain=None: simulated.expose(seconds, gain),
    )
    monkeypatch.setattr(hardware_operations, "guide_image", lambda context: simulated.image())
    monkeypatch.setattr(
        "wayfindinglib.observatory.performance.nights.envelope_assembly.sensor_limits_for_camera",
        lambda name, config=None: SensorLimits("Guider", 65532.0, "test", 65000.0, "test", False),
    )
    monkeypatch.setattr(
        "wayfindinglib.observatory.performance.guiding.guide_exposure_ladder_tasks.time.sleep", lambda _: None
    )
    return simulated


def test_a_bright_star_recommends_the_shortest_exposure(
    observatory: Observatory, camera: _SimulatedCamera, library: Library
) -> None:
    """Verify the plate scale and a short exposure come from the equipment."""
    for day in range(6):
        record_guiding_night(observatory, day)
        add_frames(library, day)

    test = observatory.guiding._run_exposure_test((0.5, 1.0), frames_per_exposure=6)

    assert test.plate_scale_arcsec_per_px == pytest.approx(206.265 * 3.75 / 120.0)
    assert test.guiding_rms_limit_arcsec is not None
    assert test.recommended_exposure_s == pytest.approx(0.5)
    assert len(camera.exposures) == 12


def test_the_declared_number_of_frames_is_taken_when_none_is_named(
    observatory: Observatory, camera: _SimulatedCamera, library: Library
) -> None:
    """Verify leaving the frame count out takes the declared count."""
    for day in range(6):
        record_guiding_night(observatory, day)
        add_frames(library, day)

    observatory.guiding._run_exposure_test((0.5, 1.0))

    assert len(camera.exposures) == 2 * FRAMES_PER_EXPOSURE_TEST.default


def test_an_unreachable_telescope_is_refused_before_any_exposure(
    observatory: Observatory, camera: _SimulatedCamera, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify nothing is sent to the camera when the host is unreachable."""
    monkeypatch.setattr(remote_transfer_tasks, "check_remote_connection", lambda context: False)

    with pytest.raises(ExternalServiceError, match="not reachable"):
        observatory.guiding._run_exposure_test()

    assert camera.exposures == []
