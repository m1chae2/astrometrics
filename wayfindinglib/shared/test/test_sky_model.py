"""Purpose: Tests for the sky model and the sky geometry.

Description: Generates sky rates from known coefficients with the model's own
features and checks that the fit recovers them and reports a held-out error,
that too few nights give no model, and that the airmass behaves as derived.
"""

import pytest

from wayfindinglib.shared import sky_geometry as sg
from wayfindinglib.shared import sky_model as sm

LATITUDE, LONGITUDE, ELEVATION = 40.0, -105.0, 1500.0
# 2026-10-01 00:00 UTC.
START = 1790812800.0


def _times(nights: int = 8, per_night: int = 6) -> list[tuple[str, float]]:
    """Make observation times spread over a lunar cycle.

    Parameters
    ----------
    nights, per_night : `int`
        Number of nights, and frames per night.

    Returns
    -------
    rows : `list` [`tuple` [`str`, `float`]]
        Night id and epoch seconds. Nights are 3.7 days apart so that the Moon
        goes through its phases, and frames run from 03:00 to 08:00 UTC.
    """
    rows = []
    for night in range(nights):
        base = START + night * 3.7 * 86400.0 + 3 * 3600.0
        for frame in range(per_night):
            rows.append((f"n{night}", base + frame * 3600.0))
    return rows


def _samples(coefficients: tuple[float, float, float]) -> list[sm.SkyRateSample]:
    """Make sky-rate samples that follow the model exactly.

    Parameters
    ----------
    coefficients : `tuple` [`float`, `float`, `float`]
        c0, c1 and c2.

    Returns
    -------
    samples : `list` [`SkyRateSample`]
        The samples.
    """
    rows = _times()
    ra, dec = [300.0] * len(rows), [40.0] * len(rows)
    geometry = sg.sky_geometry([r[1] for r in rows], ra, dec, LATITUDE, LONGITUDE, ELEVATION)
    samples = []
    for (night, epoch), geo in zip(rows, geometry, strict=True):
        features = sm.sky_features(geo)
        if features is None:
            continue
        rate = sum(c * f for c, f in zip(coefficients, features, strict=True))
        samples.append(
            sm.SkyRateSample(
                frame_id=f"{night}-{epoch}",
                night_id=night,
                epoch_seconds=epoch,
                ra_deg=300.0,
                dec_deg=40.0,
                sky_rate_e_per_s_per_px=rate,
            )
        )
    return samples


def test_airmass_follows_kasten_young() -> None:
    """The airmass is 1 at the zenith, about 2 at 30 degrees.

    None below the horizon.
    """
    assert sg.airmass_from_altitude(90.0) == pytest.approx(1.0, abs=0.001)
    # Never below 1, which the records of a night refuse.
    assert min(sg.airmass_from_altitude(altitude) for altitude in (88.0, 89.0, 89.9, 90.0)) >= 1.0
    assert sg.airmass_from_altitude(30.0) == pytest.approx(1.99, abs=0.01)
    assert sg.airmass_from_altitude(0.0) is None
    assert sg.airmass_from_altitude(-5.0) is None


def test_sky_geometry_is_sensible() -> None:
    """Values are in range and the lists match the input length."""
    rows = _times(nights=2, per_night=2)
    geometry = sg.sky_geometry([r[1] for r in rows], [300.0] * 4, [40.0] * 4, LATITUDE, LONGITUDE, ELEVATION)
    assert len(geometry) == 4
    for item in geometry:
        assert 0.0 <= item.moon_illumination_fraction <= 1.0
        assert 0.0 <= item.moon_separation_deg <= 180.0
        assert -90.0 <= item.altitude_deg <= 90.0
    with pytest.raises(ValueError, match="same length"):
        sg.sky_geometry([1.0], [1.0, 2.0], [1.0], LATITUDE, LONGITUDE, ELEVATION)
    assert sg.sky_geometry([], [], [], LATITUDE, LONGITUDE, ELEVATION) == []


def test_sky_model_recovers_known_coefficients_and_reports_held_out_error() -> None:
    """A noiseless set gives back the coefficients and a tiny error."""
    truth = (0.4, 0.15, 0.3)
    outcome = sm.fit_sky_model(_samples(truth), "key", LATITUDE, LONGITUDE, ELEVATION)
    assert outcome.model is not None
    model = outcome.model
    assert model.model_derived
    assert model.constant == pytest.approx(truth[0], rel=0.05)
    assert model.held_out_relative_error < 0.05
    assert model.nights_used >= sm.MINIMUM_NIGHTS_FOR_SKY_MODEL.default


def test_prediction_without_the_moon_is_lower_when_the_moon_is_up() -> None:
    """The moonless rate never exceeds the full prediction."""
    outcome = sm.fit_sky_model(_samples((0.4, 0.15, 0.3)), "key", LATITUDE, LONGITUDE, ELEVATION)
    assert outcome.model is not None
    for sample in _samples((0.4, 0.15, 0.3))[:12]:
        prediction = sm.predict_sky_rate_at(
            outcome.model, sample.epoch_seconds, 300.0, 40.0, LATITUDE, LONGITUDE, ELEVATION
        )
        assert prediction.sky_rate_e_per_s_per_px >= prediction.moonless_sky_rate_e_per_s_per_px


def test_too_few_nights_give_no_model_and_a_reason() -> None:
    """Fewer than five nights gives None with the reason."""
    samples = [s for s in _samples((0.4, 0.15, 0.3)) if s.night_id in {"n0", "n1", "n2"}]
    outcome = sm.fit_sky_model(samples, "key", LATITUDE, LONGITUDE, ELEVATION)
    assert outcome.model is None
    assert "nights" in (outcome.reason or "")


def test_moon_phase_function_follows_krisciunas_and_schaefer() -> None:
    """The phase function is 1 at full Moon and about 0.09 at quarter phase."""
    assert sm.moon_phase_function(0.0) == pytest.approx(1.0)
    assert sm.moon_phase_function(90.0) == pytest.approx(0.091, abs=0.003)
    assert sm.moon_phase_function(90.0) > sm.moon_phase_function(150.0)
    assert sm.moon_phase_angle_deg(1.0) == pytest.approx(0.0)
    assert sm.moon_phase_angle_deg(0.5) == pytest.approx(90.0)


def test_moon_term_uses_the_moons_own_extinction_and_phase() -> None:
    """A low Moon is dimmer than a high one, a quarter Moon than full."""

    def term(altitude: float, illumination: float) -> float:
        """Give the Moon term for a Moon at an altitude and lit fraction.

        Returns
        -------
        term : `float`
            The third model feature.
        """
        geometry = sg.SkyGeometry(
            epoch_seconds=0.0,
            altitude_deg=60.0,
            airmass=sg.airmass_from_altitude(60.0),
            moon_altitude_deg=altitude,
            moon_separation_deg=60.0,
            moon_illumination_fraction=illumination,
        )
        features = sm.sky_features(geometry)
        assert features is not None
        return features[2]

    assert term(-5.0, 1.0) == pytest.approx(0.0)
    assert term(10.0, 1.0) < term(70.0, 1.0)
    assert term(70.0, 0.5) / term(70.0, 1.0) == pytest.approx(0.091, abs=0.003)
