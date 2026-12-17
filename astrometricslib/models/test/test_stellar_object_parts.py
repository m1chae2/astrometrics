"""Tests for the record parts of `StellarObject` (#239).

The star holds ``sky``, ``sky_err``, ``sky_job_id``, ``catalog``,
``light_curve``, ``photometry``, ``variability`` and ``spectra`` and the
read-only ``spectrum``. The parts are not part of the dumped record, and the
star refuses the fields of the old star format.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from specutils import Spectrum

from astrometricslib.models.light_curve import PhotometrySummary
from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.product_quality import SpectrumQuality
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import StellarSpectrum, StellarSpectrumQuality

NEW_PARTS = {"sky", "sky_err", "sky_job_id", "catalog", "light_curve", "photometry", "variability", "spectra"}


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


def test_the_photometry_summary_is_the_photometry_part() -> None:
    """`photometry` holds the summary and is empty by default."""
    summary = PhotometrySummary(mean_flux=10.0 * u.adu / u.s, job_id="job")
    star = StellarObject(id="A", photometry=summary)
    assert star.photometry is summary
    assert StellarObject(id="B").photometry is None


@pytest.mark.parametrize(
    "removed",
    [
        "right_ascension",
        "declination",
        "magnitude",
        "b_minus_v",
        "spectral_type",
        "stellar_spectral_type",
        "aliases",
        "is_catalog_identified",
        "simbad_object_types",
        "gaia_variable_flag",
        "gaia_dr3_source_id",
        "vsx_variability_type",
        "catalog_match_quality",
        "session_matches",
        "spectroscopy",
        "star_data",
        "flux",
        "radius_px",
        "photometry_summary",
    ],
)
def test_the_star_refuses_the_fields_of_the_old_format(removed: str) -> None:
    """A field of the old star format is no longer a field of the star."""
    assert removed not in StellarObject.model_fields
    with pytest.raises(ValueError, match=removed):
        StellarObject(id="A", **{removed: None})


def test_the_holds_check_answers_from_the_part_or_the_stored_flags() -> None:
    """A loaded part answers from its rows; else from the library flags."""
    star = StellarObject(id="A")
    assert not star._holds_part("light_curve")
    star._stored_parts = {"light_curve": True, "spectra": False}
    del star.__dict__["light_curve"]
    assert star._holds_part("light_curve")
    assert not star._holds_part("spectra")


def test_equality_compares_the_new_records_by_value() -> None:
    """Stars are equal when their id, name, targets and records match."""
    plain = StellarObject(id="A", sky=SkyCoord(1 * u.deg, 2 * u.deg))
    same = StellarObject(id="A", sky=SkyCoord(1 * u.deg, 2 * u.deg))
    assert plain == same
    assert plain != StellarObject(id="A", sky=SkyCoord(1 * u.deg, 3 * u.deg))
    assert plain != StellarObject(id="A")
    assert plain != StellarObject(id="B", sky=SkyCoord(1 * u.deg, 2 * u.deg))
    assert plain != StellarObject(id="A", name="Other", sky=SkyCoord(1 * u.deg, 2 * u.deg))
    assert plain != StellarObject(id="A", sky=SkyCoord(1 * u.deg, 2 * u.deg), sky_job_id="job")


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
