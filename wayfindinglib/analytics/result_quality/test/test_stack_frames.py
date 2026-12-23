"""Purpose: Tests for reading the frames of each stack.

Description: Checks which frames count as those of a stack, that each setup is
judged by its own stack, and that a stack with no measured frame is left out.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from astrometricslib import FilterType, Stack, Target
from astrometricslib.models.quality.quality_summary import StackQualitySummary
from astrometricslib.models.test.frame_support import make_frame
from wayfindinglib.analytics.result_quality.frame_observations import target_observations
from wayfindinglib.analytics.result_quality.stack_frames import read_stack_frames, stack_frame_ids
from wayfindinglib.analytics.test.stack_forecast_helpers import forecasts_from

LIGHTS = "/library/lights/M 1"
MADE_AT = datetime(2026, 12, 1, tzinfo=UTC)


def test_a_stack_holds_the_frames_of_its_setup_and_filter_taken_before_it() -> None:
    """A later frame, another filter and another setup do not count."""
    before, after = MADE_AT - timedelta(days=1), MADE_AT + timedelta(days=1)
    frames = [
        make_frame(f"{LIGHTS}/A/{name}.fits", configuration_id=setup, filter=filter_name, started_at=taken)
        for name, setup, filter_name, taken in (
            ("own", "A", "Luminance", before),
            ("later", "A", "Luminance", after),
            ("red", "A", "R", before),
            ("other", "B", "Luminance", before),
        )
    ]
    stack = Stack(configuration_id="A", filter=FilterType.L, stacked_image="/library/a.fits")
    target = Target(id="M 1", frames=frames, stacks=[stack])
    assert stack_frame_ids(target, stack) == {"M 1/A/own.fits", "M 1/A/later.fits"}

    stack._runs.stacking = StackQualitySummary.model_construct(created_at=MADE_AT)
    assert stack_frame_ids(target, stack) == {"M 1/A/own.fits"}


def test_each_setup_is_judged_by_its_own_stack() -> None:
    """The usual length holds the most exposure. Setup C is not measured."""
    frames = [
        make_frame(f"{LIGHTS}/A/a1.fits", exposure_s=300.0, configuration_id="A", star_width_px=2.0),
        make_frame(f"{LIGHTS}/A/a2.fits", exposure_s=60.0, configuration_id="A", star_width_px=2.0),
        make_frame(f"{LIGHTS}/B/b1.fits", exposure_s=30.0, configuration_id="B", star_width_px=2.0),
        make_frame(f"{LIGHTS}/C/c1.fits", exposure_s=30.0, configuration_id="C"),
    ]
    for frame in frames:
        frame.capture.camera = "Camera"
    stacks = [Stack(configuration_id=name, stacked_image=f"/library/{name}.fits") for name in "ABC"]
    target = Target(id="M 1", frames=frames, stacks=stacks)
    library = SimpleNamespace(processing=forecasts_from(1.2))

    first, second = read_stack_frames(library, target, target_observations(target, {}))

    assert (first.stack.configuration_id, first.exposure_s, first.usual_exposure_s) == ("A", 360.0, 300.0)
    assert [frame.frame_id for frame in first.frames] == ["M 1/A/a1.fits", "M 1/A/a2.fits"]
    assert (second.stack.configuration_id, second.exposure_s) == ("B", 30.0)
    assert second.more_time_helps is True
    assert read_stack_frames(library, target, target_observations(target, {}), "B") == [second]
