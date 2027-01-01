"""Purpose: Decide when the fixed equipment shape is rebuilt, and build it.

Description: The fixed shape of the equipment correction (see
`equipment_correction`) lives in the library, one version per build. A
spectroscopy job calls `prepare_equipment_response` before it reads any
star. The function counts the typed spectra of the setup (one camera, one
grating, one focal length), compares the count and the setup's fingerprint
with the last build, and builds a new version when the setup has none yet, has
changed, or has about 20% more typed spectra. A new version must fit the
catalog A and B stars better than the response in use on at least one of
median residual tilt and ripple, and not worse on the other beyond its
measured noise (a bootstrap over the scored stars, see `compare_scores`),
or it is stored as rejected and a warning is returned. Without a library
version the stored JSON response stays in use.

On the same triggers the setup's detection limits are measured again from the
same typed spectra (see `processing.detection_limit_measurement`) and stored
with their own version. A measurement that rests on too few positions or lies
far from the defaults is stored as rejected, and the earlier limits (or, with
none, the fixed defaults) stay in use.

Nothing here runs at start-up: it runs inside a spectroscopy job only.
"""

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from astrometricslib.foundation.errors import ProcessingError, StorageError
from astrometricslib.models.target import Stack
from astrometricslib.pipelines.shared.analysis_configuration import stack_equipment
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_extinction import (
    extinction_correction_factor,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import (
    REFERENCE_AIRMASS,
    EquipmentSetup,
    TypedSpectrum,
    build_shape,
    compare_scores,
    measure_tilt_and_ripple,
    median_scores,
    should_rebuild,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
    ACCEPTED,
    REJECTED,
    EquipmentCorrectionStore,
    StoredShape,
    store_for_catalog_access,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (
    InstrumentResponse,
    apply_instrument_response,
    response_from_library_shape,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import ResolutionProfile
from astrometricslib.pipelines.spectroscopy.processing.detection_limit_measurement import (
    SpectrumForLimits,
    check_measurement,
    measure_detection_limits,
)
from astrometricslib.pipelines.spectroscopy.processing.ripple_significance import (
    DETECTED_FALSE_ALARM_RATE,
    POSSIBLE_FALSE_ALARM_RATE,
    DetectionLimits,
)

__all__ = [
    "EQUIPMENT_CORRECTION_CODE_VERSION",
    "EquipmentResponseChoice",
    "prepare_equipment_response",
    "setup_fingerprint",
    "setup_key_for",
]

logger = logging.getLogger(__name__)

# What reading or building a library's correction can raise. It never stops a
# spectroscopy run: the stored response stays in use and the run goes on.
EQUIPMENT_ERRORS = (OSError, sqlite3.Error, StorageError, ProcessingError, ValueError, KeyError, TypeError)

# Written into every stored build, so a later reader knows which algorithm
# made it. Change it when `build_shape` or the star choice changes.
EQUIPMENT_CORRECTION_CODE_VERSION = "equipment-correction-4"


@dataclass(frozen=True)
class EquipmentResponseChoice:
    """The response a job uses, and what happened while choosing it.

    Attributes
    ----------
    response : `InstrumentResponse` or `None`
        The response in use: the newest accepted library version, else the
        stored JSON response (`None` when the camera has none).
    setup_key : `str`
        The setup the response belongs to.
    notices : `list` [`tuple` [`str`, `str`]]
        What to tell the user, each as a log level (``"info"`` or
        ``"warning"``) and a line of text.
    detection_limits : `DetectionLimits` or `None`
        The setup's newest accepted detection limits, or `None` for the fixed
        defaults.
    rejections : `list` [`str`]
        One plain sentence for each new version (the correction or the
        detection limits) that was refused and left the earlier one in use.
        The run reports them as a notice.
    """

    response: InstrumentResponse | None
    setup_key: str
    notices: list[tuple[str, str]]
    detection_limits: DetectionLimits | None = None
    rejections: list[str] = field(default_factory=list)


def setup_key_for(setup: EquipmentSetup) -> str:
    """Name the equipment setup.

    The camera, the grating and the focal length name the setup: a change in
    any of them is a different setup, with its own stored versions. A key made
    from the camera alone (before issue #269 added the other two) names no
    setup of today, so such a row is left unused and the setup is built once.

    Parameters
    ----------
    setup : `EquipmentSetup`
        The camera, grating and focal length.

    Returns
    -------
    setup_key : `str`
        The setup's key (see `EquipmentSetup.key`).
    """
    return setup.key


def setup_fingerprint(
    setup: EquipmentSetup, json_response: InstrumentResponse | None, profile: ResolutionProfile | None
) -> str:
    """Summarize the setup data a shape depends on.

    Parameters
    ----------
    setup : `EquipmentSetup`
        The camera, grating and focal length.
    json_response : `InstrumentResponse` or `None`
        The stored JSON response, which the shape is scaled to.
    profile : `ResolutionProfile` or `None`
        The stored line spread, which blurs the references.

    Returns
    -------
    fingerprint : `str`
        A short digest. It changes when the camera, the grating, the focal
        length, the stored response, the line spread or the code version
        changes.
    """
    parts = {
        "camera": setup_key_for(setup),
        "grating": setup.grating_key,
        "focal_length": setup.focal_length_key,
        "code": EQUIPMENT_CORRECTION_CODE_VERSION,
        "response": None
        if json_response is None
        else [list(json_response.coefficients), json_response.minimum_wavelength_angstrom],
        "line_spread": None
        if profile is None
        else [profile.wavelength_angstrom.tolist(), profile.resolution_element_angstrom.tolist()],
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _spectrum_scores(
    spectra: list[TypedSpectrum], response: InstrumentResponse, profile: ResolutionProfile | None
) -> list[tuple[float, float] | None]:
    """Score a response on each catalog A and B star.

    Parameters
    ----------
    spectra : `list` [`TypedSpectrum`]
        The typed spectra; only those of type A or B are scored.
    response : `InstrumentResponse`
        The response to apply, as the pipeline applies it.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    scores : `list` [`tuple` [`float`, `float`] or `None`]
        The residual tilt and ripple of each A or B star, in order, with
        `None` for a star that could not be scored.
    """
    scores: list[tuple[float, float] | None] = []
    for spectrum in spectra:
        if not spectrum.catalog_type.strip().upper().startswith(("A", "B")):
            continue
        flux = apply_instrument_response(spectrum.wavelength_angstrom, spectrum.flux, response)
        reference_airmass = (
            REFERENCE_AIRMASS if response.reference_airmass is None else response.reference_airmass
        )
        flux = flux * extinction_correction_factor(
            spectrum.wavelength_angstrom, spectrum.airmass, reference_airmass
        )
        score = measure_tilt_and_ripple(
            spectrum.wavelength_angstrom, flux, spectrum.catalog_type, spectrum.reddening_ebv, profile
        )
        scores.append(score)
    return scores


def _scores(
    spectra: list[TypedSpectrum], response: InstrumentResponse, profile: ResolutionProfile | None
) -> tuple[float, float] | None:
    """Score a response on catalog A and B stars.

    Parameters
    ----------
    spectra : `list` [`TypedSpectrum`]
        The typed spectra; only those of type A or B are scored.
    response : `InstrumentResponse`
        The response to apply, as the pipeline applies it.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.

    Returns
    -------
    medians : `tuple` [`float`, `float`] or `None`
        The median residual tilt size and the median ripple, or `None` when
        no A or B star could be scored.
    """
    return median_scores([score for score in _spectrum_scores(spectra, response, profile) if score])


def _library_response(
    setup: EquipmentSetup, shape: StoredShape, json_response: InstrumentResponse | None
) -> InstrumentResponse:
    """Make the response of a stored shape.

    Parameters
    ----------
    setup : `EquipmentSetup`
        The camera, grating and focal length.
    shape : `StoredShape`
        The stored accepted shape.
    json_response : `InstrumentResponse` or `None`
        Unused; kept so a caller reads one signature for both responses.

    Returns
    -------
    response : `InstrumentResponse`
        The response, versioned with the shape's version.
    """
    return response_from_library_shape(
        setup.camera_name,
        shape.wavelength_angstrom,
        shape.log_shape,
        shape.version,
        shape.star_count,
        REFERENCE_AIRMASS,
    )


def _rebuild_shape(
    store: EquipmentCorrectionStore,
    setup: EquipmentSetup,
    json_response: InstrumentResponse | None,
    profile: ResolutionProfile | None,
    spectra: list[TypedSpectrum],
    reason: str,
    fingerprint: str,
    typed_count: int,
    attempt: Any,
    notices: list[tuple[str, str]],
    rejections: list[str],
) -> None:
    """Build the fixed shape again, and keep it only when it fits better.

    Parameters
    ----------
    store : `EquipmentCorrectionStore`
        The library's equipment tables.
    setup : `EquipmentSetup`
        The camera, grating and focal length.
    json_response : `InstrumentResponse` or `None`
        The stored JSON response, which the shape is scaled to.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.
    spectra : `list` [`TypedSpectrum`]
        The setup's typed spectra.
    reason : `str`
        Why the shape is built now.
    fingerprint : `str`
        The setup's fingerprint now.
    typed_count : `int`
        How many typed spectra the library holds for the setup.
    attempt : `EquipmentAttempt` or `None`
        The setup's latest attempt.
    notices : `list` [`tuple` [`str`, `str`]]
        Where log lines are added.
    rejections : `list` [`str`]
        Where the sentence for a refused version is added.
    """
    setup_key = setup_key_for(setup)
    current = store.current_shape(setup_key)
    normalize_to = None
    if json_response is not None:
        grid = np.arange(4200.0, 8000.5, 4.0)
        normalize_to = (grid, np.log(json_response.value_at(grid)))
    shape = build_shape(spectra, profile, normalize_to)
    if shape is None:
        notices.append((
            "info",
            f"Equipment correction not rebuilt ({reason}): {len(spectra)} usable typed spectra are too few.",
        ))
        return
    candidate_version = (0 if attempt is None else attempt.version) + 1
    candidate = response_from_library_shape(
        setup.camera_name,
        shape.wavelength_angstrom,
        shape.log_shape,
        candidate_version,
        len(shape.star_ids),
        REFERENCE_AIRMASS,
    )
    baseline = _library_response(setup, current, json_response) if current is not None else json_response
    new_each = _spectrum_scores(spectra, candidate, profile)
    old_each = None if baseline is None else _spectrum_scores(spectra, baseline, profile)
    new_scores = median_scores([score for score in new_each if score])
    old_scores = None if old_each is None else median_scores([score for score in old_each if score])
    comparison = None if old_each is None else compare_scores(new_each, old_each)
    if new_scores is None:
        is_good = False
    elif old_each is None or old_scores is None:
        is_good = True
    else:
        is_good = comparison is not None and comparison.is_better
    detail = {
        "reason": reason,
        "new_median_tilt_and_ripple": None if new_scores is None else list(new_scores),
        "old_median_tilt_and_ripple": None if old_scores is None else list(old_scores),
        "difference_and_noise_allowance": None
        if comparison is None
        else [list(comparison.differences), list(comparison.allowances)],
        "nights": shape.night_count,
    }
    version = store.save_attempt(
        setup_key,
        status=ACCEPTED if is_good else REJECTED,
        fingerprint=fingerprint,
        typed_spectrum_count=typed_count,
        shape=shape,
        code_version=EQUIPMENT_CORRECTION_CODE_VERSION,
        detail=detail,
    )
    if is_good:
        notices.append((
            "info",
            f"Equipment correction rebuilt from {len(shape.star_ids)} stars, version {version} ({reason})"
            + ("." if comparison is None else f": {comparison.describe()}."),
        ))
        return
    notices.append((
        "warning",
        f"Equipment correction version {version} was rejected ({reason}): "
        + (
            f"{comparison.describe()}."
            if comparison is not None
            else "no A or B star could be scored with both responses."
        )
        + " The earlier response stays.",
    ))
    rejections.append(
        "The equipment correction was built again from the stored spectra, but it fit the A and B stars "
        "worse than the one in use, so the earlier correction stays in use."
    )


def _remeasure_detection_limits(
    store: EquipmentCorrectionStore,
    setup: EquipmentSetup,
    spectra: list[TypedSpectrum],
    reason: str,
    notices: list[tuple[str, str]],
    rejections: list[str],
) -> None:
    """Measure the setup's detection limits again and store the result.

    Parameters
    ----------
    store : `EquipmentCorrectionStore`
        The library's equipment tables.
    setup : `EquipmentSetup`
        The camera, grating and focal length.
    spectra : `list` [`TypedSpectrum`]
        The setup's typed spectra.
    reason : `str`
        Why the limits are measured now.
    notices : `list` [`tuple` [`str`, `str`]]
        Where log lines are added.
    rejections : `list` [`str`]
        Where the sentence for a refused measurement is added.
    """
    setup_key = setup_key_for(setup)
    measured = measure_detection_limits(
        SpectrumForLimits(
            spectrum.wavelength_angstrom,
            spectrum.flux,
            spectrum.resolution_element_angstrom,
            spectrum.zero_point_uncertainty_angstrom,
        )
        for spectrum in spectra
    )
    problem = check_measurement(measured)
    detail: dict[str, Any] = {
        "reason": reason,
        "code_version": EQUIPMENT_CORRECTION_CODE_VERSION,
        "detected_false_alarm_rate": DETECTED_FALSE_ALARM_RATE.default,
        "possible_false_alarm_rate": POSSIBLE_FALSE_ALARM_RATE.default,
        "detected_significance": float("nan") if measured is None else measured.detected_significance,
        "possible_significance": float("nan") if measured is None else measured.possible_significance,
        "position_count": 0 if measured is None else measured.position_count,
        "spectrum_count": 0 if measured is None else measured.spectrum_count,
        "problem": problem,
    }
    version = store.save_detection_limits(setup_key, REJECTED if problem else ACCEPTED, detail)
    if problem is None and measured is not None:
        notices.append((
            "info",
            f"Detection limits measured again, version {version} ({reason}): detected "
            f"{measured.detected_significance:.2f} and possible {measured.possible_significance:.2f} sigma, "
            f"from {measured.position_count} positions in {measured.spectrum_count} spectra.",
        ))
        return
    in_use = store.current_detection_limits(setup_key)
    stays = (
        "the earlier detection limits stay in use" if in_use else "the standard detection limits stay in use"
    )
    notices.append((
        "warning",
        f"Detection limits version {version} were not used ({reason}): {problem}; {stays}.",
    ))
    rejections.append(f"New detection limits were measured but not used, because {problem}, so {stays}.")


def prepare_equipment_response(
    store: EquipmentCorrectionStore | None,
    setup: EquipmentSetup,
    json_response: InstrumentResponse | None,
    profile: ResolutionProfile | None,
    may_rebuild: bool = True,
) -> EquipmentResponseChoice:
    """Choose the response a job uses, rebuilding the shape when due.

    The shape and the detection limits are rebuilt on the same triggers, from
    the same typed spectra. The detection limits are also measured when the
    setup has none stored yet (a library from before they were kept).

    Parameters
    ----------
    store : `EquipmentCorrectionStore` or `None`
        The library's equipment tables, or `None` when there is no library
        (the JSON response is then used).
    setup : `EquipmentSetup`
        The camera, grating and focal length of the stack being analyzed.
    json_response : `InstrumentResponse` or `None`
        The stored JSON response, the fallback.
    profile : `ResolutionProfile` or `None`
        The instrument's line spread.
    may_rebuild : `bool`, optional
        Measure the correction and the limits again when due, which writes to
        the library. `False` only reads what is stored.

    Returns
    -------
    choice : `EquipmentResponseChoice`
        The response, the detection limits, the notices to log and the
        sentences for anything refused.
    """
    setup_key = setup_key_for(setup)
    notices: list[tuple[str, str]] = []
    rejections: list[str] = []
    if store is None:
        return EquipmentResponseChoice(json_response, setup_key, notices)
    fingerprint = setup_fingerprint(setup, json_response, profile)
    attempt = store.latest_attempt(setup_key)
    typed_count = store.count_calibration_spectra(setup)
    reason = should_rebuild(
        None if attempt is None else attempt.typed_spectrum_count,
        typed_count,
        None if attempt is None else attempt.setup_fingerprint,
        fingerprint,
    )
    limits_reason = reason
    if limits_reason is None and not store.detection_limit_history(setup_key):
        limits_reason = "the setup has no detection limits yet"
    if not may_rebuild and (reason is not None or limits_reason is not None):
        notices.append((
            "warning",
            f"The equipment correction is due to be measured again ({reason or limits_reason}); "
            "nothing was written, so the stored one is used.",
        ))
    elif reason is not None or limits_reason is not None:
        spectra = store.typed_spectra(setup)
        if reason is not None:
            _rebuild_shape(
                store,
                setup,
                json_response,
                profile,
                spectra,
                reason,
                fingerprint,
                typed_count,
                attempt,
                notices,
                rejections,
            )
        if limits_reason is not None:
            _remeasure_detection_limits(store, setup, spectra, limits_reason, notices, rejections)
    stored_limits = store.current_detection_limits(setup_key)
    limits = (
        None
        if stored_limits is None
        else DetectionLimits(
            stored_limits.detected_significance, stored_limits.possible_significance, stored_limits.version
        )
    )
    current = store.current_shape(setup_key)
    response = _library_response(setup, current, json_response) if current is not None else json_response
    return EquipmentResponseChoice(response, setup_key, notices, limits, rejections)


def equipment_setup_for(camera_name: str, stack: Stack | None) -> EquipmentSetup:
    """Name the equipment a stack was made with.

    Parameters
    ----------
    camera_name : `str`
        The camera the stack is analyzed with.
    stack : `Stack` or `None`
        The target's record of the stack, or `None` when it has none.

    Returns
    -------
    setup : `EquipmentSetup`
        The camera, the grating and the focal length.
    """
    equipment = None if stack is None else stack_equipment(stack)
    return EquipmentSetup(
        camera_name=camera_name,
        grating="" if stack is None else str(stack.filter or ""),
        focal_length_mm=None if equipment is None else equipment.focal_length_mm,
    )


def choose_equipment_response(
    catalog_access: Any,
    setup: EquipmentSetup,
    json_response: InstrumentResponse | None,
    profile: ResolutionProfile | None,
    may_rebuild: bool = True,
) -> EquipmentResponseChoice | None:
    """Give the response and line limits a library holds for one setup.

    A pipeline run and the recompute script both choose through this, so they
    analyze a spectrum with the same response and limits.

    Parameters
    ----------
    catalog_access : `Any`
        The library access.
    setup : `EquipmentSetup`
        The camera, grating and focal length.
    json_response : `InstrumentResponse` or `None`
        The response stored with the program, used until the library has its
        own.
    profile : `ResolutionProfile` or `None`
        The camera's blur.
    may_rebuild : `bool`, optional
        Measure them again when due, which writes to the library.

    Returns
    -------
    choice : `EquipmentResponseChoice` or `None`
        `None`, with a warning logged, when the library's correction could not
        be read or built.
    """
    try:
        return prepare_equipment_response(
            store_for_catalog_access(catalog_access), setup, json_response, profile, may_rebuild
        )
    except EQUIPMENT_ERRORS:
        logger.warning(
            "The equipment correction could not be chosen; the stored response is used.", exc_info=True
        )
        return None
