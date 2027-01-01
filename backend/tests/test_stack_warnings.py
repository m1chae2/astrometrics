"""Test the names of what is wrong with a stack.

A few failed checks are named on the screen, each in a few words. Every other
check, and every routine step, shows nothing. The numbers stay in the stored
record, which these names only read.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from backend.services.processing.stack_warnings import stack_warning_names, warnings_of_stack


def _name(*checks: tuple[str, float | None, str]) -> list[str]:
    """Name some failed checks, given without the ``stacking.`` prefix.

    Returns
    -------
    names : `list` [`str`]
        The names.
    """
    return stack_warning_names((f"stacking.{metric}", value, reason) for metric, value, reason in checks)


@pytest.mark.parametrize(
    ("metric", "reason", "name"),
    [
        ("gate_flat_level", "flat calibration: flats are faint: 8.5% of full scale", "Flats too dim"),
        ("gate_flat_level", "flat calibration: flats are bright: 95% of full scale", "Flats too bright"),
        ("gate_dark_light_leak", "", "Light in the darks"),
        ("gate_dark_noise", "", "Darks look wrong"),
        ("gate_bias_level", "", "Bias looks wrong"),
        ("gate_calibration_frame_count", "", "Too few calibration frames"),
        ("gate_brightest_star_clipping", "", "Many stars too bright"),
        (
            "gate_brightest_star_clipping",
            "The brightest spectrum is too bright for the camera at every exposure length in the stack.",
            "Spectrum too bright",
        ),
        ("gate_stretched_stars", "", "Stars stretched"),
        ("gate_stack_sharpness", "", "Stars wide"),
        ("gate_frame_set_aside", "", "Many pictures of one night left out"),
    ],
)
def test_a_thing_that_is_wrong_has_its_short_name(metric: str, reason: str, name: str) -> None:
    """One name, with no action and no number."""
    assert _name((metric, 0.5, reason)) == [name]


@pytest.mark.parametrize(
    "metric",
    [
        "notice_stack_turned",
        "notice_frames_moved_to_excluded",
        "notice_exposure_group_left_out",
        "notice_preview_step_skipped",
        "gate_flat_noise",
        "gate_light_temperature_spread",
        "gate_exposure_groups_combined",
        "gate_spectral_registration",
        "gate_dark_missing",
        "gate_calibration_metadata",
        "gate_something_new",
    ],
)
def test_every_other_check_stays_in_the_record(metric: str) -> None:
    """A check not on the list, or not known, shows nothing."""
    assert _name((metric, 8.0, "0.5 above the limit 0.4 (STK-99)")) == []


@pytest.mark.parametrize(("share", "named"), [(0.0027, False), (0.046, False), (0.05, True), (0.24, True)])
def test_edges_are_cut_off_from_a_twentieth_of_the_picture(share: float, named: bool) -> None:
    """A sliver cut from the edge is routine."""
    assert _name(("notice_stack_cropped", share, "stack cropped")) == (["Edges cut off"] if named else [])


def test_what_is_cut_off_at_zero_is_one_line_naming_those_affected() -> None:
    """Pictures, darks and bias share one name."""
    pictures = ("gate_raw_frame_clipping", 0.9, "")
    darks = ("gate_dark_zero_pixel_fraction", 0.96, "")
    bias = ("gate_bias_zero_pixel_fraction", 0.96, "")

    assert _name(pictures) == ["Pictures cut off at zero"]
    assert _name(darks, bias) == ["Darks and bias cut off at zero"]
    assert _name(pictures, darks, bias) == ["Pictures, darks and bias cut off at zero"]


def _library(job_checks: list[Any], stored: list[Any]) -> SimpleNamespace:
    """Give a library with a job's checks and stored rows.

    Returns
    -------
    library : `types.SimpleNamespace`
        With ``jobs.get_checks`` and ``quality.records.query``.
    """
    return SimpleNamespace(
        jobs=SimpleNamespace(get_checks=lambda job: job_checks),
        quality=SimpleNamespace(records=SimpleNamespace(query=lambda **_: SimpleNamespace(items=stored))),
    )


def _row(metric: str, subject_id: str) -> SimpleNamespace:
    """Make a stored row of a failed check.

    Returns
    -------
    row : `types.SimpleNamespace`
        The row.
    """
    return SimpleNamespace(
        metric=metric,
        value=None,
        reason="",
        check_outcome="failed",
        subject=SimpleNamespace(subject_id=subject_id),
    )


def test_the_jobs_stack_checks_come_first_and_the_stored_ones_stand_in() -> None:
    """A job of spectra also checks spectroscopy, which is not a stack's."""
    target = SimpleNamespace(id="M 81")
    stack = SimpleNamespace(stacked_image="/s/M_81.fits")
    checks = [
        SimpleNamespace(name=name, value=None, reason="", outcome="failed")
        for name in ("spectroscopy.gate_wavelength_scale", "stacking.gate_stack_sharpness")
    ]
    stored = [
        _row("stacking.gate_stretched_stars", "M 81/M_81.fits"),
        _row("stacking.gate_stack_sharpness", "M 81/other.fits"),
    ]

    assert warnings_of_stack(_library(checks, stored), target, stack, job=object()) == ["Stars wide"]
    assert warnings_of_stack(_library(checks, stored), target, stack, job=None) == ["Stars stretched"]
