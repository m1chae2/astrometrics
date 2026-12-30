"""Purpose: Tests for `observatory.guiding.measure_brightness`.

Description: The picture file is turned into numbers and checked against a
known picture, compressed or not. The call itself runs with a stand-in guide
camera and a stand-in PHD2: it must refuse while anything else may use the
camera, and take nothing when it refuses.
"""

import io
import zlib
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.exceptions import (
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
    PermissionDeniedError,
)
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.observatory.control import guide_brightness, hardware_operations


def fits_bytes(image: np.ndarray) -> bytes:
    """Write an array as a FITS file in memory.

    Returns
    -------
    data : `bytes`
        The file.
    """
    buffer = io.BytesIO()
    fits.PrimaryHDU(image).writeto(buffer)
    return buffer.getvalue()


def test_a_picture_becomes_6_by_8_block_medians() -> None:
    """Each block's median, the full scale, the saturated share and noise."""
    generator = np.random.default_rng(3)
    image = np.zeros((120, 160), dtype=float)
    for row in range(6):
        for column in range(8):
            image[row * 20 : (row + 1) * 20, column * 20 : (column + 1) * 20] = (
                1000 * row + 100 * column + 500
            )
    image += generator.normal(0.0, 10.0, image.shape)
    image[0:3, 0:20] = 65535  # saturated: 60 of 19200 pixels
    data = fits_bytes(np.clip(image, 0, 65535).astype(np.uint16))

    result = guide_brightness.summarize_picture(data, 0.5, 120.0)

    assert len(result.block_levels) == 6 and all(len(row) == 8 for row in result.block_levels)
    assert result.block_levels[2][3] == pytest.approx(2800, abs=5)
    assert result.block_levels[5][7] == pytest.approx(6200, abs=5)
    assert result.full_scale == pytest.approx(65535.0)
    assert result.saturated_fraction == pytest.approx(60 / 19200)
    assert result.noise == pytest.approx(10.0, rel=0.1)
    assert (result.exposure_s, result.gain) == (0.5, 120.0)
    assert all(type(value) is float for row in result.block_levels for value in row)


@pytest.mark.parametrize(("dtype", "full_scale"), [(np.uint8, 255.0), (np.uint16, 65535.0)])
def test_the_full_scale_comes_from_the_header(dtype: type, full_scale: float) -> None:
    """The bit depth of the file, not the values in it, sets full scale."""
    data = fits_bytes(np.full((60, 80), 100, dtype=dtype))

    result = guide_brightness.summarize_picture(data, 1.0, None)

    assert result.full_scale == pytest.approx(full_scale)
    assert result.saturated_fraction == pytest.approx(0.0)
    assert result.gain is None


def test_compressed_pictures_are_read() -> None:
    """INDI may send zlib or FITS-compressed pictures."""
    image = np.full((60, 80), 1234, dtype=np.uint16)
    packed = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(image)]).writeto(packed)

    for data in (zlib.compress(fits_bytes(image)), packed.getvalue()):
        result = guide_brightness.summarize_picture(data, 1.0, None)
        assert result.block_levels[0][0] == pytest.approx(1234.0)
        assert result.full_scale == pytest.approx(65535.0)


@pytest.mark.parametrize(
    "data",
    [b"not a picture", b"SIMPLE but broken", fits_bytes(np.ones((60, 80), dtype=np.float32))],
)
def test_anything_but_a_whole_number_fits_picture_is_refused(data: bytes) -> None:
    """A native or damaged picture is a typed error."""
    with pytest.raises(HardwareError):
        guide_brightness.summarize_picture(data, 1.0, None)


class _Phd2Session:
    """A stand-in PHD2 connection."""

    def __init__(self, state: str | Exception, stays_open: bool = True) -> None:
        """Answer `state`, or raise it."""
        self.state = state
        self.is_open = stays_open
        self.closed = False

    def get_app_state(self) -> str:
        """Give the state, or fail when the stand-in was built to fail.

        Returns
        -------
        state : `str`
            PHD2's state name.
        """
        if isinstance(self.state, Exception):
            raise self.state
        return self.state

    def close(self) -> None:
        """Remember that the connection was closed."""
        self.closed = True


class _Camera:
    """Stands in for `hardware_operations.capture_guide_picture`."""

    def __init__(self) -> None:
        """Start with nothing taken."""
        self.taken: list[tuple[float, float | None, float]] = []

    def __call__(self, context: Any, exposure_s: float, gain: float | None, timeout_s: float) -> Any:
        """Take a flat grey picture.

        Returns
        -------
        picture : `types.SimpleNamespace`
            The data and the gain.
        """
        self.taken.append((exposure_s, gain, timeout_s))
        return SimpleNamespace(data=fits_bytes(np.full((60, 80), 900, dtype=np.uint16)), gain=gain)


@pytest.fixture
def camera(observatory: Observatory, monkeypatch: pytest.MonkeyPatch) -> _Camera:
    """Put a stand-in camera in, with control mode and no PHD2 or night.

    Returns
    -------
    camera : `_Camera`
        The stand-in.
    """
    stand_in = _Camera()
    observatory._context.butler.put(
        DelegationPolicy(
            id="default",
            capability_delegations=[
                CapabilityDelegation(
                    capability=ObservatoryCapability.AUTOGUIDING, state=DelegationState.AUTHORITATIVE
                )
            ],
        ),
        "delegation_policy",
        {"id": "default"},
    )
    monkeypatch.setattr(hardware_operations, "capture_guide_picture", stand_in)
    context = observatory._context
    monkeypatch.setattr(context, "phd2_client", lambda: None)
    monkeypatch.setattr(context, "read_session", lambda: SimpleNamespace(state="idle"))
    return stand_in


def _with_phd2(observatory: Observatory, monkeypatch: pytest.MonkeyPatch, session: Any) -> None:
    """Make the context offer a PHD2 that answers with `session`."""

    def open_session(timeout_seconds: float) -> Any:
        """Open the stand-in connection; an error means nothing listens.

        Returns
        -------
        session : `object`
            The stand-in.
        """
        if isinstance(session, OSError):
            raise session
        return session

    client = SimpleNamespace(open_session=open_session)
    monkeypatch.setattr(observatory._context, "phd2_client", lambda: client)


def test_the_call_takes_one_picture_and_returns_numbers(observatory: Observatory, camera: _Camera) -> None:
    """The wait for the picture grows with the exposure."""
    result = observatory.guiding.measure_brightness(2.0, gain=50.0)

    assert camera.taken == [(2.0, 50.0, 17.0)]
    assert result.block_levels[0][0] == pytest.approx(900.0)


@pytest.mark.parametrize("state", ["Stopped", "Selected"])
def test_an_idle_phd2_is_fine(
    observatory: Observatory, camera: _Camera, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """PHD2 takes no pictures then."""
    session = _Phd2Session(state)
    _with_phd2(observatory, monkeypatch, session)

    observatory.guiding.measure_brightness(1.0)

    assert len(camera.taken) == 1 and session.closed


@pytest.mark.parametrize("state", ["Guiding", "Looping", "Calibrating", "LostLock", "Paused", "Unknown"])
def test_a_busy_phd2_refuses(
    observatory: Observatory, camera: _Camera, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """While PHD2 loops, calibrates or guides, the camera is its own."""
    _with_phd2(observatory, monkeypatch, _Phd2Session(state))

    with pytest.raises(ConflictError):
        observatory.guiding.measure_brightness(1.0)
    assert camera.taken == []


def test_a_phd2_that_does_not_answer_refuses(
    observatory: Observatory, camera: _Camera, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open connection with no answer may hide a guiding PHD2."""
    _with_phd2(observatory, monkeypatch, _Phd2Session(ExternalServiceError("no answer")))

    with pytest.raises(ConflictError):
        observatory.guiding.measure_brightness(1.0)
    assert camera.taken == []


@pytest.mark.parametrize(
    "session",
    [OSError("refused"), _Phd2Session(ExternalServiceError("closed"), stays_open=False)],
)
def test_a_phd2_that_is_not_running_is_fine(
    observatory: Observatory, camera: _Camera, monkeypatch: pytest.MonkeyPatch, session: Any
) -> None:
    """Refused, or closed at once by a forwarded port."""
    _with_phd2(observatory, monkeypatch, session)

    observatory.guiding.measure_brightness(1.0)

    assert len(camera.taken) == 1


@pytest.mark.parametrize("state", ["running", "pausing", "paused", "stopping"])
def test_a_running_night_refuses(
    observatory: Observatory, camera: _Camera, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """A night holds the telescope."""
    monkeypatch.setattr(observatory._context, "read_session", lambda: SimpleNamespace(state=state))

    with pytest.raises(ConflictError):
        observatory.guiding.measure_brightness(1.0)
    assert camera.taken == []


def test_a_capture_run_refuses(observatory: Observatory, camera: _Camera) -> None:
    """The app's own pictures come first."""
    observatory._context.capture_runs.begin()

    with pytest.raises(ConflictError):
        observatory.guiding.measure_brightness(1.0)
    assert camera.taken == []


def test_a_second_measurement_at_the_same_time_refuses(observatory: Observatory, camera: _Camera) -> None:
    """Two would switch each other's pictures off."""
    with guide_brightness._ONE_AT_A_TIME, pytest.raises(ConflictError):
        observatory.guiding.measure_brightness(1.0)

    assert camera.taken == []
    observatory.guiding.measure_brightness(1.0)  # the lock was not left held


@pytest.mark.parametrize(
    ("exposure_s", "gain"),
    [(0.0, None), (-1.0, None), (10.5, None), (float("nan"), None), (1.0, -5.0), (1.0, float("inf"))],
)
def test_wrong_numbers_are_refused(
    observatory: Observatory, camera: _Camera, exposure_s: float, gain: float | None
) -> None:
    """Before anything is sent."""
    with pytest.raises(InvalidArgumentError):
        observatory.guiding.measure_brightness(exposure_s, gain=gain)
    assert camera.taken == []


def test_monitor_mode_refuses_before_anything_is_asked(
    observatory: Observatory, camera: _Camera, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without `AUTOGUIDING` neither PHD2 nor the camera is touched."""
    observatory.safety.set_mode("monitor", reason="test")
    monkeypatch.setattr(observatory._context, "phd2_client", lambda: pytest.fail("PHD2 was asked"))

    with pytest.raises(PermissionDeniedError):
        observatory.guiding.measure_brightness(1.0)
    assert camera.taken == []
