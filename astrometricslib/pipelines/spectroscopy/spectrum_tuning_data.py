"""Purpose: Read the stored star spectra that the instrument tuners measure.

Description: Issue #175 Phase D. The instrument and classification tuners
(`instrument_tuning.py` and `classification_tuning.py`) derive their values
from the star spectra already in the library. This module reads those spectra
once into small plain records and offers the few statistics the tuners share.
Keeping the loading and the statistics here, apart from the tuners, lets the
statistics be tested on plain numbers without a library.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy import units as u

from astrometricslib.foundation.tuning import TuningInputs, TuningSkippedError
from astrometricslib.models.stellar_source import ladder_position
from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.robust_statistics import robust_sigma
from astrometricslib.utilities.table_cells import optional_float

# How many stars are loaded from the library at once.
_LOAD_CHUNK_SIZE = 200

# The names a frame's filter takes when it is the spectroscopy grating.
_SPECTRAL_FILTER_NAMES = ("SPEC", "STAR ANALYZER 200", "SPECTROSCOPY")


@dataclass(frozen=True)
class StoredStarSpectrum:
    """One star's stored spectrum and the catalog facts to compare with.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    wavelength_angstrom : `numpy.ndarray`
        The wavelengths, in Angstroms.
    intensity : `numpy.ndarray`
        The stored brightness: the response-corrected flux, or the extracted
        brightness when the camera has no response.
    intensity_error : `numpy.ndarray` or `None`
        The 1-sigma error of each brightness, or `None` when none was stored.
    quantum_efficiency_corrected : `numpy.ndarray` or `None`
        The brightness corrected for the sensor's quantum efficiency, read
        from the spectrum's private ``QE_FLUX`` array. `None` for a spectrum
        stored without it (the camera has no quantum-efficiency curve).
    response_corrected : `numpy.ndarray` or `None`
        The brightness with the instrument response removed (NaN outside the
        response's range).
    resolution_element_angstrom : `float` or `None`
        The spectrum's own resolution element, in Angstroms.
    trail_width_px : `numpy.ndarray` or `None`
        The trail's sigma at each step, in pixels (0.0 marks a failed fit).
    catalog_type : `str`
        The catalog spectral type, or an empty string.
    catalog_b_minus_v : `float` or `None`
        The catalog B-V colour.
    own_rms : `float` or `None`
        The relative RMS of the stored match to the references.
    gaia_residual_rms : `float` or `None`
        The residual RMS against Gaia XP, when the comparison ran.
    gaia_slope_percent : `float` or `None`
        The slope against Gaia XP, in percent per 1000 Angstroms.
    own_rms_limit : `float` or `None`
        The poor-match limit stored with `own_rms` (the spectrum's own
        limit, from its noise), or `None` when none was stored.
    """

    star_id: str
    wavelength_angstrom: np.ndarray
    intensity: np.ndarray
    intensity_error: np.ndarray | None
    quantum_efficiency_corrected: np.ndarray | None
    response_corrected: np.ndarray | None
    resolution_element_angstrom: float | None
    trail_width_px: np.ndarray | None
    catalog_type: str
    catalog_b_minus_v: float | None
    own_rms: float | None
    gaia_residual_rms: float | None
    gaia_slope_percent: float | None
    own_rms_limit: float | None = None


def require_spectral_filter(inputs: TuningInputs) -> None:
    """Skip a tuning run for a filter that is not the spectroscopy grating.

    Parameters
    ----------
    inputs : `TuningInputs`
        What the tuner was given.

    Raises
    ------
    TuningSkippedError
        If the filter is not the spectroscopy grating.
    """
    if str(inputs.filter_name).upper() not in _SPECTRAL_FILTER_NAMES:
        raise TuningSkippedError(f"{inputs.filter_name!r} is not the spectroscopy grating")


def stored_star_spectrum(star: Any) -> StoredStarSpectrum | None:
    """Make a record from one library star.

    Parameters
    ----------
    star : `StellarObject`
        A star from the library.

    Returns
    -------
    record : `StoredStarSpectrum` or `None`
        The record, or `None` when the star has no usable spectrum.
    """
    spectrum = star.spectrum
    if spectrum is None:
        return None
    wavelengths = np.asarray(spectrum.data.spectral_axis.to_value(u.AA), dtype=float)
    intensity = np.asarray(spectrum.data.flux.value, dtype=float)
    if wavelengths.size == 0 or wavelengths.shape != intensity.shape:
        return None
    uncertainty = spectrum.data.uncertainty
    errors = None if uncertainty is None else np.asarray(uncertainty.array, dtype=float)
    meta_arrays = spectrum.data.meta.get(EXTRA_ARRAYS_KEY, {})
    trail_width = meta_arrays.get("TRAIL_WIDTH")
    is_response_corrected = bool(spectrum.data.meta.get("is_response_corrected", False))
    comparison = spectrum.quality.gaia_xp_comparison
    compared = comparison is not None and comparison.status == "compared"
    rms_entry = spectrum.quality.classification_rms
    # The flux is the response-corrected brightness (or the extracted one when
    # the camera has no response). The quantum-efficiency-corrected brightness
    # is kept as a private array of the spectrum, for the response tuner.
    qe_flux = meta_arrays.get("QE_FLUX")
    quantum_efficiency_corrected = None if qe_flux is None else np.asarray(qe_flux, dtype=float)
    if quantum_efficiency_corrected is not None and quantum_efficiency_corrected.shape != wavelengths.shape:
        quantum_efficiency_corrected = None
    return StoredStarSpectrum(
        star_id=str(star.id),
        wavelength_angstrom=wavelengths,
        intensity=intensity,
        intensity_error=errors if errors is not None and errors.shape == wavelengths.shape else None,
        quantum_efficiency_corrected=quantum_efficiency_corrected,
        response_corrected=intensity if is_response_corrected else None,
        resolution_element_angstrom=optional_float(spectrum.extraction.resolution_element_angstrom),
        trail_width_px=None if trail_width is None else np.asarray(trail_width, dtype=float),
        catalog_type=str((star.catalog.spectral_type if star.catalog is not None else None) or ""),
        catalog_b_minus_v=optional_float(star.catalog.b_minus_v if star.catalog is not None else None),
        own_rms=optional_float(None if rms_entry is None else rms_entry.value),
        gaia_residual_rms=optional_float(comparison.residual_rms_fraction) if compared else None,
        gaia_slope_percent=optional_float(comparison.slope_pct_per_1000_angstrom) if compared else None,
        own_rms_limit=optional_float(
            None if rms_entry is None or rms_entry.limit is None else rms_entry.limit.value
        ),
    )


def load_stored_star_spectra(astrometrics: Any) -> list[StoredStarSpectrum]:
    """Read every stored star spectrum from the library.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.

    Returns
    -------
    spectra : `list` [`StoredStarSpectrum`]
        One record for each star that has a spectrum.

    Raises
    ------
    TuningSkippedError
        If the library holds no star spectra.
    """
    catalog_access = astrometrics._catalog_access
    summaries = [summary for summary in catalog_access.list_star_summaries() if summary.has_spectra]
    spectra: list[StoredStarSpectrum] = []
    for start in range(0, len(summaries), _LOAD_CHUNK_SIZE):
        chunk = summaries[start : start + _LOAD_CHUNK_SIZE]
        for star in catalog_access.get_by_ids("stellar_catalog", [summary.id for summary in chunk]):
            record = stored_star_spectrum(star)
            if record is not None:
                spectra.append(record)
    if not spectra:
        raise TuningSkippedError("the library holds no stored star spectra")
    return spectra


def upper_limit_from_spread(values: Sequence[float] | np.ndarray, sigma_multiple: float) -> float:
    """Place a limit above the ordinary spread of some values.

    Parameters
    ----------
    values : `Sequence` [`float`] or `numpy.ndarray`
        The values measured on ordinary stars.
    sigma_multiple : `float`
        How many robust standard deviations above the median to put the limit.

    Returns
    -------
    limit : `float`
        The median plus `sigma_multiple` robust standard deviations.
    """
    array = np.asarray(values, dtype=float)
    return float(np.median(array)) + sigma_multiple * robust_sigma(array)


def symmetric_limit_from_spread(values: Sequence[float] | np.ndarray, sigma_multiple: float) -> float:
    """Place a limit on the size of values that scatter around zero.

    Parameters
    ----------
    values : `Sequence` [`float`] or `numpy.ndarray`
        Signed values measured on ordinary stars.
    sigma_multiple : `float`
        How many robust standard deviations to allow.

    Returns
    -------
    limit : `float`
        The size of the median plus `sigma_multiple` robust standard
        deviations. A value is flagged when its size is above this.
    """
    array = np.asarray(values, dtype=float)
    return abs(float(np.median(array))) + sigma_multiple * robust_sigma(array)


def reference_label(catalog_type: str, available_labels: Sequence[str]) -> str | None:
    """Find the bundled reference spectrum that matches a catalog type.

    Parameters
    ----------
    catalog_type : `str`
        A catalog type such as ``"A0V"`` or ``"K2III"``.
    available_labels : `Sequence` [`str`]
        The labels of the bundled references.

    Returns
    -------
    label : `str` or `None`
        The longest label the catalog type starts with, when the type is on
        the ladder; `None` otherwise.
    """
    if ladder_position(catalog_type) is None:
        return None
    trimmed = catalog_type.strip().upper().replace(" ", "")
    for label in sorted(available_labels, key=len, reverse=True):
        if trimmed.startswith(label.upper()):
            return label
    return None


def declare_method_choice(
    name: str, default: float, unit: str, description: str, register_entry: str, kind: HardcodedKind
) -> TunedParameter:
    """Declare a number a tuning method needs, with the reason it is fixed.

    Parameters
    ----------
    name : `str`
        The parameter name.
    default : `float`
        The value.
    unit : `str`
        Its unit.
    description : `str`
        What it is for, in one sentence.
    register_entry : `str`
        The validation register entry of the value the method tunes.
    kind : `HardcodedKind`
        Why it may stay in the code.

    Returns
    -------
    parameter : `TunedParameter`
        The declaration.
    """
    return TunedParameter(
        name=name,
        default=default,
        unit=unit,
        description=description,
        role=ParameterRole.MEASUREMENT,
        source=ParameterSource.HARDCODED,
        kind=kind,
        register_entry=register_entry,
    )
