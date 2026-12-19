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
    ("verdict", "depth", "expected"),
    [
        ("detected", 0.02, True),
        ("possible", 0.29, False),
        ("possible", 0.03, False),
        ("inconclusive", 0.5, False),
        ("nebula_light", 0.33, False),
    ],
)
def test_the_e_rests_on_the_feature_tests_hydrogen_bump_alone(
    verdict: str, depth: float, expected: bool
) -> None:
    """Only a detected hydrogen bump gives the "e"; a possible one does not.

    The emission-line detector is not asked to agree.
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

    assert _shows_emission([emission]) is expected
    assert _shows_emission([absorption]) is False


def test_a_possible_h_beta_bump_gives_no_e_but_a_detected_one_does() -> None:
    """A possible H-beta bump (4.5 sigma) gives no "e"; a detected one does."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import _shows_emission

    def bump(verdict: str, significance: float) -> dict[str, object]:
        """Build an H-beta emission bump with the given verdict and sigma.

        Returns
        -------
        feature : `dict`
            A feature result like `detect_named_features` gives.
        """
        return {
            "feature": "Hydrogen Balmer series (H-beta)",
            "kind": "emission",
            "verdict": verdict,
            "depth": 0.3,
            "significance": significance,
        }

    assert _shows_emission([bump("possible", 4.5)]) is False
    assert _shows_emission([bump("detected", 6.0)]) is True


def test_a_bump_of_another_atom_does_not_give_the_e() -> None:
    """A detected He I bump is emission, but it is not hydrogen: no "e"."""
    from astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis import _shows_emission

    helium = {"feature": "He I 5876", "kind": "emission", "verdict": "detected", "depth": 0.3}
    hydrogen = {
        "feature": "Hydrogen Balmer series (H-beta)",
        "kind": "emission",
        "verdict": "detected",
        "depth": 0.3,
    }

    assert _shows_emission([helium]) is False
    assert _shows_emission([helium, hydrogen]) is True
