"""Purpose: Test that a star of the target with no light curve gets a reason.

Description: A photometry run loses stars at several points, and each loss
now has a code and a sentence (`post_processing.missing_star_reasons`). These
tests check one case for each code, that a saturated plateau on a synthetic
stack gives ``not_in_stack_detections`` with the saturation note, that a saved
star gets no reason, and that the reasons become one notice row of the run.
"""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import astropy.units as u
import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.pipelines.photometry.metrics import PHOTOMETRY_NOTICE_STARS_WITHOUT_LIGHT_CURVE
from astrometricslib.pipelines.photometry.post_processing import missing_star_reasons
from astrometricslib.pipelines.photometry.post_processing.missing_star_reasons import (
    MISSING_STAR_CODES,
    StackSaturationProbe,
    collect_missing_star_reasons,
    count_by_code,
    explain_missing_stars,
)
from astrometricslib.pipelines.photometry.post_processing.record_quality import (
    stars_without_light_curve_notice_measurement,
)
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext

FLOOR = 250.0


def _star(star_id: str, magnitude: float | None = 8.0) -> SimpleNamespace:
    """Build a star summary stand-in.

    Returns
    -------
    star : `types.SimpleNamespace`
        A star with an id, name, position and magnitude.
    """
    return SimpleNamespace(id=star_id, name=f"name {star_id}", ra_deg=10.0, dec_deg=20.0, magnitude=magnitude)


def _state(*, points: int, saturated_removed: int = 0, reason: str | None = None) -> SimpleNamespace:
    """Build a measured-star stand-in.

    Returns
    -------
    state : `types.SimpleNamespace`
        A star state with a light curve of ``points`` points.
    """
    return SimpleNamespace(curve=[0.0] * points, saturated_removed=saturated_removed, reason=reason)


def _explain(stars: list[SimpleNamespace], **overrides: object) -> dict[str, object]:
    """Run `explain_missing_stars` with defaults that lose nothing.

    Returns
    -------
    by_id : `dict` [`str`, `MissingStarReason`]
        The reasons by star id.
    """
    arguments: dict[str, object] = {
        "stored_ids": set(),
        "kept_ids": set(),
        "detection_ids": set(),
        "detection_cap_reached": False,
        "without_position_ids": [],
        "merged_into": {},
        "no_signal_by_id": {},
        "states": {},
        "signal_to_noise_by_id": {},
        "signal_to_noise_floor": FLOOR,
        "every_solution_wrong": False,
        "saturation_probe": None,
    }
    arguments.update(overrides)
    return {reason.star_id: reason for reason in explain_missing_stars(stars, **arguments)}


def test_a_saved_star_has_no_reason() -> None:
    """A star with a saved light curve is not listed."""
    assert _explain([_star("a")], stored_ids={"a"}) == {}


def test_not_in_stack_detections() -> None:
    """A star the finder never listed says so."""
    reasons = _explain([_star("a")])
    assert reasons["a"].code == "not_in_stack_detections"


def test_beyond_brightest_cap() -> None:
    """A star missing from a full detection list is beyond the cap."""
    reasons = _explain([_star("a")], detection_cap_reached=True)
    assert reasons["a"].code == "beyond_brightest_cap"


def test_merged_into_brighter_neighbor() -> None:
    """A merged star names the star that absorbed it."""
    reasons = _explain([_star("a")], merged_into={"a": "b"}, detection_ids={"a"})
    assert reasons["a"].code == "merged_into_brighter_neighbor"
    assert "b" in reasons["a"].text


def test_no_sky_position_is_reported_without_a_field_star() -> None:
    """A named detection with no library position is still listed."""
    reasons = _explain([], without_position_ids=["Gaia DR3 1"])
    assert reasons["Gaia DR3 1"].code == "no_sky_position"


def test_no_signal_on_reference_frame() -> None:
    """A seed with no net light on the reference frame gives its flux."""
    reasons = _explain([_star("a")], kept_ids={"a"}, detection_ids={"a"}, no_signal_by_id={"a": -1.5})
    assert reasons["a"].code == "no_signal_on_reference_frame"
    assert "-1.5" in reasons["a"].text


def test_saturated_every_frame() -> None:
    """A tracked star with no point left, all removed as saturated."""
    reasons = _explain([_star("a")], kept_ids={"a"}, states={"a": _state(points=0, saturated_removed=36)})
    assert reasons["a"].code == "saturated_every_frame"
    assert "36" in reasons["a"].text


def test_below_light_curve_snr_gives_the_number_and_the_limit() -> None:
    """A noisy star gives its signal-to-noise and the floor."""
    reasons = _explain([_star("a")], states={"a": _state(points=30)}, signal_to_noise_by_id={"a": 120.0})
    assert reasons["a"].code == "below_light_curve_snr"
    assert "120" in reasons["a"].text
    assert "250" in reasons["a"].text


def test_not_saved_when_the_star_reached_the_floor() -> None:
    """A star above the floor that was not saved is not blamed on noise."""
    reasons = _explain([_star("a")], states={"a": _state(points=30)}, signal_to_noise_by_id={"a": 900.0})
    assert reasons["a"].code == "not_saved"


def test_no_trusted_sky_map() -> None:
    """When no session's sky map fits, every measured star says so."""
    reasons = _explain(
        [_star("a")],
        states={"a": _state(points=30)},
        signal_to_noise_by_id={"a": 900.0},
        every_solution_wrong=True,
    )
    assert reasons["a"].code == "no_trusted_sky_map"


def test_no_usable_points_uses_the_state_reason() -> None:
    """A tracked star with no point gives the state's own reason."""
    reasons = _explain([_star("a")], states={"a": _state(points=0, reason="no point has a BJD_TDB time")})
    assert reasons["a"].code == "no_usable_points"
    assert "BJD_TDB" in reasons["a"].text


def test_not_measured() -> None:
    """A listed star that no session measured still gets a reason."""
    reasons = _explain([_star("a")], kept_ids={"a"}, detection_ids={"a"})
    assert reasons["a"].code == "not_measured"


def test_every_code_is_covered_and_listed() -> None:
    """The codes the tests cover are the module's whole list."""
    covered = {
        "merged_into_brighter_neighbor",
        "no_sky_position",
        "not_in_stack_detections",
        "beyond_brightest_cap",
        "no_trusted_sky_map",
        "saturated_every_frame",
        "below_light_curve_snr",
        "not_saved",
        "no_signal_on_reference_frame",
        "no_usable_points",
        "not_measured",
    }
    assert set(MISSING_STAR_CODES) == covered


def test_reasons_list_the_brightest_first() -> None:
    """The faintest star comes last, and a star with no magnitude first."""
    reasons = explain_missing_stars(
        [_star("faint", 12.0), _star("bright", 2.4), _star("none", None)],
        stored_ids=set(),
        kept_ids=set(),
        detection_ids=set(),
        detection_cap_reached=False,
        without_position_ids=[],
        merged_into={},
        no_signal_by_id={},
        states={},
        signal_to_noise_by_id={},
        signal_to_noise_floor=FLOOR,
        every_solution_wrong=False,
        saturation_probe=None,
    )
    assert [reason.star_id for reason in reasons] == ["none", "bright", "faint"]
    assert count_by_code(reasons) == {"not_in_stack_detections": 3}


def _saturated_stack(plateau_radius: float = 6.0) -> tuple[np.ndarray, WCS]:
    """Build a synthetic stack with one flat saturated star and a sky map.

    Returns
    -------
    pixels, wcs : `numpy.ndarray`, `astropy.wcs.WCS`
        A 200 by 200 stack with a plateau of 1.0 around pixel (100, 100)
        (zero based), and a sky map that puts (10, 20) degrees there.
    """
    rng = np.random.default_rng(3)
    pixels = rng.normal(0.01, 0.002, (200, 200))
    rows, columns = np.mgrid[0:200, 0:200]
    pixels[(columns - 100) ** 2 + (rows - 100) ** 2 <= plateau_radius**2] = 1.0
    # One ordinary star besides the plateau.
    pixels[40, 40] = 0.4
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [10.0, 20.0]
    wcs.wcs.crpix = [101.0, 101.0]
    wcs.wcs.cdelt = [-1.0 / 3600.0, 1.0 / 3600.0]
    return pixels, wcs


def test_a_saturated_plateau_star_is_not_in_the_detections_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plateau star in a synthetic stack gets the saturation note."""
    pixels, wcs = _saturated_stack()
    stack_path = tmp_path / "stack.fits"
    fits.PrimaryHDU(pixels.astype(np.float32)).writeto(stack_path)
    far_star = SimpleNamespace(
        id="far",
        name="far",
        ra_deg=10.0 + 40.0 * u.arcsec.to(u.deg),
        dec_deg=20.0 + 45.0 * u.arcsec.to(u.deg),
        magnitude=9.0,
    )
    plateau_star = SimpleNamespace(id="gam", name="gam Cas", ra_deg=10.0, dec_deg=20.0, magnitude=2.4)
    outside_field = SimpleNamespace(id="out", name="out", ra_deg=11.0, dec_deg=20.0, magnitude=5.0)
    monkeypatch.setattr(missing_star_reasons, "read_stack_wcs", lambda path: wcs)
    monkeypatch.setattr(
        missing_star_reasons,
        "query_star_summaries",
        lambda storage, **kwargs: SimpleNamespace(items=(plateau_star, far_star, outside_field)),
    )
    monkeypatch.setattr(
        missing_star_reasons,
        "get_configuration",
        lambda: SimpleNamespace(get_maximum_identified_stars=lambda: 500),
    )
    reasons = collect_missing_star_reasons(
        target_id="Navi",
        catalog_access=None,
        stack_path=str(stack_path),
        stack_shape=(200, 200),
        detections={"star_id": np.array(["Star_1"])},
        star_list=SimpleNamespace(library_ids=[], without_position_ids=[], merged_into={}),
        analyzers=[],
        all_states=[],
        stored_ids=set(),
        signal_to_noise_floor=FLOOR,
        every_solution_wrong=False,
    )
    by_id = {reason.star_id: reason for reason in reasons}
    assert set(by_id) == {"gam", "far"}
    assert by_id["gam"].code == "not_in_stack_detections"
    assert "saturated core:" in by_id["gam"].text
    assert "pixels at the limit" in by_id["gam"].text
    assert by_id["far"].code == "not_in_stack_detections"
    assert "saturated" not in by_id["far"].text


def test_the_probe_reads_the_stack_only_once() -> None:
    """Two lookups load the pixels once."""
    pixels, _wcs = _saturated_stack()
    reads: list[int] = []

    def read_pixels() -> np.ndarray:
        """Count the reads.

        Returns
        -------
        pixels : `numpy.ndarray`
            The synthetic stack.
        """
        reads.append(1)
        return pixels

    probe = StackSaturationProbe(read_pixels, lambda ra, dec: (100.0, 100.0))
    assert probe.note_at(10.0, 20.0) is not None
    assert probe.note_at(10.0, 20.0) is not None
    assert len(reads) == 1


def test_the_reasons_become_one_notice_row() -> None:
    """The row's value is the star count; its reason names codes and stars."""
    reasons = _explain([_star("a", 2.4), _star("b", 9.0)], merged_into={"b": "a"}, detection_ids={"b"})
    context = PipelineRunContext(
        target_id="Navi",
        pipeline_name="photometry",
        pipeline_version="1",
        run_id="run-1",
        job_id="job-1",
        measured_at=datetime(2026, 12, 17, tzinfo=UTC),
    )
    row = stars_without_light_curve_notice_measurement(list(reasons.values()), context)
    assert row.metric == PHOTOMETRY_NOTICE_STARS_WITHOUT_LIGHT_CURVE
    assert row.value == pytest.approx(2.0)
    assert "not_in_stack_detections 1" in row.reason
    assert "merged_into_brighter_neighbor 1" in row.reason
    assert "name a [not_in_stack_detections]" in row.reason
