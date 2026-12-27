"""Tests for the flat ``quality`` of a frame, stack, light curve and spectrum.

Each group holds plain numbers, names one of them as its headline and prints
as a short table. Nothing in it is a verdict, a limit or a job id.
"""

from datetime import UTC, datetime, timedelta

import pytest

from astrometricslib.models.quality.product_quality import LightCurveQuality, ProductQuality, StackQuality
from astrometricslib.models.quality.quality_summary import (
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
    ExposureGroupSummary,
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.stellar_spectrum import SpectrumQuality
from astrometricslib.models.target import FrameQuality, Stack, StackNoise

_MADE = datetime(2026, 12, 1, 22, tzinfo=UTC)

APPROVED_FIELDS = {
    FrameQuality: (
        "star_width_px",
        {
            "star_roundness",
            "sky_level_adu",
            "sky_glow",
            "sensitivity_mag",
            "saturated_fraction",
            "saturated_star_fraction",
            "drift_px",
            "verdict",
        },
    ),
    StackQuality: (
        "limiting_magnitude",
        {
            "frames_set_aside",
            "frame_star_width_px",
            "limiting_magnitude_err",
            "noise_fraction",
            "noise_fraction_err",
            "noise_over_predicted",
            "star_width_px",
            "effective_exposure_s",
            "matched_star_count",
            "position_rms_arcsec",
        },
    ),
    LightCurveQuality: ("frame_coverage_fraction", {"saturated_points_removed", "scatter_over_predicted"}),
    SpectrumQuality: (
        "signal_to_noise",
        {"saturated_fraction", "sky_contaminated_fraction", "classification_rms", "catalog_comparison"},
    ),
}
"""The headline of each product and its other fields, as approved in #214."""


@pytest.mark.parametrize("quality_class", APPROVED_FIELDS)
def test_each_product_has_the_approved_flat_fields(quality_class: type[ProductQuality]) -> None:
    """The fields are the approved ones, all `None` until measured."""
    headline, others = APPROVED_FIELDS[quality_class]
    empty = quality_class()

    assert set(quality_class.model_fields) == {headline, *others}
    assert all(value is None for value in empty.model_dump().values())
    assert empty.headline is None
    assert quality_class(**{headline: 0.5}).headline == pytest.approx(0.5)
    # Every number is printed, except the error bars (beside their value) and
    # the comparison, which is no number.
    printed = {line.field for line in quality_class._LINES}
    hidden = {name for name in others if name.endswith("_err")} | {"catalog_comparison"}
    assert printed == {headline, *others} - hidden


def test_a_stacks_quality_prints_the_headline_first_then_what_went_in() -> None:
    """The error bars, units and unknown values are written out."""
    quality = StackQuality(
        frames_set_aside=3,
        frame_star_width_px=2.43,
        limiting_magnitude=17.54,
        limiting_magnitude_err=0.05,
        noise_fraction=0.00041,
        noise_fraction_err=0.00002,
        noise_over_predicted=1.25,
        star_width_px=2.3,
        effective_exposure_s=2460.0,
        matched_star_count=2259,
    )

    assert str(quality).splitlines() == [
        "Faintest star reached    17.54 ± 0.05 mag        (look at this first)",
        "",
        "What went in",
        "  Frames set aside       3",
        "  Star width in frames   2.43 px",
        "",
        "Result",
        "  Noise                  0.041 ± 0.002 % of the reference stars",
        "  Noise over predicted   1.25",
        "  Star width             2.30 px",
        "  Effective exposure     41 min",
        "  Stars matched          2259",
        "  Position scatter       not measured",
    ]


def test_a_frames_quality_prints_only_what_went_in() -> None:
    """A frame has no result, so that part is left out."""
    text = str(
        FrameQuality(star_width_px=2.5, sky_glow=1.234, sensitivity_mag=21.3, saturated_fraction=0.001)
    )

    assert text.startswith("Star width")
    assert "Result" not in text
    assert "Saturated pixels       0.100 %" in text
    assert "Sky glow               1.23 electrons per second in each pixel" in text
    assert "Sensitivity            21.30 mag (such a star gives 1 electron per second)" in text
    assert "Sky level              not measured" in text


def _stack(astrometry_after: timedelta | None) -> Stack:
    """Build a stack with its private record of runs.

    Parameters
    ----------
    astrometry_after : `datetime.timedelta` or `None`
        How long after the stacking the astrometry was made, `None` for no
        astrometry.

    Returns
    -------
    stack : `Stack`
        The stack.
    """
    stack = Stack(stacked_image="/s/L.fits")
    stack._runs.stacking = StackQualitySummary(
        target_id="M 27",
        created_at=_MADE,
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False,
            frames_submitted=30,
            frames_stacked=25,
            frames_set_aside=2,
            median_input_fwhm_px=2.4,
            stacked_fwhm_px=2.2,
            exposure_groups=[
                ExposureGroupSummary(
                    exposure_s=60.0, frames_submitted=22, frames_stacked=20, dark_applied=True
                ),
                ExposureGroupSummary(
                    exposure_s=120.0, frames_submitted=5, frames_stacked=5, dark_applied=True
                ),
                ExposureGroupSummary(
                    exposure_s=5.0,
                    frames_submitted=3,
                    frames_stacked=3,
                    dark_applied=True,
                    left_out_reason="was left out",
                ),
            ],
        ),
    )
    if astrometry_after is not None:
        stack._runs.astrometry = AstrometryQualitySummary(
            target_id="M 27",
            created_at=_MADE + astrometry_after,
            astrometry_metrics=AstrometryPipelineQualityMetrics(
                sources_detected=9,
                solve_attempted=True,
                plate_solve_succeeded=True,
                simbad_matched_count=1,
                gaia_match_star_count=8,
                gaia_match_rms_arcsec=0.4,
            ),
        )
    return stack


def test_a_stack_shows_how_it_was_made_and_how_good_it_is() -> None:
    """The facts and the quality come from the runs made on the stack."""
    stack = _stack(timedelta(hours=1))
    stack._runs.noise = StackNoise(limiting_magnitude=17.5, noise_fraction=float("4e-4"))

    assert (stack.created_at, stack.frames_stacked) == (_MADE, 25)
    # The group that was left out adds no exposure.
    assert stack.exposure_s == pytest.approx(20 * 60.0 + 5 * 120.0)
    quality = stack.quality
    assert (quality.frames_set_aside, quality.frame_star_width_px, quality.star_width_px) == (2, 2.4, 2.2)
    assert (quality.matched_star_count, quality.position_rms_arcsec) == (8, 0.4)
    assert (quality.headline, quality.noise_fraction) == (17.5, 4e-4)


def test_astrometry_of_an_earlier_image_does_not_count_for_a_restack() -> None:
    """A stack made again has no position numbers until it is solved again."""
    quality = _stack(timedelta(hours=-1)).quality

    assert quality.star_width_px == pytest.approx(2.2)
    assert quality.matched_star_count is None
    assert quality.position_rms_arcsec is None


def test_a_stack_nothing_is_known_about_has_no_facts() -> None:
    """A stack with no record of its run gives `None`, not zero."""
    stack = Stack(stacked_image="/s/L.fits")

    assert (stack.created_at, stack.frames_stacked, stack.exposure_s) == (None, None, None)
    assert stack.quality == StackQuality()


def test_the_set_aside_count_covers_every_run_when_it_was_counted() -> None:
    """The count of all runs replaces the number this run moved."""
    stack = _stack(None)
    stack._runs.stacking.stacking_metrics.frames_set_aside_total = 14

    assert stack.quality.frames_set_aside == 14
