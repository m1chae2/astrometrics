"""Tests for the approved record parts on `StellarObject` (#239, step 3f).

The parts sit beside today's fields: ``sky``, ``sky_err``, ``sky_job_id``,
``catalog``, ``light_curve``, ``variability`` and ``spectra``, the read-only
``spectrum`` and the private photometry summary. They are not part of the
saved or serialized record.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from specutils import Spectrum

from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.product_quality import SpectrumQuality
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.stellar_source import PhotometryResult, StellarObject
from astrometricslib.models.stellar_spectrum import StellarSpectrum, StellarSpectrumQuality

NEW_PARTS = {"sky", "sky_err", "sky_job_id", "catalog", "light_curve", "variability", "spectra"}


def _spectrum(job_id: str, signal_to_noise: float | None) -> StellarSpectrum:
    """Build a spectrum with the given headline signal-to-noise ratio.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The record.
    """
    data = Spectrum(spectral_axis=np.array([5000.0, 5100.0]) * u.AA, flux=np.array([1.0, 1.0]) * u.one)
    entry = (
        None
        if signal_to_noise is None
        else QualityEntry(value=signal_to_noise, status=MeasurementStatus.MEASURED, reason="", job_id=job_id)
    )
    return StellarSpectrum(
        data=data,
        target_id="t",
        configuration_id="c",
        job_id=job_id,
        quality=StellarSpectrumQuality(signal_to_noise=entry),
    )


def test_the_new_parts_exist_and_are_empty_by_default() -> None:
    """A new star has no position, catalog, light curve or spectra."""
    star = StellarObject(id="A")
    assert NEW_PARTS <= set(StellarObject.model_fields)
    assert star.sky is None
    assert star.catalog is None
    assert star.light_curve is None
    assert star.variability == []
    assert star.spectra == []
    assert star.spectrum is None


def test_the_new_parts_are_not_dumped() -> None:
    """The saved and serialized record shows none of the new parts."""
    star = StellarObject(id="A", sky=SkyCoord(1 * u.deg, 2 * u.deg), sky_job_id="job")
    assert NEW_PARTS.isdisjoint(star.model_dump())
    assert NEW_PARTS.isdisjoint(star.model_dump(by_alias=True))
    assert star.sky is not None


def test_spectrum_is_the_one_with_the_highest_signal_to_noise() -> None:
    """Highest ratio wins; none ranks last; the first of equals wins."""
    low = _spectrum("low", 5.0)
    high = _spectrum("high", 30.0)
    none = _spectrum("none", None)
    assert StellarObject(id="A", spectra=[low, high, none]).spectrum is high
    assert StellarObject(id="A", spectra=[none, low]).spectrum is low
    assert StellarObject(id="A", spectra=[none]).spectrum is none
    twin = _spectrum("twin", 30.0)
    assert StellarObject(id="A", spectra=[high, twin]).spectrum is high


def test_spectrum_quality_is_the_registered_group() -> None:
    """Spectrum quality is the generated group plus comparisons."""
    assert issubclass(StellarSpectrumQuality, SpectrumQuality)
    quality = _spectrum("j", 12.0).quality
    assert quality.headline is not None
    assert quality.headline.value == pytest.approx(12.0)


def test_the_photometry_summary_is_a_private_accessor() -> None:
    """`photometry` keeps its type; the new summary is private."""
    star = StellarObject(id="A", photometry=PhotometryResult(mean_flux=10.0, generated_by_job_id="job"))
    assert isinstance(star.photometry, PhotometryResult)
    summary = star._photometry_summary()
    assert summary is not None
    assert summary.job_id == "job"
    assert summary.mean_flux.value == pytest.approx(10.0)
    assert StellarObject(id="B", photometry=None)._photometry_summary() is None


def test_equality_ignores_the_new_parts() -> None:
    """Stars with the same saved record are equal."""
    plain = StellarObject(id="A", right_ascension=1.0, declination=2.0)
    with_parts = StellarObject(
        id="A", right_ascension=1.0, declination=2.0, sky=SkyCoord(1 * u.deg, 2 * u.deg)
    )
    assert plain == with_parts
    assert plain != StellarObject(id="B", right_ascension=1.0, declination=2.0)


def test_a_loader_fills_the_light_curve_and_spectra_once() -> None:
    """A missing light_curve or spectra is loaded the first time it is read."""
    calls: list[int] = []

    def loader() -> dict[str, object]:
        """Count the call and give the parts.

        Returns
        -------
        parts : `dict`
            The loaded parts.
        """
        calls.append(1)
        return {"light_curve": None, "spectra": []}

    star = StellarObject(id="A")
    del star.__dict__["light_curve"], star.__dict__["spectra"]
    star._parts_loader = loader
    assert star.spectra == []
    assert star.light_curve is None
    assert calls == [1]
