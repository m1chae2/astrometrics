"""Extracts a light spectrum for each star found in a spectral image.

Astrometry is the core layer: spectroscopy reads a plate solution and the
stars astrometry named, and never starts an astrometry run. The solution is,
in order, the one of the target's solved imaging stack of the same camera and
optic (turned back when stacking turned that stack north-up, then shifted or
rotated onto the spectral stack), else the spectral stack's own when an
astrometry run has solved it (see `resolve_spectral_stack_solution`). The
stars are the identification of that same stack (`read_stack_identification`),
the stars photometry names, with the catalog-only stars and a brightness cut
(`REFERENCE_FAINT_LIMIT_G`). The target's saved stars supply the stars
outside the identification's footprint, the target's own star, and the saved
stars that have a spectrum and that the identification does not list. The
stage runner skips spectroscopy when the solution or the identification is
missing or out of date (`tasks.missing_astrometry_reason`), and the adapter
refuses inside, as photometry does.

Without either, the stage is skipped and no star is named from the mount's
reported position. The adapter runs no star finder on the spectral stack.
It finds the bright dots (seeds) only to line the stack up with the
solution, then places each catalog star of the direct image at its zero order
(see `zero_order_placement`). Then it runs
`SpectroscopyPipeline` to pull a spectrum out of each one, records the
result as a `SpectroscopyQualitySummary`, and saves the stars.
"""

import logging
import statistics
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.library_tables import StackReference
from astrometricslib.foundation.errors import ProcessingError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.quality.quality_summary import (
    SPECTROSCOPY_PIPELINE_VERSION,
    SpectroscopyPipelineQualityMetrics,
    SpectroscopyQualitySummary,
)
from astrometricslib.models.target import Target
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.processing.stack_identification import (
    CATALOG_ONLY_LIMIT,
    read_stack_identification,
)
from astrometricslib.pipelines.photometry.processing.target_amplitude import MAXIMUM_TARGET_DISTANCE_ARCSEC
from astrometricslib.pipelines.pipeline_base import (
    AnalysisPipeline,
    PipelineRequest,
    Result,
    run_pipeline,
)
from astrometricslib.pipelines.shared.catalog_star_identity import gaia_dr3_source_id_of
from astrometricslib.pipelines.shared.identified_reference_stars import (
    reference_stars_from_identification,
    remove_repeated_stars,
)
from astrometricslib.pipelines.shared.provenance_recording import stamp_generated_by_job_id
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.simbad_object_types import separation_arcsec
from astrometricslib.pipelines.shared.stack_entries import (
    newest_stack_path,
    stack_entry_for_path,
)
from astrometricslib.pipelines.shared.target_center_hint import (
    SpectralStackSolution,
    resolve_known_target,
    resolve_solved_stack_center_hint,
    resolve_solved_stack_wcs,
    resolve_spectral_stack_solution,
    resolve_target_center_hint,
)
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
from astrometricslib.pipelines.spectroscopy.record_and_flag_spectroscopy_stars import (
    record_and_flag_spectroscopy_stars,
)
from astrometricslib.utilities.stack_labels import read_stack_wcs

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

# The faintest star, as a Gaia G magnitude, that is listed from the stack's
# identification as a reference star. The identification holds 6,000 to 35,000
# stars, and each one listed is placed on the spectral image and its trail is
# estimated, so a limit is needed. It is set where the quick trail estimate
# (`estimate_trail_signal_to_noise`) stops reaching the save limit
# (`PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE`), plus a margin: a fainter star is
# dropped by the trail check, or has no usable spectrum. On M 27 the estimate
# of the stars from G 8 to G 13 falls by 0.187 dex a magnitude and crosses 15
# at G 13.95 (M 13 crosses at 14.58, M 57 at 13.21; partly measured).
# The faintest saved spectrum on the three stacks is G 14.80, 0.85 mag past
# the M 27 crossing, so the limit is that crossing plus 1.0 mag, 15.0. It
# stays far brighter than the identification's catalog-only limit (G 16.8 to
# 17.4 on the three stacks), so the catalog-only list is complete at the cut.
# The target's own star is kept at any brightness.
REFERENCE_FAINT_LIMIT_G = TunedParameter(
    name="spectroscopy.reference_faint_limit_g",
    default=15.0,
    unit="mag",
    description="The faintest Gaia G magnitude of a reference star listed from the stack's identification.",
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
    minimum_sample=1,  # a sample is a spectral stack with an identified stack of the same field
)

# A saved star counts as inside the identification's footprint when it lies
# at least this far from every edge of the identification's stack. Nearer to
# an edge the star finder has less sky around a star to detect it by, and the
# stack is trimmed to the part every frame shares, so a star there may be
# missing from the identification. Those stars come from the saved catalog
# stars too. The same 20 px that photometry keeps from a frame's edge for the
# stars outside its stack (`OUTSIDE_STAR_EDGE_MARGIN_PX`): the sky
# ring of an aperture needs 13 px on the reference setup, and 20 px leaves
# room for the map's error near the edge.
REFERENCE_FOOTPRINT_MARGIN_PX = TunedParameter(
    name="spectroscopy.reference_footprint_margin_px",
    default=20.0,
    unit="px",
    description="How far from the identification's stack edge a saved star must lie to count as inside it.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D61",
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


def _recover_extended_source_hint(
    astrometry: Any,
    context: Any,
    target: Target,
    spectral_stack_path: str,
    reference_stellar_objects: list,
    seeds: list,
    hint_ra: float | None,
    hint_dec: float | None,
) -> None:
    """Find where an extended target (a nebula, say) sits in a spectral stack.

    A spectral stack has no plate solution, so `AstrometryPipeline.process`
    cannot turn the target's catalog position into a pixel position, and
    without one no extended target is extracted (an old stored record for it
    then keeps a position from some earlier run). The target's solved
    standard stack has a plate solution, and star registration has just
    measured how far the two stacks are shifted apart (against the reference
    stars' sky positions run through that same solution, since the target's
    stored stars may come from stacks with other pixel frames). Shifting the
    solution by that amount gives one for the spectral stack, good to a few
    pixels (on M 57 the ring nebula fell about 6 pixels from where its zero
    order really is).

    Does nothing when the hint already exists, there is no matching solved
    stack, or the star fields are not related by a single shift.

    Parameters
    ----------
    astrometry : `AstrometryPipeline`
        The pipeline that built `context`; it looks the target up.
    context : `AnalysisContext`
        The spectral stack's context. Its `extended_source_hint` is filled in.
    target : `Target`
        The target being analyzed.
    spectral_stack_path : `str`
        Path of the spectral stack.
    reference_stellar_objects : `list` [`StellarObject`]
        The named stars the spectral field was just registered against.
    seeds : `list` [`StellarObject`]
        The bright dots of the spectral stack (see `find_zero_order_seeds`),
        which the shift is measured from.
    hint_ra : `float` or `None`
        The position hint's right ascension in decimal degrees.
    hint_dec : `float` or `None`
        The position hint's declination in decimal degrees.
    """
    if context.extended_source_hint is not None:
        return

    from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
        estimate_registration_offset,
        shift_wcs_to_frame,
    )

    reference_wcs = resolve_solved_stack_wcs(target, spectral_stack_path)
    if reference_wcs is None:
        return
    offset = estimate_registration_offset(seeds, reference_stellar_objects, reference_wcs)
    if offset is None:
        return
    spectral_wcs = shift_wcs_to_frame(reference_wcs, offset)
    context.extended_source_hint = astrometry.build_extended_source_hint(
        context.image, spectral_wcs, hint_ra, hint_dec, resolve_known_target(target)
    )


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


def _within_field(stellar_object: Any, field_center: tuple[float, float] | None) -> bool:
    """Tell whether a catalog star lies inside the frame's part of the sky.

    Parameters
    ----------
    stellar_object : `StellarObject`
        The star to test.
    field_center : `tuple` [`float`, `float`] or `None`
        The frame centre `(ra, dec)` in decimal degrees. `None` means the
        centre is unknown, so no star is ruled out.

    Returns
    -------
    is_inside : `bool`
        `False` for a star with no sky position when a centre is known,
        because it cannot be checked.
    """
    if field_center is None:
        return True
    if stellar_object.right_ascension is None or stellar_object.declination is None:
        return False
    ra_star = np.radians(float(stellar_object.right_ascension))
    dec_star = np.radians(float(stellar_object.declination))
    ra_center, dec_center = np.radians(field_center[0]), np.radians(field_center[1])
    cosine_separation = np.sin(dec_star) * np.sin(dec_center) + np.cos(dec_star) * np.cos(
        dec_center
    ) * np.cos(ra_star - ra_center)
    separation_deg = float(np.degrees(np.arccos(np.clip(cosine_separation, -1.0, 1.0))))
    return separation_deg <= resolve(REGISTRATION_REFERENCE_FIELD_RADIUS_DEG).value


# Ids that mark a detection nobody has named: the blind detector's
# "Star_<n>" and a position-only "FIELD_<ra>_<dec>" entry. Neither is a
# known star, so neither can be a reference to name others by.
_ANONYMOUS_ID_PREFIXES = ("Star_", "FIELD_")


def _can_be_a_reference_star(stellar_object: Any) -> bool:
    """Tell whether a catalog star can be used to name spectral detections.

    A star flagged as identified from a catalog can. So can a star that
    carries a real name and a sky position even when that flag is off:
    `* alf Per` (Mirfak) and `* gam Cas` (Navi) were stored unflagged, which
    left each target's own brightest star out of the reference set and let
    its detection go unnamed or take a companion's name. A detection that
    has neither a real name nor a sky position cannot be one.

    Parameters
    ----------
    stellar_object : `StellarObject`
        The catalog star to test.

    Returns
    -------
    can_be_reference : `bool`
        `True` when the star may be used as a reference.
    """
    if stellar_object.is_catalog_identified:
        return True
    star_id = str(stellar_object.id or "")
    has_position = stellar_object.right_ascension is not None and stellar_object.declination is not None
    return bool(star_id) and not star_id.startswith(_ANONYMOUS_ID_PREFIXES) and has_position


def _target_star_ids(
    target: Target, stellar_objects: list[Any], center: tuple[float | None, float | None]
) -> list[str]:
    """Find the id of the stack's own target star.

    The target star keeps its place on the list and its spectrum even when it
    is faint (see `place_zero_orders` and `SpectroscopyPipeline.process`). It
    is the named catalog star (see `_can_be_a_reference_star`) nearest the
    target's catalog position, and only when it lies within
    `MAXIMUM_TARGET_DISTANCE_ARCSEC` of it (the limit photometry uses for the
    same star).

    Parameters
    ----------
    target : `Target`
        The target of the stack.
    stellar_objects : `list`
        The stars placed on the spectral image.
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
    for star in stellar_objects:
        if not _can_be_a_reference_star(star) or star.right_ascension in (None, ""):
            continue
        if star.declination in (None, ""):
            continue
        distance = separation_arcsec(
            (float(star.right_ascension), float(star.declination)), (float(center[0]), float(center[1]))
        )
        if nearest is None or distance < nearest[0]:
            nearest = (distance, star.id)
    if nearest is None or nearest[0] > resolve(MAXIMUM_TARGET_DISTANCE_ARCSEC).value:
        return []
    return [nearest[1]]


def _named_star_ids(star_ids: list[str]) -> list[str]:
    """Keep the ids that are not anonymous detections.

    A position-only (``FIELD_J...``) or blind-detection (``Star_<n>``) row
    is never flagged as identified from a catalog (none of the 247,678
    position-only rows of the real library is), so it can never be a
    reference star (see `_can_be_a_reference_star`). Leaving such ids out
    before the full records are read saves reading about four rows in five.

    Parameters
    ----------
    star_ids : `list` [`str`]
        Star ids from a short listing.

    Returns
    -------
    named_ids : `list` [`str`]
        The ids that do not start with an anonymous prefix.
    """
    return [star_id for star_id in star_ids if not str(star_id).startswith(_ANONYMOUS_ID_PREFIXES)]


def _saved_stars_to_add(
    saved: list,
    target: Target,
    identification: Any,
    identification_stack_path: str,
    target_center: tuple[float | None, float | None],
) -> list:
    """Pick the saved catalog stars the identification does not cover.

    A saved star lying inside the identification's footprint (the stack's
    pixel bounds less `REFERENCE_FOOTPRINT_MARGIN_PX`) is covered by the
    identification: it is listed there, or it is fainter than the brightness
    cut. A saved star outside the footprint, or whose position cannot be
    placed on the stack, is kept. So is the saved star nearest the target's
    catalog position within `MAXIMUM_TARGET_DISTANCE_ARCSEC`, in the footprint
    or not: the target's own star, which Gaia may not list (it lacks the
    stars brighter than about G 3). A saved star that already has a spectrum
    and that the identification does not list at all (no identification star
    with its id, its Gaia number or its position, whatever the star's
    brightness) is kept too, even inside the footprint: the identification
    missed it, and dropping it would lose a spectrum the library holds. A
    star the identification lists but the brightness cut removes is not kept.

    Parameters
    ----------
    saved : `list` [`StellarObject`]
        The target's saved catalog stars.
    target : `Target`
        The target running spectroscopy.
    identification : `StackIdentification`
        The stack's identification, which gives the stack's size.
    identification_stack_path : `str`
        The stack the identification belongs to.
    target_center : `tuple` [`float` or `None`, `float` or `None`]
        The target's catalog right ascension and declination in degrees.

    Returns
    -------
    stars : `list` [`StellarObject`]
        The saved stars to add to the reference list.
    """
    positioned = [star for star in saved if star.right_ascension is not None and star.declination is not None]
    wcs = read_stack_wcs(identification_stack_path)
    keep = positioned
    if wcs is not None and positioned:
        margin = float(resolve(REFERENCE_FOOTPRINT_MARGIN_PX).value)
        pixel_x, pixel_y = wcs.all_world2pix(
            [float(star.right_ascension) for star in positioned],
            [float(star.declination) for star in positioned],
            0,
        )
        inside = (
            (pixel_x >= margin)
            & (pixel_x <= identification.width - 1 - margin)
            & (pixel_y >= margin)
            & (pixel_y <= identification.height - 1 - margin)
        )
        keep = [star for star, is_inside in zip(positioned, inside, strict=True) if not is_inside]
    target_star_ids = set(_target_star_ids(target, positioned, target_center))
    kept_ids = {star.id for star in keep}
    spectrum_ids = {star.id for star in _spectrum_stars_missing_from(positioned, identification)}
    extra_ids = target_star_ids | spectrum_ids
    return keep + [star for star in positioned if star.id in extra_ids and star.id not in kept_ids]


def _spectrum_stars_missing_from(stars: list, identification: Any) -> list:
    """Pick the stars with a spectrum that the identification lacks.

    Parameters
    ----------
    stars : `list` [`StellarObject`]
        The target's saved stars that have a sky position.
    identification : `StackIdentification`
        The stack's identification. Every star of it that has a library id
        counts as listed, whatever its magnitude (no brightness cut).

    Returns
    -------
    missing : `list` [`StellarObject`]
        The stars with a saved spectrum that no identification star stands
        for, by the repeat rule of `remove_repeated_stars` (same id, same Gaia
        number, or within the no-Gaia-number tolerance).
    """
    with_spectrum = [
        star for star in stars if star.spectroscopy is not None and star.spectroscopy.wavelengths_angstrom
    ]
    if not with_spectrum:
        return []
    listed = reference_stars_from_identification(identification)
    kept, _removed_count = remove_repeated_stars([*listed, *with_spectrum])
    kept_objects = {id(star) for star in kept}
    return [star for star in with_spectrum if id(star) in kept_objects]


def _identification_reference_stars(
    target: Target,
    catalog_access: Any,
    identification: Any,
    identification_stack_path: str,
    field_center: tuple[float, float] | None,
) -> list:
    """Collect the stars a spectral field can register its identity against.

    The stack's identification gives the stars (see
    `reference_stars_from_identification`): the detected stars and the
    catalog-only stars down to `REFERENCE_FAINT_LIMIT_G`, and the star nearest
    the target's position whatever its brightness. This target's saved
    catalog stars give the stars outside the identification's footprint and
    the stars with a spectrum that it does not list (see
    `_saved_stars_to_add`). A star listed twice, under any id, is kept once.
    Only stars within `REGISTRATION_REFERENCE_FIELD_RADIUS_DEG` of the field
    centre are kept.

    Parameters
    ----------
    target : `Target`
        The target running spectroscopy.
    catalog_access : `Any`
        Provides the queries on `stellar_catalog`.
    identification : `StackIdentification`
        The identification of the stack that gives the solution.
    identification_stack_path : `str`
        That stack.
    field_center : `tuple` [`float`, `float`], optional
        Where the spectral frame points, `(ra, dec)` in decimal degrees.

    Returns
    -------
    candidates : `list` [`StellarObject`]
        The reference stars, each star once.
    """
    target_center = resolve_target_center_hint(target)
    maximum_target_distance = float(resolve(MAXIMUM_TARGET_DISTANCE_ARCSEC).value)
    keep_near = (
        None
        if target_center[0] is None or target_center[1] is None
        else (float(target_center[0]), float(target_center[1]), maximum_target_distance)
    )
    listed = reference_stars_from_identification(
        identification,
        faint_limit_g=float(resolve(REFERENCE_FAINT_LIMIT_G).value),
        always_keep_near=keep_near,
    )
    _warn_if_catalog_only_list_is_short(identification, target.id)
    saved = _saved_reference_candidates(target, catalog_access, field_center)
    _merge_saved_target_star(listed, saved, target, target_center)
    _carry_saved_catalog_facts(listed, saved)
    candidates, removed_count = remove_repeated_stars([
        *[star for star in listed if _within_field(star, field_center)],
        *_saved_stars_to_add(saved, target, identification, identification_stack_path, target_center),
    ])
    logger.info(
        "[%s] %s reference stars: %s from the stack's identification (G %.1f or brighter), the rest saved "
        "stars outside its footprint, the target's own, or with a spectrum it lacks (%s repeats removed).",
        target.id,
        len(candidates),
        len(listed),
        float(resolve(REFERENCE_FAINT_LIMIT_G).value),
        removed_count,
    )
    return candidates


def _merge_saved_target_star(
    listed: list,
    saved: list,
    target: Target,
    target_center: tuple[float | None, float | None],
) -> None:
    """Let the saved target star and the identification's one be one star.

    The target's own star is the star nearest the target's catalog position
    (see `_target_star_ids`). The identification lists it under its Gaia name
    (a bright star is catalog-only, and SIMBAD does not name it), and the
    library holds it under its SIMBAD name with a SIMBAD position that can lie
    more than `SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC` from the Gaia
    one (for gamma Cas, 5.8 arcseconds). `remove_repeated_stars` then keeps
    both, they land on the same zero order, and one drops the other out. The
    listed star takes the saved star's id and name, so the result is saved on
    the record the library holds, and keeps its own position, magnitude and
    Gaia number. The Gaia name becomes an alias. Nothing changes when either
    list has no target star, when the two are already the same record, or
    when both carry different Gaia numbers.

    Parameters
    ----------
    listed : `list` [`StellarObject`]
        The reference stars from the identification. Changed in place.
    saved : `list` [`StellarObject`]
        The target's saved catalog stars.
    target : `Target`
        The target running spectroscopy.
    target_center : `tuple` [`float` or `None`, `float` or `None`]
        The target's catalog right ascension and declination in degrees.
    """
    listed_ids = _target_star_ids(target, listed, target_center)
    saved_ids = _target_star_ids(target, saved, target_center)
    if not listed_ids or not saved_ids or listed_ids[0] == saved_ids[0]:
        return
    star = next(star for star in listed if star.id == listed_ids[0])
    record = next(star for star in saved if star.id == saved_ids[0])
    number, record_number = gaia_dr3_source_id_of(star), gaia_dr3_source_id_of(record)
    if number is not None and record_number is not None and number != record_number:
        return
    star.aliases = list(dict.fromkeys([*star.aliases, star.name, *record.aliases]))
    star.id, star.name = record.id, record.name


def _carry_saved_catalog_facts(listed: list, saved: list) -> None:
    """Give a listed star the spectral type and color the library holds.

    The identification names a star but carries no spectral type or color. A
    star the library already holds (the target's saved stars, read once for
    `_saved_stars_to_add`) has them from SIMBAD, and the spectrum analysis
    reads the catalog type as a prior for the lines it expects, and compares
    the measured type with it. So a listed star takes the facts of the saved
    record with the same id or the same Gaia number, where the listed star has
    none. A star with no saved record keeps none.

    Parameters
    ----------
    listed : `list` [`StellarObject`]
        The reference stars from the identification. Changed in place.
    saved : `list` [`StellarObject`]
        The target's saved catalog stars in the field.
    """
    by_id = {star.id: star for star in saved}
    by_number = {number: star for star in saved if (number := gaia_dr3_source_id_of(star)) is not None}
    for star in listed:
        record = by_id.get(star.id) or by_number.get(star.gaia_dr3_source_id)
        if record is None:
            continue
        for fact in ("spectral_type", "stellar_spectral_type", "b_minus_v"):
            if getattr(star, fact) in (None, "") and getattr(record, fact) not in (None, ""):
                setattr(star, fact, getattr(record, fact))


def _warn_if_catalog_only_list_is_short(identification: Any, target_id: str) -> None:
    """Warn when the catalog-only list ends brighter than the limit.

    The identification lists at most `CATALOG_ONLY_LIMIT` catalog-only stars,
    brightest first (a display limit). When the list is full and its faintest
    star is brighter than `REFERENCE_FAINT_LIMIT_G`, stars between the two
    magnitudes that have no detection are missing from the reference list.

    Parameters
    ----------
    identification : `StackIdentification`
        The identification of the stack that gives the solution.
    target_id : `str`
        The target, for the message.
    """
    magnitudes = [
        float(star.g_mag)
        for star in identification.stars
        if star.kind == "catalog_only" and star.g_mag is not None
    ]
    limit = float(resolve(REFERENCE_FAINT_LIMIT_G).value)
    if len(magnitudes) >= CATALOG_ONLY_LIMIT and max(magnitudes) < limit:
        logger.warning(
            "[%s] The identification lists only its %s brightest catalog-only stars, down to G %.1f, so "
            "undetected stars between G %.1f and G %.1f are not references.",
            target_id,
            len(magnitudes),
            max(magnitudes),
            max(magnitudes),
            limit,
        )


def _saved_reference_candidates(
    target: Target, catalog_access: Any, field_center: tuple[float, float] | None = None
) -> list:
    """Collect this target's saved catalog stars that can name spectral stars.

    These are the measured stars (photometry or spectra) saved with this
    exact target's id, and they supply the stars the stack's identification
    does not cover (see `_saved_stars_to_add`).

    Parameters
    ----------
    target : `Target`
        The target running spectroscopy; scopes the stars to those saved
        for this target.
    catalog_access : `Any`
        Provides the queries on `stellar_catalog`: `list_stars_in_region`,
        `list_star_summaries` and `get_by_ids`.
    field_center : `tuple` [`float`, `float`], optional
        Where the spectral frame points, `(ra, dec)` in decimal degrees.
        Only stars within `REGISTRATION_REFERENCE_FIELD_RADIUS_DEG` of it
        are kept: a target's recorded stars can include ones an earlier bad
        run attached to it, and registration matches by pixel geometry
        alone, so a star from another part of the sky can be handed to a
        spectral star that is really something else.

    Returns
    -------
    candidates : `list` [`StellarObject`]
        This target's saved, named stars. A star with no normal-image pixel
        position is skipped later by the registration itself.
    """
    if field_center is not None:
        # Read only the stars in this field, straight from the database's
        # sky-position index. This used to read every star in the catalog
        # (about 270,000) just to keep the few hundred in the field, which
        # cost gigabytes of memory in every analysis worker.
        radius_deg = resolve(REGISTRATION_REFERENCE_FIELD_RADIUS_DEG).value
        star_ids = _named_star_ids([
            summary.id
            for summary in catalog_access.list_stars_in_region(field_center[0], field_center[1], radius_deg)
        ])
    else:
        # The frame's position is unknown, so no part of the sky can be ruled
        # out. This target's own stars are read from the target index.
        star_ids = _named_star_ids([
            summary.id for summary in catalog_access.list_star_summaries(target_id=target.id)
        ])
    return [
        stellar_object
        for stellar_object in catalog_access.get_by_ids("stellar_catalog", star_ids)
        if _can_be_a_reference_star(stellar_object)
        and target.id in stellar_object.target_ids
        and _within_field(stellar_object, field_center)
    ]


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
        """Read the solution and the identification the stars are named with.

        The solution is the one of `resolve_spectral_stack_solution`, and the
        identification is the one of the same stack (the one stack the
        stage runner checks, see `tasks.missing_astrometry_reason`). As
        photometry does, the adapter refuses when it has none: the stage
        runner skips the stage first with the same reason.

        Returns
        -------
        result : `Result`
            Always `has_work=True`, with the solution and the identification
            in the payload.

        Raises
        ------
        ProcessingError
            If there is no plate solution, or the identification of its stack
            is missing or older than the stack.
        """
        solution = resolve_spectral_stack_solution(request.target, request.path)
        if solution is None:
            raise ProcessingError(
                "needs astrometry: no imaging stack of the same camera and optic has a plate solution, "
                "and the spectral image has none of its own; "
                "run processing.astrometry.run(target, stack) first"
            )
        identification = read_stack_identification(solution.stack_path)
        if identification is None:
            raise ProcessingError(
                "needs astrometry on the current stack: the stack's star identification is missing or "
                "older than the stack; run processing.astrometry.run(target, stack) first"
            )
        return Result(payload={"solution": solution, "identification": identification})

    def run(self, request: PipelineRequest, result: Result) -> Result:
        """Place stars, register against any known field, and extract spectra.

        Returns
        -------
        result : `Result`
            Carries the `AnalysisContext`, the saved stars, and the
            `SpectroscopyPipeline` instance `validate_output` reads its
            saturation fractions from.
        """
        from astrometricslib._internal.drivers.image import AstrometricsImage
        from astrometricslib.pipelines.astrometry.pipeline import (
            AstrometryPipeline,
        )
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
        # own (see `resolve_spectral_stack_solution`), and the identification
        # of that stack. `process_input` has read both.
        solution = result.payload["solution"]
        identification = result.payload["identification"]
        own_solution = solution if solution is not None and not solution.borrowed else None

        # Use the AstrometryPipeline to identify the stars in the field
        # The stack's own FITS position is only the mount's report and can be
        # far off (see `resolve_solved_stack_center_hint`), so prefer the
        # centre of this target's plate-solved stack when there is one, or of
        # the spectral stack's own solution.
        if own_solution is not None:
            hint_ra, hint_dec = _own_solution_center_hint(own_solution)
        else:
            hint_ra, hint_dec = resolve_solved_stack_center_hint(target, request.path)
        astrometry = AstrometryPipeline(drivers=request.options.get("drivers"))
        # The stack's own camera decides the spectroscopy settings, never
        # the default observatory configuration (that is only used when the
        # stack names no camera).
        from astrometricslib.pipelines.shared.analysis_configuration import analyzed_camera_name

        spectroscopy = SpectroscopyPipeline(
            drivers=request.options.get("drivers"),
            camera_name=analyzed_camera_name(request.path, target),
        )
        # Name the stack this run reads, so each spectrum is stored for the
        # star and this stack. A path that is no stack of the target leaves
        # the reference unset (nothing is guessed).
        spectroscopy.stack_reference = stack_reference_for_path(target, request.path)
        # No star finder runs on a spectral stack: a finder judges a dot by
        # its shape, and a zero order is often saturated and flat-topped.
        # The bright dots are only seeds, which measure the offset between
        # the direct image's sky map and this stack. The stars themselves
        # are placed below, from the direct image's catalog.
        image = AstrometricsImage(request.path)
        context = AnalysisContext(image=image, stellar_objects=[])
        seeds = find_zero_order_seeds(image, spectroscopy.config)

        # Unless astrometry solved the spectral stack itself (handled
        # first below), it has no WCS of its own (see the module
        # docstring on spectral_star_registration), so these stars
        # would otherwise stay permanently unidentified. If a
        # plate-solved, catalog-identified star field is available
        # (from an earlier astrometry run), register the two point
        # sets purely by their geometry and carry each matched star's
        # real identity over -- automatically, whenever a reference
        # field is available, no caller opt-in needed. Registered
        # against the *full* blind detection set
        # (`context.stellar_objects`, up to ~100 stars) rather than
        # just the handful spectroscopy.process() below goes on to
        # extract a spectrum for -- astroalign's triangle-asterism
        # matching needs a reasonably dense point set to find a
        # reliable transform, and 10ish points was regularly too few
        # to converge at all in practice. Registration only sets
        # identification fields, and these are the same object
        # instances spectroscopy.process() mutates next, so it
        # doesn't matter that most of them won't end up with a
        # spectrum extracted.
        field_center = _field_center_for_registration(request.path, hint_ra, hint_dec)
        spectral_image_wcs = None
        reference_stellar_objects = _identification_reference_stars(
            target, catalog_access, identification, solution.stack_path, field_center
        )
        if reference_stellar_objects and own_solution is not None:
            from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
                identify_spectral_stars_via_solution,
            )

            # The spectral stack's own solution fits its pixels as it is, so
            # no shift is measured.
            identify_spectral_stars_via_solution(
                seeds,
                reference_stellar_objects,
                own_solution.wcs,
                solution_fits_this_image=True,
            )
            spectral_image_wcs = own_solution.wcs
            if context.extended_source_hint is None:
                context.extended_source_hint = astrometry.build_extended_source_hint(
                    context.image, own_solution.wcs, hint_ra, hint_dec, resolve_known_target(target)
                )
        elif reference_stellar_objects:
            from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
                identify_spectral_stars_via_registered_sky_map,
                identify_spectral_stars_via_solution,
                solution_shifted_onto_spectral_image,
            )

            # Prefer the plate solution of the target's solved standard
            # stack: it places every catalog star, saturated ones included,
            # by sky position. Stacking may have turned that stack so north
            # is near the top; `resolve_solved_stack_wcs` turns the solution
            # back, because the spectral stack is never turned. The solution
            # is then shifted onto the spectral stack by the shift most star
            # pairs vote for. When the vote has no clear winner, or the
            # grating turned the field a little, a rotation fit is used
            # instead. The last fallback, for a target with no solved stack or
            # whose stars fit neither, matches stored pixel positions by
            # geometry and fits a sky map from those stars.
            reference_wcs = resolve_solved_stack_wcs(target, request.path)
            matched_from_solution = (
                identify_spectral_stars_via_solution(seeds, reference_stellar_objects, reference_wcs)
                if reference_wcs is not None
                else None
            )
            if matched_from_solution:
                spectral_image_wcs = solution_shifted_onto_spectral_image(
                    seeds, reference_stellar_objects, reference_wcs
                )
                # No single shift fits when the grating also turned a little
                # from the direct image's angle, or when the shift vote has no
                # clear winner.
                if spectral_image_wcs is None:
                    spectral_image_wcs = solution_rotated_onto_spectral_image(
                        seeds, reference_stellar_objects, reference_wcs
                    )
            else:
                _, spectral_image_wcs = identify_spectral_stars_via_registered_sky_map(
                    seeds, reference_stellar_objects
                )
            _recover_extended_source_hint(
                astrometry, context, target, request.path, reference_stellar_objects, seeds, hint_ra, hint_dec
            )

        # Place every catalog star of the direct image through the sky map,
        # center each on its zero order, and keep the ones that are there.
        # Seeds that matched no catalog star stay as unnamed stars. Without a
        # sky map only the seeds (and the central target) remain.
        # The trail of a tilted grating must be read along its tilt: the quick
        # trail check of the placement reads the configured angle, so the
        # angle is measured from the bright dots first (the extraction
        # measures it again from the stars that remain). The target star is
        # never removed by that check.
        target_center = resolve_target_center_hint(target)
        if seeds:
            spectroscopy.resolve_global_dispersion_angle(image, seeds)
        context.stellar_objects = place_zero_orders(
            image,
            spectroscopy.config,
            seeds,
            reference_stellar_objects,
            spectral_image_wcs,
            target_star_ids=_target_star_ids(target, reference_stellar_objects or [], target_center),
        )
        # A sky position lets a strong spectrum with no catalog name be
        # stored under a position-based id. Without a map none can be.
        if spectral_image_wcs is not None:
            set_sky_positions_of_unnamed_detections(context.stellar_objects, spectral_image_wcs)

        limit = spectrum_star_limit(request.options)
        extracted_stars = spectroscopy.process(
            context,
            limit=limit,
            target_star_ids=_target_star_ids(target, context.stellar_objects, target_center),
        )
        # Stamped before the save, so the stored spectrum row names this job.
        stamp_generated_by_job_id("spectroscopy", extracted_stars, request.options.get("job_id"))
        stellar_objects, star_id_breakdown, flagged_spectral_classifications = (
            record_and_flag_spectroscopy_stars(
                extracted_stars,
                catalog_access=catalog_access,
                target_id=target.id,
            )
        )

        return Result(
            context=context,
            stellar_objects=stellar_objects,
            payload={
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
        star_id_breakdown = result.payload["star_id_breakdown"]
        spectroscopy = result.payload["spectroscopy"]

        zero_order_fractions = spectroscopy.last_run_zero_order_saturation_fractions
        max_zero_order_fraction = max(zero_order_fractions) if zero_order_fractions else None
        zero_order_flagged = (
            is_saturation_significant(max_zero_order_fraction)
            if max_zero_order_fraction is not None
            else False
        )
        dispersion_angles = [
            obj.spectroscopy.dispersion_angle
            for obj in stellar_objects
            if obj.spectroscopy and obj.spectroscopy.dispersion_angle is not None
        ]
        all_trail_widths = [
            width
            for obj in stellar_objects
            if obj.spectroscopy and obj.spectroscopy.trail_width_px
            for width in obj.spectroscopy.trail_width_px
            if width > 0.0  # 0.0 marks a per-position fixed-box fallback, not a real fit
        ]
        trail_width_profile_available = bool(all_trail_widths)
        median_trail_width_px = statistics.median(all_trail_widths) if trail_width_profile_available else None

        flagged_spectral_classifications = result.payload["flagged_spectral_classifications"]
        quality_rows = stage_quality_rows(stellar_objects)
        wavelength_scale = summarize_wavelength_scale(quality_rows, stage_quality_labels(stellar_objects))
        poor_match_count = sum(
            1 for concern in flagged_spectral_classifications if "poor_match" in concern["reason"]
        )
        ambiguous_count = sum(
            1 for concern in flagged_spectral_classifications if "ambiguous" in concern["reason"]
        )

        gaia_rows = gaia_xp_rows(stellar_objects)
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
                poor_match_classification_count=poor_match_count,
                ambiguous_classification_count=ambiguous_count,
                stage_quality_summary=summarize_stage_quality(quality_rows) or None,
                gaia_xp_summary=summarize_gaia_xp(gaia_rows),
                wavelength_scale_summary=wavelength_scale,
            ),
        )
        gates = [
            *spectroscopy_run_gates(
                spectrum_facts(stellar_objects),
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


def stack_reference_for_path(target: Target, path: str | None) -> StackReference | None:
    """Name the stack of a target whose stacked file is `path`.

    Parameters
    ----------
    target : `Target`
        The target.
    path : `str` or `None`
        The stacked image the run reads.

    Returns
    -------
    reference : `StackReference` or `None`
        The target, configuration key and filter of the stack, or `None` when
        the path is no stack of the target. Nothing is guessed.
    """
    stack = stack_entry_for_path(target, path)
    if stack is None:
        return None
    return StackReference(target_id=target.id, configuration_key=stack.configuration_key, filter=stack.filter)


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
