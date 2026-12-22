"""Extracts a light spectrum for each star found in a spectral image.

Astrometry is the core layer: spectroscopy reads a plate solution and the
stars astrometry detected, and never starts an astrometry run. The solution
is, in order, the one of the target's solved imaging stack of the same camera
and optic (turned back when stacking turned that stack north-up, then shifted
or rotated onto the spectral stack), else the spectral stack's own when an
astrometry run has solved it (see `resolve_spectral_stack_solution`). The
stars are the stars astrometry detected on that same stack, from the stack's
``detections`` table (where each star was found in the stack's pixels), and
the library's records of them (their measured sky position and their catalog
values), with a brightness cut (`REFERENCE_FAINT_LIMIT_G`). The stage runner
skips spectroscopy when the solution or the detections are missing or out of
date (`tasks.missing_astrometry_reason`), and the adapter refuses inside, as
photometry does. Both also refuse an image that is no stack of the target,
because each spectrum is saved with the stack it came from.

Without either, the stage is skipped and no star is named from the mount's
reported position. The adapter runs no star finder on the spectral stack.
It finds the bright dots (seeds) only to line the stack up with the
solution, then places each star of the direct image at its zero order (see
`zero_order_placement`), as private `SpectralPlacement` records (see
`spectral_placement`). The target's own position is placed too. Whether it is
an extended object is not read from the catalog: the trail's measured width
decides (see `extended_trail`). Then it runs `SpectroscopyPipeline` to pull a
spectrum out of each one, records the result as a
`SpectroscopyQualitySummary`, and saves the stars, each with its spectrum.
"""

import logging
import math
import sqlite3
import statistics
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib.foundation.errors import ProcessingError, StorageError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.quality.quality_summary import (
    SPECTROSCOPY_PIPELINE_VERSION,
    SpectroscopyPipelineQualityMetrics,
    SpectroscopyQualitySummary,
)
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import EXTRA_ARRAYS_KEY
from astrometricslib.models.target import Target
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.photometry.processing.target_amplitude import MAXIMUM_TARGET_DISTANCE_ARCSEC
from astrometricslib.pipelines.pipeline_base import (
    RERUN_REASON_KEY,
    AnalysisPipeline,
    PipelineRequest,
    Result,
    run_pipeline,
)
from astrometricslib.pipelines.shared.analysis_configuration import stack_equipment
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.simbad_object_types import separation_arcsec
from astrometricslib.pipelines.shared.stack_entries import (
    newest_stack_path,
    stack_entry_for_path,
)
from astrometricslib.pipelines.shared.star_recording import name_position_only_stars_locally
from astrometricslib.pipelines.shared.target_center_hint import (
    SpectralStackSolution,
    resolve_solved_stack_center_hint,
    resolve_solved_stack_wcs,
    resolve_spectral_stack_solution,
    resolve_target_center_hint,
)
from astrometricslib.pipelines.spectroscopy.pipeline import SpectrumSource
from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp import (
    gaia_xp_gate,
    gaia_xp_rows,
    summarize_gaia_xp,
)
from astrometricslib.pipelines.spectroscopy.post_processing.record_quality import (
    record_spectroscopy_quality,
    spectroscopy_run_gates,
    spectrum_facts,
    stage_quality_labels,
    stage_quality_rows,
    summarize_stage_quality,
)
from astrometricslib.pipelines.spectroscopy.post_processing.wavelength_scale import (
    summarize_wavelength_scale,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction import (
    EquipmentSetup,
    a_star_drift_with_reason,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_correction_store import (
    store_for_catalog_access,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.equipment_rebuild import (
    prepare_equipment_response,
    setup_key_for,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import (
    TARGET_SOURCE,
    ReferenceStar,
    SpectralPlacement,
    is_unnamed_placement,
)
from astrometricslib.pipelines.spectroscopy.record_and_flag_spectroscopy_stars import (
    record_and_flag_spectroscopy_stars,
)
from astrometricslib.utilities.target_object_category import catalog_object_type

logger = logging.getLogger(__name__)

# How far from the frame centre, in degrees, a reference star may be and still
# be used to name the stars in a spectral frame. The frame is 3008 pixels of
# about 1.9 arcseconds (1.6 degrees) on a side, so its corners are 1.13
# degrees from the centre; 1.5 degrees allows for a mount pointing error of
# a few tenths of a degree and nothing more. Before this limit, a target with
# no stars of its own was registered against every named star in the catalog,
# and on 2026-09-24 25 of 69 stored spectra (Albireo, Alnath and M 57 fields)
# carried the name of a star 6 to 145 degrees away.
# It stands for about the field of view (1.5 on the reference setup, 0.94 ×
# the field of view), so it follows the field of view the run measures.
REGISTRATION_REFERENCE_FIELD_RADIUS_DEG = TunedParameter(
    name="spectroscopy.registration_reference_field_radius_deg",
    default=factor_for(1.5, RunBasis.FIELD_OF_VIEW_DEG),
    unit="× field of view",
    description=(
        "How far from the frame centre a reference star may "
        "be and still be used to name spectral-frame stars."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.MOUNT, EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D53",
    basis=RunBasis.FIELD_OF_VIEW_DEG,
    reference_value=1.5,
)

# The faintest star, by its catalog magnitude, that is used as a reference
# star. A stack's detections hold 6,000 to 35,000 stars, and each one used is
# placed on the spectral image and its trail is estimated, so a limit is
# needed. It is set where the quick trail estimate
# (`estimate_trail_signal_to_noise`) stops reaching the save limit
# (`PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE`), plus a margin: a fainter star is
# dropped by the trail check, or has no usable spectrum. On M 27 the estimate
# of the stars from G 8 to G 13 falls by 0.187 dex a magnitude and crosses 15
# at G 13.95 (M 13 crosses at 14.58, M 57 at 13.21; partly measured).
# The faintest saved spectrum on the three stacks is G 14.80, 0.85 mag past
# the M 27 crossing, so the limit is that crossing plus 1.0 mag, 15.0.
# The target's own star is kept at any brightness.
REFERENCE_FAINT_LIMIT_G = TunedParameter(
    name="spectroscopy.reference_faint_limit_g",
    default=15.0,
    unit="mag",
    description="The faintest catalog magnitude of a star used as a reference star.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-36",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13", "M 27", "M 57", "Vega"),
    allowed_range=(5.0, 21.0),
    minimum_sample=1,  # a sample is a spectral stack with a stack of the same field that has detections
)


def spectrum_star_limit(options: dict[str, Any]) -> int | None:
    """Return how many of the brightest stars a run analyzes.

    There is no default cap. The user removed the top-10 default on
    2026-11-01, together with the cap on how many neighbors the wing fit
    gives their own position shift (`MAXIMUM_FITTED_NEIGHBORS`), so every
    usable identified star is processed unless the caller sets a limit.

    Parameters
    ----------
    options : `dict` [`str`, `Any`]
        The stage's options. ``limit`` caps the count; left out or `None`,
        every candidate star is processed.

    Returns
    -------
    limit : `int` or `None`
        The caller's cap, or `None` for no cap.
    """
    return options.get("limit")


def _own_solution_center_hint(solution: SpectralStackSolution) -> tuple[float | None, float | None]:
    """Find a spectral stack's centre on the sky from its own solution.

    Parameters
    ----------
    solution : `SpectralStackSolution`
        The spectral stack's own plate solution.

    Returns
    -------
    center_ra : `float` or `None`
        The centre's right ascension in decimal degrees, or `None` when the
        stack's size cannot be read.
    center_dec : `float` or `None`
        The declination in decimal degrees, or `None` under the same
        condition.
    """
    from astrometricslib._internal.drivers.fits_access import read_header

    try:
        header = read_header(solution.stack_path)
    except OSError:
        return None, None
    center_ra, center_dec = solution.wcs.pixel_to_world_values(
        header.get("NAXIS1", 0) / 2.0, header.get("NAXIS2", 0) / 2.0
    )
    return float(center_ra), float(center_dec)


def _field_center_for_registration(
    stack_path: str, hint_ra: float | None, hint_dec: float | None
) -> tuple[float, float] | None:
    """Find roughly where on the sky a spectral stack points.

    Prefers the plate-solved position hint; otherwise reads the mount's
    ``RA`` and ``DEC`` (decimal degrees) from the stack's FITS header.

    Parameters
    ----------
    stack_path : `str`
        The spectral stack.
    hint_ra : `float` or `None`
        The solved-stack right ascension in decimal degrees, if any.
    hint_dec : `float` or `None`
        The solved-stack declination in decimal degrees, if any.

    Returns
    -------
    center : `tuple` [`float`, `float`] or `None`
        The `(ra, dec)` in decimal degrees, or `None` when neither source
        has a usable position.
    """
    if hint_ra is not None and hint_dec is not None:
        return float(hint_ra), float(hint_dec)
    from astrometricslib._internal.drivers.fits_access import read_header

    try:
        header = read_header(stack_path)
        return float(header["RA"]), float(header["DEC"])
    except OSError, KeyError, TypeError, ValueError:
        return None


def _within_field(star: ReferenceStar, field_center: tuple[float, float] | None) -> bool:
    """Tell whether a star lies inside the frame's part of the sky.

    Parameters
    ----------
    star : `ReferenceStar`
        The star to test.
    field_center : `tuple` [`float`, `float`] or `None`
        The frame centre `(ra, dec)` in decimal degrees. `None` means the
        centre is unknown, so no star is ruled out.

    Returns
    -------
    is_inside : `bool`
        `True` when the star is within the field radius of the centre, or
        no centre is known (`REGISTRATION_REFERENCE_FIELD_RADIUS_DEG`).
    """
    if field_center is None:
        return True
    ra_star = np.radians(star.right_ascension)
    dec_star = np.radians(star.declination)
    ra_center, dec_center = np.radians(field_center[0]), np.radians(field_center[1])
    cosine_separation = np.sin(dec_star) * np.sin(dec_center) + np.cos(dec_star) * np.cos(
        dec_center
    ) * np.cos(ra_star - ra_center)
    separation_deg = float(np.degrees(np.arccos(np.clip(cosine_separation, -1.0, 1.0))))
    return separation_deg <= resolve(REGISTRATION_REFERENCE_FIELD_RADIUS_DEG).value


# Ids that mark a detection nobody has named: the blind detector's
# "Star_<n>" and a position-only "FIELD_<ra>_<dec>" entry. Neither is a
# known star, so neither can be the target's own star.
_ANONYMOUS_ID_PREFIXES = ("Star_", "FIELD_")


def _can_be_the_target_star(star: ReferenceStar) -> bool:
    """Tell whether a star can be the target's own star.

    Parameters
    ----------
    star : `ReferenceStar`
        The star to test.

    Returns
    -------
    is_candidate : `bool`
        `True` for a star with a catalog-style id (not a placeholder or a
        position-only id).
    """
    star_id = str(star.star_id or "")
    return bool(star_id) and not star_id.startswith(_ANONYMOUS_ID_PREFIXES)


def _target_star_ids(
    target: Target, stars: list[ReferenceStar], center: tuple[float | None, float | None]
) -> list[str]:
    """Find the id of the stack's own target star.

    The target star keeps its place on the list and its spectrum even when it
    is faint (see `place_zero_orders` and `SpectroscopyPipeline.process`). It
    is the named star (see `_can_be_the_target_star`) nearest the target's
    catalog position, and only when it lies within
    `MAXIMUM_TARGET_DISTANCE_ARCSEC` of it (the limit photometry uses for the
    same star).

    Parameters
    ----------
    target : `Target`
        The target of the stack.
    stars : `list` [`ReferenceStar`]
        The stars of the direct image.
    center : `tuple`
        The target's catalog right ascension and declination in degrees (an
        entry is `None` when the record has none).

    Returns
    -------
    star_ids : `list` [`str`]
        The target star's id, or an empty list when no star qualifies.
    """
    if center[0] is None or center[1] is None:
        return []
    nearest: tuple[float, str] | None = None
    for star in stars:
        if not _can_be_the_target_star(star):
            continue
        distance = separation_arcsec(
            (star.right_ascension, star.declination), (float(center[0]), float(center[1]))
        )
        if nearest is None or distance < nearest[0]:
            nearest = (distance, star.star_id)
    if nearest is None or nearest[0] > resolve(MAXIMUM_TARGET_DISTANCE_ARCSEC).value:
        return []
    return [nearest[1]]


def _reference_stars(
    target: Target,
    catalog_access: Any,
    detections: Any,
    field_center: tuple[float, float] | None,
    target_center: tuple[float | None, float | None],
) -> list[ReferenceStar]:
    """Collect the direct stack's stars that spectral dots are named by.

    Each star the stack's detection table lists is joined with the library's
    short record of it (its measured sky position, name and catalog
    magnitude). Only stars within `REGISTRATION_REFERENCE_FIELD_RADIUS_DEG`
    of the frame center and not fainter than `REFERENCE_FAINT_LIMIT_G` are
    kept, and the target's own star is kept at any brightness. A star the
    library has no position for is left out.

    Parameters
    ----------
    target : `Target`
        The target running spectroscopy.
    catalog_access : `Any`
        Provides `list_star_summaries`.
    detections : `astropy.table.QTable`
        The stack's ``detections`` table (``star_id``, ``xcentroid`` and
        ``ycentroid``).
    field_center : `tuple` [`float`, `float`] or `None`
        The frame centre in decimal degrees, or `None` when unknown.
    target_center : `tuple`
        The target's catalog position in degrees.

    Returns
    -------
    stars : `list` [`ReferenceStar`]
        The reference stars, brightest first (a star with no magnitude comes
        last, as the placement step reads it), each id once.
    """
    summaries = {summary.id: summary for summary in catalog_access.list_star_summaries(target_id=target.id)}
    faint_limit = resolve(REFERENCE_FAINT_LIMIT_G).value
    stars: dict[str, ReferenceStar] = {}
    for star_id, x, y in zip(
        detections["star_id"], detections["xcentroid"].value, detections["ycentroid"].value, strict=True
    ):
        summary = summaries.get(str(star_id))
        if (
            summary is None
            or summary.right_ascension is None
            or summary.declination is None
            or str(star_id).startswith("Star_")
        ):
            continue
        stars[str(star_id)] = ReferenceStar(
            star_id=str(star_id),
            name=summary.name,
            right_ascension=float(summary.right_ascension),
            declination=float(summary.declination),
            magnitude=None if summary.magnitude is None else float(summary.magnitude),
            x=float(x),
            y=float(y),
        )
    target_ids = set(_target_star_ids(target, list(stars.values()), target_center))
    kept = [
        star
        for star in stars.values()
        if star.star_id in target_ids
        or (_within_field(star, field_center) and (star.magnitude is None or star.magnitude <= faint_limit))
    ]
    kept.sort(key=lambda star: math.inf if star.magnitude is None else star.magnitude)
    logger.info(
        "[%s] %s reference stars from the stack's %s detections (magnitude %.1f or brighter).",
        target.id,
        len(kept),
        len(stars),
        faint_limit,
    )
    return kept


def _add_target_placement(
    placements: list[SpectralPlacement],
    target: Target,
    target_center: tuple[float | None, float | None],
    target_star_ids: list[str],
    sky_map: Any | None,
    image_shape: tuple[int, int],
) -> None:
    """Add the place of the stack's target when no dot is already there.

    The target's catalog position goes through the spectral image's sky map.
    When a dot is already within the resolved-pair separation of that place,
    the target is that dot and nothing is added. Otherwise a ``"target"`` dot
    is put at the front of the list, named by the target's own star when it
    has one, and else by the target's id. Whether the dot is an extended
    object is not decided here: its measured trail width decides (see
    `extended_trail`).

    Parameters
    ----------
    placements : `list` [`SpectralPlacement`]
        The run's dots. Added to in place.
    target : `Target`
        The target of the stack.
    target_center : `tuple`
        The target's catalog position in degrees (entries are `None` when
        the record has none).
    target_star_ids : `list` [`str`]
        The id of the target's own star, or an empty list.
    sky_map : `astropy.wcs.WCS` or `None`
        The spectral image's sky map. Nothing is added without one.
    image_shape : `tuple` [`int`, `int`]
        The spectral image's height and width.
    """
    from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
        _RESOLVED_PAIR_MINIMUM_SEPARATION_PX,
    )

    if sky_map is None or target_center[0] is None or target_center[1] is None:
        return
    x, y = sky_map.all_world2pix(float(target_center[0]), float(target_center[1]), 0)
    height, width = image_shape
    if not (np.isfinite(x) and np.isfinite(y) and 0 <= x < width and 0 <= y < height):
        return
    minimum_separation = float(resolve(_RESOLVED_PAIR_MINIMUM_SEPARATION_PX).value)
    if any(np.hypot(placement.x - x, placement.y - y) < minimum_separation for placement in placements):
        return
    star_id = target_star_ids[0] if target_star_ids else target.id.replace(" ", "_")
    placements.insert(
        0,
        SpectralPlacement(
            star_id=star_id,
            x=float(x),
            y=float(y),
            position_source=TARGET_SOURCE,
            right_ascension=float(target_center[0]),
            declination=float(target_center[1]),
        ),
    )


def _star_records_of(
    placements: list[SpectralPlacement],
    target: Target,
    catalog_access: Any,
    job_id: str,
    local_catalog_folder: str | None = None,
) -> dict[str, StellarObject]:
    """Read the library's records of the named dots.

    A dot also gets its brightness from the record's photometry (its mean
    flux), which the neighbor check prefers to the zero-order flux. The
    target's dot, when no library star stands for it, gets a new record named
    by the target; its catalog values carry the target's SIMBAD object types
    (a label only: nothing in the analysis reads it). A record that has only
    a position id gets its name, catalog type and magnitude from the local
    catalogs first (no network call), keeping its id.

    Parameters
    ----------
    placements : `list` [`SpectralPlacement`]
        The run's dots. Their ``brightness`` is set where the record has a
        mean flux.
    target : `Target`
        The target of the stack.
    catalog_access : `Any`
        Provides `get_by_ids`.
    job_id : `str`
        The job, named on a new record's catalog values.
    local_catalog_folder : `str`, optional
        The folder of the local catalogs (tests); the app's folder when
        omitted.

    Returns
    -------
    records : `dict` [`str`, `StellarObject`]
        The records by star id.
    """
    named = [placement for placement in placements if not is_unnamed_placement(placement)]
    records = {
        star.id: star
        for star in (
            catalog_access.get_by_ids("stellar_catalog", [p.star_id for p in named]) if named else []
        )
    }
    # A star the library knows only by position (``FIELD_J...``) is named
    # from the local catalogs now, with no network call, so its catalog type
    # and colour are known before the analysis reads them. The id is kept: the
    # dot, the stored detections and the saved row still use it, and the save
    # step names the star afterward.
    name_position_only_stars_locally(list(records.values()), folder=local_catalog_folder, keep_ids=True)
    for placement in named:
        record = records.get(placement.star_id)
        if record is None and placement.position_source == TARGET_SOURCE:
            records[placement.star_id] = _target_record(placement, target, job_id)
        elif record is not None and record.photometry is not None:
            mean_flux = record.photometry.mean_flux
            if mean_flux is not None:
                placement.brightness = float(mean_flux.value)
    return records


def _target_record(placement: SpectralPlacement, target: Target, job_id: str) -> StellarObject:
    """Make the star record of a target that no library star stands for.

    Parameters
    ----------
    placement : `SpectralPlacement`
        The target's dot, with the target's catalog position.
    target : `Target`
        The target.
    job_id : `str`
        The job, named on the catalog values.

    Returns
    -------
    star : `StellarObject`
        A record named by the target. When the target has a SIMBAD object
        type, the catalog values hold it as ``object_types``. Nothing in the
        analysis reads it.
    """
    star = StellarObject(id=placement.star_id, name=target.name or target.id)
    object_type = catalog_object_type(target)
    if object_type is not None and placement.right_ascension is not None:
        star.catalog = CatalogValues(
            source="SIMBAD",
            job_id=job_id,
            sky=SkyCoord(placement.right_ascension * u.deg, placement.declination * u.deg, frame="icrs"),
            object_types=[object_type],
        )
    return star


# What a library read or write of the equipment correction may raise. It never
# stops a spectroscopy run: the stored response stays in use and it goes on.
_EQUIPMENT_ERRORS = (OSError, sqlite3.Error, StorageError, ProcessingError, ValueError, KeyError, TypeError)


def _equipment_setup(spectroscopy: Any, target: Any, path: str | None) -> EquipmentSetup | None:
    """Name the equipment of the run: its camera, grating and focal length.

    The grating and the focal length are the ones the stack records (its
    filter and its observatory configuration), so a spectrum is judged with
    the equipment that made it.

    Parameters
    ----------
    spectroscopy : `SpectroscopyPipeline`
        The run's pipeline.
    target : `Target`
        The target.
    path : `str` or `None`
        The stack the run reads.

    Returns
    -------
    setup : `EquipmentSetup` or `None`
        The setup, or `None` when the pipeline has no camera.
    """
    camera = getattr(spectroscopy.config, "camera", None)
    if camera is None:
        return None
    stack = stack_entry_for_path(target, path)
    equipment = None if stack is None else stack_equipment(stack)
    return EquipmentSetup(
        camera_name=camera.name,
        grating="" if stack is None else str(stack.filter or ""),
        focal_length_mm=None if equipment is None else equipment.focal_length_mm,
    )


def _choose_equipment_response(spectroscopy: Any, catalog_access: Any, setup: EquipmentSetup | None) -> bool:
    """Pick the instrument response of the run, rebuilding the shape when due.

    The fixed equipment shape of the setup is read from the library, and
    built again first when the setup has none, has changed or has about 20%
    more typed spectra (see `pre_processing.equipment_rebuild`). The setup's
    detection limits are measured again on the same triggers. The choice
    replaces the pipeline's response and detection limits. A failure leaves
    the stored JSON response and the standard limits in use.

    Parameters
    ----------
    spectroscopy : `SpectroscopyPipeline`
        The run's pipeline, before any star is read.
    catalog_access : `Any`
        The library access of the run.
    setup : `EquipmentSetup` or `None`
        The run's camera, grating and focal length, or `None` for none.

    Returns
    -------
    chosen : `bool`
        `False` when the library's correction could not be read or built.
    """
    if setup is None:
        return True
    try:
        choice = prepare_equipment_response(
            store_for_catalog_access(catalog_access),
            setup,
            spectroscopy.instrument_response,
            spectroscopy.line_spread_profile,
        )
    except _EQUIPMENT_ERRORS:
        logger.warning(
            "The equipment correction could not be chosen; the stored response is used.", exc_info=True
        )
        return False
    spectroscopy.instrument_response = choice.response
    spectroscopy.detection_limits = choice.detection_limits
    spectroscopy.last_run_equipment_rejection_reasons.extend(choice.rejections)
    for level, text in choice.notices:
        getattr(logger, level)(text)
        spectroscopy.last_run_notices.append((level, text))
    if choice.response is not None:
        logger.info(
            "Instrument response: %s.",
            "stored JSON response"
            if choice.response.version is None
            else f"library version {choice.response.version}",
        )
    return True


def _store_a_star_checks(spectroscopy: Any, catalog_access: Any, setup: EquipmentSetup | None) -> None:
    """Store the run's A-star checks and say when recent ones drift together.

    Parameters
    ----------
    spectroscopy : `SpectroscopyPipeline`
        The finished run's pipeline.
    catalog_access : `Any`
        The library access of the run.
    setup : `EquipmentSetup` or `None`
        The run's camera, grating and focal length, or `None` for none.
    """
    checks = getattr(spectroscopy, "last_run_a_star_checks", None)
    store = store_for_catalog_access(catalog_access)
    if not checks or store is None or setup is None:
        return
    setup_key = setup_key_for(setup)
    try:
        store.record_a_star_checks(setup_key, checks)
        drift = a_star_drift_with_reason(store.recent_a_star_checks(setup_key, 64))
    except _EQUIPMENT_ERRORS:
        logger.warning("The A-star checks could not be stored.", exc_info=True)
        return
    if drift is not None:
        text = f"Equipment correction may have drifted: {drift[0]}."
        logger.warning(text)
        spectroscopy.last_run_notices.append(("warning", text))
        spectroscopy.last_run_a_star_drift_reason = drift[1]


class SpectroscopyPipelineAdapter(AnalysisPipeline):
    """Adapts `SpectroscopyPipeline` to the shared `AnalysisPipeline`."""

    @property
    def pipeline_name(self) -> str:
        """See `AnalysisPipeline.pipeline_name`.

        Returns
        -------
        pipeline_name : `str`
            Always ``"spectroscopy"``.
        """
        return "spectroscopy"

    def process_input(self, request: PipelineRequest) -> Result:
        """Read the solution and the detections the stars are named with.

        The solution is the one of `resolve_spectral_stack_solution`, and the
        detections are the ones astrometry saved for the same stack (the one
        stack the stage runner checks, see `tasks.missing_astrometry_reason`).
        As photometry does, the adapter refuses when it has none: the stage
        runner skips the stage first with the same reason.

        Returns
        -------
        result : `Result`
            Always `has_work=True`, with the solution and the detections in
            the payload.

        Raises
        ------
        ProcessingError
            If the image is no stack of the target, if there is no plate
            solution, or if its stack has no detections.
        """
        # Each spectrum is saved with the stack it came from, so an image that
        # is no stack of the target is refused before any work (the stage
        # runner skips it first with the same reason).
        if stack_entry_for_path(request.target, request.path) is None:
            raise ProcessingError(
                "needs a stack of the target: the spectrum image must be a stack of the target, "
                f"and {request.path!r} is not one; stack the target's spectroscopy frames with "
                "processing.stacking.run(target, frames) first, then run spectroscopy on that stack"
            )
        solution = resolve_spectral_stack_solution(request.target, request.path)
        if solution is None:
            raise ProcessingError(
                "needs astrometry: no imaging stack of the same camera and optic has a plate solution, "
                "and the spectral image has none of its own; "
                "run processing.astrometry.run(target, stack) first"
            )
        stack = stack_entry_for_path(request.target, solution.stack_path)
        detections = None if stack is None else stack.detections
        if detections is None or len(detections) == 0:
            raise ProcessingError(
                "needs astrometry on the current stack: the stack's detected stars are missing; "
                "run processing.astrometry.run(target, stack) first"
            )
        return Result(payload={"solution": solution, "detections": detections})

    def run(self, request: PipelineRequest, result: Result) -> Result:
        """Place stars, register against any known field, and extract spectra.

        Returns
        -------
        result : `Result`
            Carries the `AnalysisContext`, the stars with their spectra, and
            the `SpectroscopyPipeline` instance `validate_output` reads its
            saturation fractions and run records from.
        """
        from astrometricslib._internal.drivers.image import AstrometricsImage
        from astrometricslib.pipelines.shared.analysis_context import AnalysisContext
        from astrometricslib.pipelines.spectroscopy.pipeline import (
            SpectroscopyPipeline,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
            set_sky_positions_of_unnamed_detections,
        )
        from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
            find_zero_order_seeds,
            place_zero_orders,
            solution_rotated_onto_spectral_image,
        )

        target = request.target
        catalog_access = request.catalog_access

        # The plate solution the stars are named with: the solved imaging
        # stack's of the same camera and optic, else the spectral stack's
        # own (see `resolve_spectral_stack_solution`), and the detections of
        # that stack. `process_input` has read both.
        solution = result.payload["solution"]
        detections = result.payload["detections"]
        own_solution = solution if solution is not None and not solution.borrowed else None

        # The stack's own FITS position is only the mount's report and can be
        # far off (see `resolve_solved_stack_center_hint`), so prefer the
        # centre of this target's plate-solved stack when there is one, or of
        # the spectral stack's own solution.
        if own_solution is not None:
            hint_ra, hint_dec = _own_solution_center_hint(own_solution)
        else:
            hint_ra, hint_dec = resolve_solved_stack_center_hint(target, request.path)
        # The stack's own camera decides the spectroscopy settings, never
        # the default observatory configuration (that is only used when the
        # stack names no camera).
        from astrometricslib.pipelines.shared.analysis_configuration import analyzed_camera_name

        spectroscopy = SpectroscopyPipeline(
            drivers=request.options.get("drivers"),
            camera_name=analyzed_camera_name(request.path, target),
        )
        # Name the stack and job this run reads, so each spectrum is stored
        # for the star, the stack and the job. `process_input` has refused a
        # path that is no stack of the target.
        job_id = str(request.options.get("job_id") or "")
        spectroscopy.spectrum_source = spectrum_source_for_path(target, request.path, job_id)
        # The fixed equipment shape is chosen (and rebuilt when due) before any
        # star is read; the worker pool below then carries it to the workers.
        equipment_setup = _equipment_setup(spectroscopy, target, request.path)
        equipment_chosen = _choose_equipment_response(spectroscopy, catalog_access, equipment_setup)
        # The worker processes that read and analyze the stars start now, so
        # they are ready when the placement below (single-process work)
        # ends; they are stopped when the stars are done.
        spectroscopy.start_worker_pool()
        try:
            # No star finder runs on a spectral stack: a finder judges a dot by
            # its shape, and a zero order is often saturated and flat-topped.
            # The bright dots are only seeds, which measure the offset between
            # the direct image's sky map and this stack. The stars themselves
            # are placed below, from the direct image's detections.
            image = AstrometricsImage(request.path)
            seeds = find_zero_order_seeds(image, spectroscopy.config)

            # Unless astrometry solved the spectral stack itself (handled
            # first below), it has no WCS of its own (see the module
            # docstring on spectral_star_registration), so these stars
            # would otherwise stay permanently unidentified. If a
            # plate-solved star field is available (from an earlier astrometry
            # run), register the two point sets purely by their geometry and
            # carry each matched star's real identity over -- automatically,
            # whenever a reference field is available, no caller opt-in needed.
            # Registration sets only the id of a dot, and works on the seeds
            # that placement uses next.
            field_center = _field_center_for_registration(request.path, hint_ra, hint_dec)
            target_center = resolve_target_center_hint(target)
            spectral_image_wcs = None
            reference_stars = _reference_stars(
                target, catalog_access, detections, field_center, target_center
            )
            if reference_stars and own_solution is not None:
                from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
                    identify_spectral_stars_via_solution,
                )

                # The spectral stack's own solution fits its pixels as it is,
                # so no shift is measured.
                identify_spectral_stars_via_solution(
                    seeds,
                    reference_stars,
                    own_solution.wcs,
                    solution_fits_this_image=True,
                )
                spectral_image_wcs = own_solution.wcs
            elif reference_stars:
                from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
                    identify_spectral_stars_via_registered_sky_map,
                    identify_spectral_stars_via_solution,
                    solution_shifted_onto_spectral_image,
                )

                # Prefer the plate solution of the target's solved standard
                # stack: it places every star by sky position. Stacking may
                # have turned that stack so north is near the top;
                # `resolve_solved_stack_wcs` turns the solution back, because
                # the spectral stack is never turned. The solution is then
                # shifted onto the spectral stack by the shift most star pairs
                # vote for. When the vote has no clear winner, or the grating
                # turned the field a little, a rotation fit is used instead.
                # The last fallback, for a target with no solved stack or whose
                # stars fit neither, matches the stars' pixel positions in the
                # direct stack by geometry and fits a sky map from those stars.
                reference_wcs = resolve_solved_stack_wcs(target, request.path)
                matched_from_solution = (
                    identify_spectral_stars_via_solution(seeds, reference_stars, reference_wcs)
                    if reference_wcs is not None
                    else None
                )
                if matched_from_solution:
                    spectral_image_wcs = solution_shifted_onto_spectral_image(
                        seeds, reference_stars, reference_wcs
                    )
                    # No single shift fits when the grating also turned a
                    # little from the direct image's angle, or when the shift
                    # vote has no clear winner.
                    if spectral_image_wcs is None:
                        spectral_image_wcs = solution_rotated_onto_spectral_image(
                            seeds, reference_stars, reference_wcs
                        )
                else:
                    _, spectral_image_wcs = identify_spectral_stars_via_registered_sky_map(
                        seeds, reference_stars
                    )

            # Place every star of the direct image through the sky map, center
            # each on its zero order, and keep the ones that are there. Seeds
            # that matched no star stay as unnamed dots. Without a sky map only
            # the seeds (and the central target) remain. The trail of a tilted
            # grating must be read along its tilt: the quick trail check of the
            # placement reads the configured angle, so the angle is measured
            # from the bright dots first. The extraction keeps that angle and
            # measures again only when the dots gave none. A second pass over
            # every placed star, with its fainter and more crowded stars,
            # drifted by 0.13 degree on Alcor and lost faint stars. The target
            # star is never removed by that check.
            dots_gave_angle = bool(seeds) and spectroscopy.resolve_global_dispersion_angle(image, seeds)
            target_star_ids = _target_star_ids(target, reference_stars, target_center)
            placements = place_zero_orders(
                image,
                spectroscopy.config,
                seeds,
                reference_stars,
                spectral_image_wcs,
                target_star_ids=target_star_ids,
            )
            # The target's own place is added when no dot is there: a nebula
            # has no zero-order dot to place.
            _add_target_placement(
                placements, target, target_center, target_star_ids, spectral_image_wcs, image.data.shape[-2:]
            )
            # A sky position lets a strong spectrum with no catalog name be
            # stored under a position-based id. Without a map none can be.
            if spectral_image_wcs is not None:
                set_sky_positions_of_unnamed_detections(placements, spectral_image_wcs)

            stars = _star_records_of(placements, target, catalog_access, job_id)
            limit = spectrum_star_limit(request.options)
            extracted_stars = spectroscopy.process(
                image,
                placements,
                stars=stars,
                limit=limit,
                target_star_ids=target_star_ids,
                # The same sky map named and placed the stars. The refraction
                # correction reads it too, since the stack's header has none.
                sky_map=spectral_image_wcs,
                auto_detect_angle=not dots_gave_angle,
            )
        finally:
            spectroscopy.close_worker_pool()
        _store_a_star_checks(spectroscopy, catalog_access, equipment_setup)
        stellar_objects, star_id_breakdown, flagged_spectral_classifications = (
            record_and_flag_spectroscopy_stars(
                extracted_stars,
                records=spectroscopy.last_run_records,
                catalog_access=catalog_access,
                target_id=target.id,
                # A capped run must not remove other stars' records.
                remove_stale=limit is None,
            )
        )

        return Result(
            context=AnalysisContext(image=image, stellar_objects=stellar_objects),
            stellar_objects=stellar_objects,
            payload={
                "equipment_correction_failed": not equipment_chosen,
                "star_id_breakdown": star_id_breakdown,
                "spectroscopy": spectroscopy,
                "flagged_spectral_classifications": flagged_spectral_classifications,
            },
        )

    def validate_output(self, request: PipelineRequest, result: Result) -> SpectroscopyQualitySummary:
        """Build the quality summary, flagging any significant saturation.

        Returns
        -------
        summary : `SpectroscopyQualitySummary`
            Flagged when any processed star's zero-order image was
            significantly saturated.
        """
        from astrometricslib.pipelines.shared.quality.saturation import is_saturation_significant

        stellar_objects = result.stellar_objects
        records = result.payload["spectroscopy"].last_run_records
        star_id_breakdown = result.payload["star_id_breakdown"]
        spectroscopy = result.payload["spectroscopy"]

        zero_order_fractions = spectroscopy.last_run_zero_order_saturation_fractions
        max_zero_order_fraction = max(zero_order_fractions) if zero_order_fractions else None
        zero_order_flagged = (
            is_saturation_significant(max_zero_order_fraction)
            if max_zero_order_fraction is not None
            else False
        )
        spectra = [spectrum for star in stellar_objects for spectrum in star.spectra]
        dispersion_angles = [
            spectrum.extraction.dispersion_angle_deg
            for spectrum in spectra
            if spectrum.extraction.dispersion_angle_deg is not None
        ]
        all_trail_widths = [
            float(width)
            for spectrum in spectra
            for width in spectrum.data.meta.get(EXTRA_ARRAYS_KEY, {}).get("TRAIL_WIDTH", [])
            if width > 0.0  # 0.0 marks a per-position fixed-box fallback, not a real fit
        ]
        trail_width_profile_available = bool(all_trail_widths)
        median_trail_width_px = statistics.median(all_trail_widths) if trail_width_profile_available else None

        flagged_spectral_classifications = result.payload["flagged_spectral_classifications"]
        quality_rows = stage_quality_rows(records)
        wavelength_scale = summarize_wavelength_scale(quality_rows, stage_quality_labels(records))
        poor_match_count = sum(
            1 for concern in flagged_spectral_classifications if "poor_match" in concern["reason"]
        )
        ambiguous_count = sum(
            1 for concern in flagged_spectral_classifications if "ambiguous" in concern["reason"]
        )

        gaia_rows = gaia_xp_rows(records)
        summary = SpectroscopyQualitySummary(
            target_id=request.target.id,
            spectroscopy_metrics=SpectroscopyPipelineQualityMetrics(
                zero_order_saturated_pixel_fraction=max_zero_order_fraction,
                zero_order_saturation_flagged=zero_order_flagged,
                dispersion_angle_deg=dispersion_angles[0] if dispersion_angles else None,
                trail_width_profile_available=trail_width_profile_available,
                median_trail_width_px=median_trail_width_px,
                catalog_matched_star_count=star_id_breakdown.catalog_matched,
                position_only_star_count=star_id_breakdown.position_only,
                # Unidentified stars left out before extraction would have been
                # dropped at save, so they are counted here as before.
                unresolved_star_count=star_id_breakdown.unresolved
                + spectroscopy.last_run_skipped_unidentified_count,
                skipped_no_trail_star_count=spectroscopy.last_run_skipped_no_trail_count,
                skipped_unidentified_star_count=spectroscopy.last_run_skipped_unidentified_count,
                below_feature_limit_star_count=spectroscopy.last_run_below_feature_limit_count,
                gaia_xp_download_failed_star_count=spectroscopy.last_run_gaia_xp_download_failed_count,
                reddening_lookup_failed_star_count=spectroscopy.last_run_reddening_lookup_failed_count,
                equipment_a_star_drift_reason=spectroscopy.last_run_a_star_drift_reason,
                equipment_rejection_reasons=list(spectroscopy.last_run_equipment_rejection_reasons),
                poor_match_classification_count=poor_match_count,
                ambiguous_classification_count=ambiguous_count,
                stage_quality_summary=summarize_stage_quality(quality_rows) or None,
                gaia_xp_summary=summarize_gaia_xp(gaia_rows),
                wavelength_scale_summary=wavelength_scale,
            ),
        )
        gates = [
            *spectroscopy_run_gates(
                spectrum_facts(records),
                zero_order_fractions,
                flagged_spectral_classifications,
                wavelength_scale,
            ),
            gaia_xp_gate(gaia_rows),
        ]
        for gate in gates:
            summary.record_gate(gate)

        # The same numbers, roll-ups and gates, stored as measurements next
        # to the summary. The context is None when the caller gave no time;
        # then nothing is stored (a warning says so). A storage failure is
        # logged inside and never fails the run.
        measurement_context = PipelineRunContext.from_options(
            request.target.id, self.pipeline_name, SPECTROSCOPY_PIPELINE_VERSION, request.options
        )
        if measurement_context is not None:
            record_spectroscopy_quality(summary.spectroscopy_metrics, gates, measurement_context)

        from astrometricslib.pipelines.shared.applied_camera_profile import record_camera_profile

        record_camera_profile(summary, spectroscopy.config.camera.name, measurement_context)
        if result.payload.get("equipment_correction_failed"):
            summary.resolved_parameters[RERUN_REASON_KEY] = "the equipment correction could not be read"
        return summary

    def to_result_dict(
        self, request: PipelineRequest, result: Result, summary: SpectroscopyQualitySummary
    ) -> dict[str, Any]:
        """Build the result dict spectroscopy's callers expect back.

        Returns
        -------
        result_dict : `dict`
            Has ``"context"`` and ``"stellar_objects"``.
        """
        return {"context": result.context, "stellar_objects": result.stellar_objects}


def spectrum_source_for_path(target: Target, path: str | None, job_id: str) -> SpectrumSource | None:
    """Name the stack and job that a spectral run's spectra belong to.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str` or `None`
        The stacked image the run reads.
    job_id : `str`
        The job that makes the spectra.

    Returns
    -------
    source : `SpectrumSource` or `None`
        The target, setup, filter and job of the stack, or `None` when the
        path is no stack of the target. Nothing is guessed: a stack with no
        setup or filter leaves that name empty.
    """
    stack = stack_entry_for_path(target, path)
    if stack is None:
        return None
    return SpectrumSource(
        target_id=target.id,
        configuration_id=stack.configuration_id or "",
        filter=str(stack.filter or ""),
        job_id=job_id,
    )


def run_spectroscopy_analysis(
    target: Target,
    frames: Any,  # unused; spectroscopy always reads `path`
    filter_type: Any,  # unused; spectroscopy has no filter concept
    catalog_access: Any,
    path: str | None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Detect stars in a spectral image and extract each one's spectrum.

    A thin wrapper kept at this name and signature for
    `dispatch.PIPELINE_RUNNERS` -- the actual work is
    `SpectroscopyPipelineAdapter`, run through the shared
    input/main/output processing cycle in `run_pipeline`.

    Parameters
    ----------
    target : `Target`
        The target this image belongs to. Its `spectroscopy_quality_summary`
        is set by this call.
    frames : `Any`
        Unused. Present so every pipeline runner shares one call signature.
    filter_type : `Any`
        Unused. Present so every pipeline runner shares one call signature.
    catalog_access : `Any`
        Reads any existing catalog-identified stars for this target, for
        spectral-to-astrometric registration, and saves the stars this
        run found.
    path : `str`
        The spectral FITS image to analyze.
    **kwargs
        Run options. ``drivers`` (a `Drivers`) chooses the plate solver and
        SIMBAD driver the star identification uses; any left out is the
        built-in one.

    Returns
    -------
    result : `dict`
        Has ``"context"`` (the `AnalysisContext` the star-detection pass
        built) and ``"stellar_objects"``.
    """
    from astrometricslib.pipelines.shared.provenance_recording import note_stacked_image_upstream

    solved_stack = stack_entry_for_path(target, path)
    note_stacked_image_upstream(
        kwargs,
        target.id,
        solved_stack.stacked_image if solved_stack is not None else newest_stack_path(target, spectral=True),
        "input_image",
    )

    request = PipelineRequest(
        target=target,
        catalog_access=catalog_access,
        frames=frames,
        filter_type=filter_type,
        path=path,
        options=kwargs,
    )
    return run_pipeline(SpectroscopyPipelineAdapter(), request)
