"""Purpose: End-to-end test of the Foundation performance-envelope assembly.

Description: Runs `assemble_performance_envelope` (the function Planning and
the Control analyses share) against the isolated configuration, a real
Butler and log database, and a stand-in science library whose frames have
stored star-width measurements. It checks that the star width in the
limits comes from the stored measurements, and that the envelope is the same
whether it is built directly or through the Control entry point.
"""

import pytest

from astrometricslib import FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from wayfindinglib.analytics import capture_history
from wayfindinglib.analytics.capture_history import STAR_WIDTH_METRIC, normalize_name
from wayfindinglib.analytics.envelope_assembly import assemble_performance_envelope
from wayfindinglib.analytics.test.frame_measurement_helpers import FakeAstrometrics
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.guiding_night_helpers import FIRST_NIGHT, record_good_history
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.tasks.control_tasks import night_analysis


@pytest.fixture(autouse=True)
def _spell_cameras_plainly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the camera-profile lookup the isolated configuration lacks."""
    monkeypatch.setattr(
        capture_history, "equipment_spellings", lambda astrometrics, name: {normalize_name(name)}
    )


def _light_frame(index: int, telescope: str, camera: str) -> FrameRecord:
    """Build a light frame of the active equipment.

    Returns
    -------
    frame : `FrameRecord`
        The frame, whose configuration has the telescope's name as its id.
    """
    return make_frame(
        path=f"/lib/lights/Target/x/frame_{index}.fits",
        configuration_id=telescope,
        started_at=FIRST_NIGHT + 60.0 * index,
        exposure_s=60.0,
        filter="Luminance",
        camera=camera,
        sensor_temperature_c=-10.0,
        altitude_deg=50.0,
        azimuth_deg=180.0,
        pier_side="East",
        pixel_scale_arcsec=2.0,
        binning=1,
    )


def test_the_star_width_in_the_limits_comes_from_the_stored_measurements(observatory: Observatory) -> None:
    """Verify the guiding limit is built from the stored Moffat star widths."""
    record_good_history(observatory)
    catalog = get_equipment_catalog(observatory._context.config)
    telescope, camera = catalog.active_telescope(), catalog.active_camera()
    frames = [_light_frame(index, telescope.name, camera.name) for index in range(30)]
    astrometrics = FakeAstrometrics(frames, {frame.path: {STAR_WIDTH_METRIC: 5.0} for frame in frames})

    envelope = assemble_performance_envelope(
        config=observatory._context.config,
        butler=observatory._context.butler,
        astrometrics=astrometrics,
        records=observatory._context.records,
    )

    assert envelope is not None
    assert envelope.limit_inputs["guiding_rms_limit"]["fwhm_arcsec"] == pytest.approx(5.0)
    assert envelope.thresholds["guiding_rms_limit"].sample_count == 30
    assert envelope.thresholds["guiding_rms_limit"].register_entry == "WAY-41"


def test_the_control_entry_point_gives_the_same_envelope(
    observatory: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the Control task is a thin caller of the Foundation function."""
    record_good_history(observatory)
    catalog = get_equipment_catalog(observatory._context.config)
    telescope, camera = catalog.active_telescope(), catalog.active_camera()
    frames = [_light_frame(index, telescope.name, camera.name) for index in range(30)]
    astrometrics = FakeAstrometrics(frames, {frame.path: {STAR_WIDTH_METRIC: 5.0} for frame in frames})
    monkeypatch.setattr(observatory._context, "_astrometrics", astrometrics)

    through_control = night_analysis.performance_envelope(
        observatory._context, None, None, *night_analysis.recorded_sessions(observatory._context), {}
    )
    direct = assemble_performance_envelope(
        config=observatory._context.config,
        butler=observatory._context.butler,
        astrometrics=astrometrics,
        records=observatory._context.records,
    )

    assert through_control == direct
