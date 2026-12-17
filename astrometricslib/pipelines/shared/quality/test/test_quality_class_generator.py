"""Tests for the generated ``quality`` classes of the products.

They check that each product has one headline, that the checked-in generated
file matches the registry, that every metric name is a usable field name, and
that the classes and the registry refuse and keep what they should.
"""

from pathlib import Path

import pytest

import astrometricslib
from astrometricslib.models.quality import product_quality
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.measurement import MeasurementStatus, SubjectLevel
from astrometricslib.models.quality.metric_spec import MetricSpec, QualityProduct
from astrometricslib.models.quality.product_quality import LightCurveQuality, SpectrumQuality
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.pipelines.shared.quality.metric_registry import MetricRegistry, get_metric_registry
from astrometricslib.pipelines.shared.quality.quality_class_generator import (
    GENERATED_FILE_RELATIVE_PATH,
    check_field_names,
    metric_field_name,
    quality_class_name,
    render_quality_classes,
)


def test_each_product_has_exactly_one_headline() -> None:
    """Every product with metrics has one headline, on its own level."""
    registry = get_metric_registry()
    for product in QualityProduct:
        specs = registry.product_metrics(product)
        assert specs, f"{product.value} has no metrics"
        assert [spec.name for spec in specs if spec.is_headline] != []
        assert sum(spec.is_headline for spec in specs) == 1
        assert all(product.value in {level.value for level in spec.levels} for spec in specs)


def test_the_headlines_are_the_agreed_ones() -> None:
    """The headlines are frame coverage and signal to noise."""
    assert LightCurveQuality.HEADLINE_METRIC == "frame_coverage_fraction"
    assert SpectrumQuality.HEADLINE_METRIC == "signal_to_noise"


def test_the_registry_refuses_a_second_or_a_missing_headline() -> None:
    """A product with two headlines, or none, is refused."""
    registry = get_metric_registry()
    spectrum = registry.product_metrics(QualityProduct.SPECTRUM)
    other = next(spec for spec in spectrum if not spec.is_headline)
    second = other.model_copy(update={"is_headline": True})
    others = tuple(spec for spec in registry.all() if spec.name != other.name)
    with pytest.raises(ValueError, match="more than one headline"):
        MetricRegistry((*others, second))
    no_headline = tuple(
        spec.model_copy(update={"is_headline": False}) if spec.product == QualityProduct.SPECTRUM else spec
        for spec in registry.all()
    )
    with pytest.raises(ValueError, match="no headline"):
        MetricRegistry(no_headline)


def test_a_headline_must_name_its_product() -> None:
    """A metric cannot be a headline without a product."""
    spec = get_metric_registry().product_metrics(QualityProduct.SPECTRUM)[0]
    with pytest.raises(ValueError, match="headline"):
        MetricSpec.model_validate({**spec.model_dump(), "product": None, "is_headline": True})


def test_the_generated_file_is_current() -> None:
    """The checked-in classes equal what the generator writes."""
    path = Path(astrometricslib.__file__).resolve().parent / GENERATED_FILE_RELATIVE_PATH
    assert path.read_text(encoding="utf-8") == render_quality_classes(get_metric_registry()), (
        "product_quality.py is stale: run the generator module"
    )


def test_every_metric_name_is_a_valid_field_name() -> None:
    """Each product metric gives a plain, unique field name."""
    registry = get_metric_registry()
    for product in QualityProduct:
        specs = registry.product_metrics(product)
        assert check_field_names(specs) == []
        fields = set(product_quality.QUALITY_CLASS_BY_PRODUCT[product.value].model_fields)
        assert {metric_field_name(spec.name) for spec in specs} == fields
        assert product_quality.QUALITY_CLASS_BY_PRODUCT[product.value].__name__ == quality_class_name(product)


def test_the_field_name_checker_goes_red_on_broken_input() -> None:
    """A keyword, a repeat and a reserved name are reported."""
    spec = get_metric_registry().product_metrics(QualityProduct.SPECTRUM)[0]
    keyword_spec = spec.model_copy(update={"name": "spectroscopy.class"})
    reserved_spec = spec.model_copy(update={"name": "spectroscopy.headline"})
    assert len(check_field_names((keyword_spec, reserved_spec, spec, spec))) == 3


def test_product_levels_are_declared_on_the_levels() -> None:
    """The light curve and spectrum levels exist."""
    assert SubjectLevel.LIGHT_CURVE.value == "light_curve"
    assert SubjectLevel.SPECTRUM.value == "spectrum"


def test_the_classes_round_trip() -> None:
    """A filled quality class survives a dump and a load."""
    entry = QualityEntry(
        value=0.93,
        value_err=0.01,
        unit="fraction",
        status=MeasurementStatus.MEASURED,
        check_outcome=GateStatus.PASSED,
        job_id="job-1",
    )
    assumed = QualityEntry(
        value=24.0, status=MeasurementStatus.ASSUMED, reason="gain assumed to be 1 e/ADU", job_id="job-1"
    )
    light_curve = LightCurveQuality(frame_coverage_fraction=entry)
    assert light_curve.headline == entry
    assert LightCurveQuality.model_validate_json(light_curve.model_dump_json()) == light_curve
    assert LightCurveQuality.model_validate(light_curve.model_dump()) == light_curve
    spectrum = SpectrumQuality(signal_to_noise=assumed)
    assert spectrum.headline == assumed
    assert SpectrumQuality.model_validate_json(spectrum.model_dump_json()) == spectrum
    assert SpectrumQuality().headline is None


def test_an_entry_keeps_the_rules_of_a_measurement() -> None:
    """An entry refuses a missing value or reason and a NaN."""
    with pytest.raises(ValueError, match="must have a value"):
        QualityEntry(status=MeasurementStatus.MEASURED, job_id="job-1")
    with pytest.raises(ValueError, match="reason"):
        QualityEntry(status=MeasurementStatus.NOT_MEASURED, job_id="job-1")
    with pytest.raises(ValueError, match="finite"):
        QualityEntry(value=float("nan"), status=MeasurementStatus.MEASURED, job_id="job-1")
    missing = QualityEntry(status=MeasurementStatus.NOT_MEASURED, reason="no spectrum", job_id="job-1")
    assert missing.value is None
