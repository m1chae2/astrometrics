"""Purpose: Test the lookup of a star's dust reddening, end to end.

Description: A `SpectroscopyPipeline` is built with a fake reddening driver,
so no Gaia query leaves the machine, and it processes the counts a reddened
G0V star of known reddening would give this instrument. The tests check which
star gets a reddening lookup (only one with a Gaia DR3 id), that the value is
stored with the star's catalog values, and that the type stays as observed.
"""

from collections.abc import Iterable
from types import SimpleNamespace

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile
from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningDriver, ReddeningEstimate
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.catalog_star_identity import gaia_dr3_source_id_of
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import load_instrument_response
from astrometricslib.pipelines.spectroscopy.pre_processing.quantum_efficiency_correction import (
    curve_from_profile_record,
    interpolate_quantum_efficiency,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    blur_to_resolution_profile,
    load_line_spread_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction import redden_spectrum
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import _get_reference_templates
from astrometricslib.pipelines.spectroscopy.processing.star_reddening import (
    look_up_star_reddening,
    prefetch_star_reddening,
)
from astrometricslib.pipelines.spectroscopy.test.spectrum_helpers import apply_result
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig

CAMERA_NAME = "ZWO ASI 533MM Pro"
GAIA_ID = 1328045433153485824
EBV = 0.3
_FAKE_IMAGE = SimpleNamespace()


class FakeReddening(ReddeningDriver):
    """A reddening source with one fixed answer.

    Attributes
    ----------
    calls : `list` [`int`]
        The Gaia source ids asked for, in order.
    """

    def __init__(self, ebv: float | None, fail: bool = False) -> None:
        """Store the answer.

        Parameters
        ----------
        ebv : `float` or `None`
            The E(B-V) to give for every id, or `None` for "no value".
        fail : `bool`, optional
            Raise `ExternalServiceError` instead of answering.
        """
        self._ebv = ebv
        self._fail = fail
        self.calls: list[int] = []
        self.prefetched: list[set[int]] = []

    def prefetch_reddening(self, gaia_source_ids: Iterable[int]) -> None:
        """Record the ids and raise when the fake was built to fail.

        Raises
        ------
        ExternalServiceError
            When the fake was built to fail.
        """
        self.prefetched.append(set(gaia_source_ids))
        if self._fail:
            raise ExternalServiceError("fake batch outage")

    def get_reddening(self, gaia_source_id: int) -> ReddeningEstimate | None:
        """Record the call and answer.

        Returns
        -------
        estimate : `ReddeningEstimate` or `None`
            The fixed answer.

        Raises
        ------
        ExternalServiceError
            When the fake was built to fail.
        """
        self.calls.append(gaia_source_id)
        if self._fail:
            raise ExternalServiceError("fake outage")
        if self._ebv is None:
            return None
        return ReddeningEstimate(ebv=self._ebv, source="fake catalog", gaia_source_id=gaia_source_id)


def build_pipeline(driver: ReddeningDriver) -> SpectroscopyPipeline:
    """Build a pipeline for the test camera with a given reddening source.

    Parameters
    ----------
    driver : `ReddeningDriver`
        The reddening source.

    Returns
    -------
    pipeline : `SpectroscopyPipeline`
        The pipeline.
    """
    camera = CameraConfig(
        name=CAMERA_NAME,
        pixel_size_um=3.76,
        sensor_width_px=900,
        sensor_height_px=900,
        sensor_min_wavelength=300.0,
        sensor_max_wavelength=1000.0,
    )
    config = SpectroscopyConfig(camera=camera, grating_distance_mm=16.5)
    return SpectroscopyPipeline(config=config, drivers=Drivers(reddening=driver))


def extraction_result(spectral_type: str, ebv: float) -> dict[str, object]:
    """Build the extraction result a reddened star of known type would give.

    The template is blurred to the instrument's line spread, reddened, then
    multiplied by the sensor's quantum efficiency and the instrument response,
    which the pipeline divides out again.

    Parameters
    ----------
    spectral_type : `str`
        The template's label.
    ebv : `float`
        The reddening to apply, in magnitudes.

    Returns
    -------
    result : `dict`
        An extraction result for `_apply_result_to_stellar_object`.
    """
    wavelength, flux = _get_reference_templates()[spectral_type]
    profile = load_line_spread_profile(CAMERA_NAME)
    assert profile is not None
    reddened = redden_spectrum(wavelength, blur_to_resolution_profile(wavelength, flux, profile), ebv)
    curve = curve_from_profile_record(resolve_camera_profile(CAMERA_NAME).quantum_efficiency)
    response = load_instrument_response(CAMERA_NAME)
    quantum_efficiency = interpolate_quantum_efficiency(wavelength / 10.0, curve)
    counts = reddened * quantum_efficiency * response.value_at(wavelength)
    return {
        "detected_angle": 0.0,
        "wavelengths": (wavelength / 10.0).tolist(),
        "intensities": counts.tolist(),
        "target_pos": (100.0, 200.0),
        "trail_centerline_px": None,
        "trail_width_px": None,
    }


def _catalog_with_gaia_id(gaia_source_id: int) -> CatalogValues:
    """Make catalog values that carry a Gaia source number.

    Parameters
    ----------
    gaia_source_id : `int`
        The Gaia DR3 source number.

    Returns
    -------
    values : `CatalogValues`
        Values from SIMBAD with that number.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="job",
        sky=SkyCoord(279.2347 * u.deg, 38.7837 * u.deg),
        gaia_source_id=gaia_source_id,
    )


# ------------------------------------------------------- finding the id


@pytest.mark.parametrize(
    ("star", "expected"),
    [
        (StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=f"Gaia DR3 {GAIA_ID}"), GAIA_ID),
        (StellarObject(id="Star_4", name=f"Gaia DR3 {GAIA_ID}"), GAIA_ID),
        (StellarObject(id="HD 172167", name="Vega", target_ids=[f"Gaia DR3 {GAIA_ID}"]), GAIA_ID),
        (StellarObject(id="HD 172167", name="Vega", catalog=_catalog_with_gaia_id(GAIA_ID)), GAIA_ID),
        (StellarObject(id="HD 172167", name="Vega"), None),
        (StellarObject(id="Gaia DR3 J279.2347+38.7837", name="Gaia DR3 J279.2347+38.7837"), None),
        (StellarObject(id="FIELD_J2792+3878", name=""), None),
    ],
)
def test_the_gaia_id_is_read_from_the_star_names(star: StellarObject, expected: int | None) -> None:
    """Verify only a ``Gaia DR3 <digits>`` name gives a source id."""
    assert gaia_dr3_source_id_of(star) == expected


def test_a_star_with_no_gaia_id_is_not_looked_up() -> None:
    """Verify the driver is never asked about a SIMBAD-named star."""
    driver = FakeReddening(0.3)

    assert look_up_star_reddening(StellarObject(id="HD 172167", name="Vega"), driver) is None
    assert driver.calls == []


def test_a_failed_lookup_gives_no_reddening_and_no_error() -> None:
    """Verify a catalog outage leaves the star unreddened, without an error."""
    driver = FakeReddening(0.3, fail=True)

    star = StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=f"Gaia DR3 {GAIA_ID}")

    assert look_up_star_reddening(star, driver) is None
    assert driver.calls == [GAIA_ID]


def test_a_failed_lookup_is_reported_to_the_caller_with_its_reason(caplog: pytest.LogCaptureFixture) -> None:
    """Verify the failure callback runs and the debug log carries the reason.

    The reason is not a warning for each star: one warning for the run is
    written when the batch lookup or the first query fails.
    """
    driver = FakeReddening(0.3, fail=True)
    star = StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=f"Gaia DR3 {GAIA_ID}")
    failures: list[Exception] = []

    with caplog.at_level("DEBUG"):
        assert look_up_star_reddening(star, driver, on_failure=failures.append) is None

    assert len(failures) == 1
    assert "fake outage" in caplog.text
    assert not [record for record in caplog.records if record.levelname in {"WARNING", "ERROR"}]


def test_the_prefetch_sends_each_gaia_id_once_and_skips_stars_without_one() -> None:
    """Verify one prefetch call carries the distinct Gaia ids of the stars."""
    driver = FakeReddening(0.3)
    stars = [
        StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=""),
        StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=""),
        StellarObject(id="HD 172167", name="Vega"),
    ]

    assert prefetch_star_reddening(stars, driver) is True
    assert driver.prefetched == [{GAIA_ID}]
    assert prefetch_star_reddening([StellarObject(id="HD 172167", name="Vega")], driver) is True
    assert len(driver.prefetched) == 1


def test_a_failed_prefetch_is_logged_with_its_reason_and_does_not_raise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify a batch outage returns False and logs the reason."""
    driver = FakeReddening(0.3, fail=True)
    star = StellarObject(id=f"Gaia DR3 {GAIA_ID}", name="")

    with caplog.at_level("WARNING"):
        assert prefetch_star_reddening([star], driver) is False

    assert "fake batch outage" in caplog.text


def test_the_pipeline_counts_stars_whose_reddening_lookup_failed() -> None:
    """Verify a failing catalog leaves the star unreddened and counted."""
    pipeline = build_pipeline(FakeReddening(0.3, fail=True))
    star = StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=f"Gaia DR3 {GAIA_ID}")

    apply_result(pipeline, extraction_result("G0V", 0.0), _FAKE_IMAGE, star.id, stars={star.id: star})

    assert pipeline.last_run_reddening_lookup_failed_count == 1


# --------------------------------------------- the pipeline-built result


def test_the_pipeline_types_a_reddened_star_as_observed() -> None:
    """Verify Gaia's E(B-V) is looked up once and changes no type."""
    driver = FakeReddening(EBV)
    pipeline = build_pipeline(driver)
    star = StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=f"Gaia DR3 {GAIA_ID}")

    result = apply_result(
        pipeline, extraction_result("G0V", EBV), _FAKE_IMAGE, star.id, stars={star.id: star}
    )
    assert driver.calls == [GAIA_ID]
    assert result.self_determined_spectral_type != "G0"
    assert "dereddened" not in result.self_determined_spectral_type_note


def test_a_star_without_a_gaia_id_is_not_looked_up_and_is_classified_as_observed() -> None:
    """Verify the observed type is given when there is no E(B-V)."""
    driver = FakeReddening(EBV)
    pipeline = build_pipeline(driver)
    star = StellarObject(id="HD 172167", name="Vega")

    applied = apply_result(
        pipeline, extraction_result("G0V", EBV), _FAKE_IMAGE, star.id, stars={star.id: star}
    )

    assert driver.calls == []
    assert applied.self_determined_spectral_type not in ("G0V", "Unknown")


def test_a_gaia_star_the_catalog_has_no_value_for_is_classified_as_observed() -> None:
    """Verify a `None` answer from the catalog leaves the spectrum observed."""
    driver = FakeReddening(None)
    pipeline = build_pipeline(driver)
    star = StellarObject(id=f"Gaia DR3 {GAIA_ID}", name=f"Gaia DR3 {GAIA_ID}")

    applied = apply_result(
        pipeline, extraction_result("G0V", EBV), _FAKE_IMAGE, star.id, stars={star.id: star}
    )

    assert driver.calls == [GAIA_ID]
    assert applied.self_determined_spectral_type not in ("G0V", "Unknown")


# ------------------------------- Gaia's value on the star's catalog values


def _star_with_catalog(reddening_ebv: float | None = None) -> StellarObject:
    """Make a Gaia-numbered star whose catalog values may hold a reddening.

    Parameters
    ----------
    reddening_ebv : `float`, optional
        A reddening already stored with the catalog values.

    Returns
    -------
    star : `StellarObject`
        The star, with SIMBAD catalog values that carry the Gaia number.
    """
    catalog = _catalog_with_gaia_id(GAIA_ID).model_copy(
        update={"spectral_type": "K0V", "b_minus_v": 0.8, "reddening_ebv": reddening_ebv}
    )
    return StellarObject(id="HD 172167", name="Vega", catalog=catalog)


def test_a_run_stores_gaias_reddening_with_the_catalog_values() -> None:
    """Verify Gaia's answer is stored in ``catalog.reddening_ebv`` only."""
    star = _star_with_catalog()
    pipeline = build_pipeline(FakeReddening(EBV))

    apply_result(pipeline, extraction_result("G0V", EBV), _FAKE_IMAGE, star.id, stars={star.id: star})

    stored = pipeline._star_records[star.id].catalog
    assert stored is not None
    assert stored.reddening_ebv == pytest.approx(EBV)
    assert type(stored.reddening_ebv) is float
    assert stored.spectral_type == "K0V"
    assert stored.b_minus_v == pytest.approx(0.8)
    assert stored.gaia_source_id == GAIA_ID


def test_a_failed_lookup_leaves_the_catalog_reddening_empty_and_counts_the_star() -> None:
    """Verify an outage stores no reddening and counts the star."""
    star = _star_with_catalog()
    pipeline = build_pipeline(FakeReddening(EBV, fail=True))

    apply_result(pipeline, extraction_result("G0V", 0.0), _FAKE_IMAGE, star.id, stars={star.id: star})

    assert pipeline._star_records[star.id].catalog.reddening_ebv is None
    assert pipeline.last_run_reddening_lookup_failed_count == 1


def test_a_run_without_an_answer_keeps_a_stored_catalog_reddening() -> None:
    """Verify a failed lookup keeps a reddening stored before."""
    star = _star_with_catalog(reddening_ebv=0.12)
    pipeline = build_pipeline(FakeReddening(EBV, fail=True))

    apply_result(pipeline, extraction_result("G0V", 0.0), _FAKE_IMAGE, star.id, stars={star.id: star})

    assert pipeline._star_records[star.id].catalog.reddening_ebv == pytest.approx(0.12)
