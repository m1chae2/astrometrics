"""Purpose: Unit tests for the type reported for a classified spectrum.

Description: The Star Analyser 200 on the Apertura 75Q cannot measure a
subtype, so the reported type is the class letter. The subtype number is added
only when the best reference stands clear of the second best, and an "e" is
added for an emission star. These tests pin that rule, and the catalog
agreement by class letter.
"""

import pytest

from astrometricslib.models.stellar_source import AMBIGUOUS_RMS_GAP, class_letter_steps_between
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    output_quality_checkpoint,
)
from astrometricslib.pipelines.spectroscopy.post_processing.record_quality import spectrum_facts
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    reported_spectral_type,
    unclassified_result,
)

CLEAR = AMBIGUOUS_RMS_GAP.default * 2.0
TIED = AMBIGUOUS_RMS_GAP.default * 0.5


def _classification(best_type: str, gap_to_second_best: float | None) -> dict[str, object]:
    """Build the part of a classification the reported type reads.

    Returns
    -------
    classification : `dict`
        The best reference and its gap to the second best.
    """
    return {"spectral_type": best_type, "rms_gap_to_second_best": gap_to_second_best}


def test_the_type_is_the_class_letter_when_the_subtype_is_not_decisive() -> None:
    """A gap below the ambiguity limit leaves only the letter."""
    assert reported_spectral_type(_classification("A0V", TIED)) == "A"
    assert reported_spectral_type(_classification("B8V", 0.0)) == "B"
    assert reported_spectral_type(_classification("K2V", None)) == "K"


def test_the_subtype_is_shown_only_when_the_gap_is_decisive() -> None:
    """A gap at the limit or above gives the subtype, no luminosity class."""
    assert reported_spectral_type(_classification("A0V", AMBIGUOUS_RMS_GAP.default)) == "A0"
    assert reported_spectral_type(_classification("G2V", CLEAR)) == "G2"
    assert reported_spectral_type(_classification("B0.5V", CLEAR)) == "B0.5"


def test_an_emission_star_gets_an_e() -> None:
    """Gamma Cassiopeiae reads "Be"; a decisive subtype keeps its number."""
    assert reported_spectral_type(_classification("B0V", TIED), has_emission=True) == "Be"
    assert reported_spectral_type(_classification("B0V", CLEAR), has_emission=True) == "B0e"


def test_an_unclassified_spectrum_stays_unknown_even_with_emission() -> None:
    """No type means nothing to add an "e" to."""
    assert reported_spectral_type(unclassified_result("too faint"), has_emission=True) == "Unknown"


@pytest.mark.parametrize(
    ("own_type", "catalog_type", "steps"),
    [("A", "A7V", 0.0), ("Be", "B2Ve", 0.0), ("A", "F2V", 10.0), ("M", "A0V", 40.0)],
)
def test_the_catalog_distance_counts_class_letters_only(
    own_type: str, catalog_type: str, steps: float
) -> None:
    """A subtype the measurement does not give is not a difference."""
    assert class_letter_steps_between(own_type, catalog_type) == pytest.approx(steps)


def test_the_agreement_gate_compares_letters() -> None:
    """A letter-only type agrees with its catalog class; a far one differs."""

    def facts(own_type: str, catalog_type: str) -> dict[str, int]:
        """Count the catalog comparison of one star.

        Returns
        -------
        facts : `dict`
            The run facts for one star.
        """
        from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import SpectrumRunRecord

        star = SpectrumRunRecord(
            star_id="S", catalog_spectral_type=catalog_type, self_determined_spectral_type=own_type
        )
        return spectrum_facts([star])

    assert facts("A", "A7V")["catalog_disagree"] == 0
    assert facts("Be", "B2Ve")["catalog_disagree"] == 0
    assert facts("M", "A0V")["catalog_disagree"] == 1
    assert facts("M", "A0V")["catalog_compared"] == 1


def test_the_checkpoint_distance_uses_the_letter() -> None:
    """The post-processing checkpoint shows 0 steps for a letter-only match."""
    checkpoint = output_quality_checkpoint(
        _classification("A0V", TIED) | {"classification_rms": 0.05},
        own_spectral_type="A",
        catalog_spectral_type="A7V",
        catalog_comparison=None,
    )
    steps = next(entry for entry in checkpoint.metrics if entry.name == "catalog_type_steps_apart")

    assert steps.value == pytest.approx(0.0)
    assert steps.passed is True


@pytest.mark.parametrize(
    ("verdict", "depth", "detector_verdict", "expected"),
    [
        ("detected", 0.02, "detected", True),
        ("possible", 0.29, "detected", True),
        ("possible", 0.03, "detected", False),
        ("inconclusive", 0.5, "detected", False),
        ("possible", 0.29, "not_seen", False),
        ("possible", 0.27, "unclear", True),
        ("detected", 0.33, "nebula_light", False),
    ],
)
def test_the_e_needs_the_feature_test_and_the_emission_line_detector(
    verdict: str, depth: float, detector_verdict: str, expected: bool
) -> None:
    """Gamma Cas counts; a bump the detector misses or refuses does not.

    Gamma Cas's H-alpha is a possible bump 0.27 deep that the detector sees
    at 4.2 sigma (unclear), which is enough.
    """
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import _shows_emission

    emission = {
        "feature": "Hydrogen Balmer series (H-alpha)",
        "kind": "emission",
        "verdict": verdict,
        "depth": depth,
    }
    absorption = {
        "feature": "Hydrogen Balmer series (H-alpha)",
        "kind": "absorption",
        "verdict": "detected",
        "depth": 0.5,
    }
    line = {"line": "H-alpha + [N II]", "members": ["H-alpha + [N II]"], "verdict": detector_verdict}

    assert _shows_emission([emission], [line]) is expected
    assert _shows_emission([absorption], [line]) is False


def test_a_detected_line_elsewhere_does_not_confirm_a_bump() -> None:
    """A detected H-alpha does not confirm an H-beta bump."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import _shows_emission

    bump = {
        "feature": "Hydrogen Balmer series (H-beta)",
        "kind": "emission",
        "verdict": "detected",
        "depth": 0.3,
    }
    other_line = {"line": "H-alpha + [N II]", "members": ["H-alpha + [N II]"], "verdict": "detected"}
    same_line = {
        "line": "H-beta / [O III] 4959+5007",
        "members": ["H-beta", "[O III] 4959+5007"],
        "verdict": "detected",
    }

    assert _shows_emission([bump], [other_line]) is False
    assert _shows_emission([bump], [same_line]) is True
