"""Purpose: Master script for empirical design validation of astrometricslib.

Description: Executes empirical pipeline validation across ZWO ASI 533MM
Pro target datasets for all five processing pipelines (Spectroscopy,
Photometry, Moving Object Recovery, Astrometry, and Stacking). Applies
fault-tolerant execution and incremental state saving
(astrometrics.targets._save()) after each target/pipeline step.
"""

import argparse
import sys
import traceback

from astrometricslib import Astrometrics
from astrometricslib._internal.errors import DATA_ERRORS
from astrometricslib._internal.processing_scripts import tune_spectroscopy_calibration
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.quality_summary import PipelineQualitySummaryBase
from astrometricslib.pipelines.shared.stack_entries import newest_stack_of, newest_stack_path


def failed_gate_names(summary: PipelineQualitySummaryBase | None) -> list[str]:
    """List the quality gates of a pipeline summary that failed.

    Parameters
    ----------
    summary : `PipelineQualitySummaryBase` or `None`
        A pipeline's quality summary, if the run made one.

    Returns
    -------
    names : `list` [`str`]
        The name of each failed gate. Empty when none failed or there is no
        summary.
    """
    if summary is None:
        return []
    return [gate.name for gate in summary.gates if gate.status is GateStatus.FAILED]


def run_spectroscopy_validation(astrometrics: Astrometrics, camera_name: str) -> dict:
    """Execute spectroscopy validation on Vega and M 13 datasets.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The initialized library high-level interface instance.
    camera_name : `str`
        Filter frames matching this camera name.

    Returns
    -------
    metrics : `dict`
        Summary dictionary of spectroscopy validation results.
    """
    print("\n--------------------------------------------------")
    print("RUNNING PIPELINE 1/5: STELLAR SPECTROSCOPY")
    print("--------------------------------------------------")
    results = {}

    # Target 1: Vega calibration tuning
    vega_target = astrometrics.targets.get("Vega")
    vega_stack = newest_stack_path(vega_target, spectral=True) if vega_target else None
    if vega_stack:
        print(f"Executing Vega calibration tuning on: {vega_stack}")
        try:
            tune_res = tune_spectroscopy_calibration(
                astrometrics.processing, vega_stack, camera_id=camera_name
            )
            rms_err = tune_res.rms_error_nm
            print(f"  Vega Calibration RMS Error: {rms_err:.3f} nm")
            results["vega_calibration"] = tune_res.model_dump()
        except (AstrometricsError, *DATA_ERRORS) as err:
            print(f"  Vega calibration tuning notice: {err}")

    # Target 2: Field spectroscopy analysis on Vega & M 13
    for tid in ["Vega", "M 13"]:
        t = astrometrics.targets.get(tid)
        if t:
            print(f"Running spectroscopy analysis on target: {t.id}")
            try:
                spectral_stack = newest_stack_of(t, spectral=True)
                res = astrometrics.processing.spectroscopy.run(t, spectral_stack, max_stars=10).results[
                    "spectroscopy"
                ]
                if res and "context" in res:
                    summary = spectral_stack.quality.spectroscopy
                    failed_gates = failed_gate_names(summary)
                    print(f"  Target {t.id} Spectroscopy Completed. Failed gates: {failed_gates or 'none'}")
                    results[t.id] = {"status": "success", "failed_gates": failed_gates}
                astrometrics.targets._save()
                print(f"  Incremental save completed for target: {t.id}")
            except (AstrometricsError, OSError, *DATA_ERRORS) as err:
                print(f"  Spectroscopy analysis error for {t.id}: {err}")
                results[t.id] = {"status": "error", "message": str(err)}

    return results


def run_photometry_validation(astrometrics: Astrometrics, camera_name: str) -> dict:
    """Execute differential photometry validation on NGC 2244 and M 81.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The initialized library high-level interface instance.
    camera_name : `str`
        Filter frames matching this camera name.

    Returns
    -------
    metrics : `dict`
        Summary dictionary of photometry validation results.
    """
    print("\n--------------------------------------------------")
    print("RUNNING PIPELINE 2/5: STELLAR PHOTOMETRY")
    print("--------------------------------------------------")
    results = {}

    for tid in ["NGC 2244", "M 81", "NGC 2903"]:
        target = astrometrics.targets.get(tid)
        if target:
            zwo_frames = [
                f
                for f in astrometrics.targets.frames.query(target, filter_name="Luminance")
                if not camera_name or f.camera.upper() == camera_name.upper() or f.camera == "Unknown"
            ]
            print(f"Running Photometry Analysis on target: {target.id} ({len(zwo_frames)} matching frames)")
            try:
                res = astrometrics.processing.photometry.run(
                    target, frames=zwo_frames or None, stack=newest_stack_of(target, spectral=False)
                ).results["photometry"]
                status = res.get("status", "completed")
                stars_found = res.get("starsFound", 0)
                stars_proc = res.get("starsProcessed", 0)
                cand_count = len(res.get("variableCandidates", []))
                print(f"  Target {target.id} Photometry Status: {status}")
                print(f"  Stars Found: {stars_found}, Saturated/Processed: {stars_proc}")
                print(f"  Variable Star Candidates: {cand_count}")
                results[target.id] = res

                astrometrics.targets._save()
                print(f"  Incremental save completed for target: {target.id}")
            except (AstrometricsError, OSError, *DATA_ERRORS) as err:
                print(f"  Photometry error on {target.id}: {err}")
                results[target.id] = {"status": "error", "message": str(err)}

    return results


def run_asteroid_detection_validation(astrometrics: Astrometrics, camera_name: str) -> dict:
    """Execute asteroid detection validation on real target datasets.

    NGC 2403 and M 81 sit 43-52 degrees from the ecliptic, where main-belt
    asteroids essentially never appear -- a run against SkyBoT there can
    only ever confirm "found nothing," never confirm a real detection
    against a known body. M 1, M 45, M 67, NGC 2903, M 16, and NGC 1893
    all sit within about 10 degrees of the ecliptic (checked via
    `astropy.coordinates.GeocentricTrueEcliptic`), where a real main-belt
    asteroid passing through the field is actually plausible, giving this
    validation a chance at a genuine SkyBoT-matched true positive rather
    than only ever exercising the "nothing there" path.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The initialized library high-level interface instance.
    camera_name : `str`
        Filter frames matching this camera name.

    Returns
    -------
    metrics : `dict`
        Summary dictionary of asteroid detection validation results.
    """
    print("\n--------------------------------------------------")
    print("RUNNING PIPELINE 3/5: ASTEROID / MOVING OBJECT DETECTION")
    print("--------------------------------------------------")
    results = {}

    for tid in ["NGC 2403", "M 81", "M 1", "M 45", "M 67", "NGC 2903", "M 16", "NGC 1893"]:
        target = astrometrics.targets.get(tid)
        if target and newest_stack_path(target, spectral=False):
            print(f"Running Asteroid Detection Analysis on target: {target.id}")
            try:
                astrometrics.processing.asteroids.run(target, newest_stack_of(target, spectral=False))
                candidates = target.asteroid_detection.candidates
                summary = target.asteroid_detection.quality_summary
                metrics = summary.asteroid_detection_metrics.model_dump() if summary is not None else {}
                det = metrics.get("candidates_detected", 0)
                lin = metrics.get("candidates_rate_linearity_confirmed", 0)
                eph = metrics.get("candidates_ephemeris_matched", 0)
                res = {"candidates": candidates, **metrics}
                print(f"  Target {target.id} Candidates Detected: {det}")
                print(f"  Confirmed Linear Movers: {lin}")
                print(f"  SkyBoT Ephemeris Matched: {eph}")
                results[target.id] = res

                astrometrics.targets._save()
                print(f"  Incremental save completed for target: {target.id}")
            except (AstrometricsError, OSError, *DATA_ERRORS) as err:
                print(f"  Asteroid detection notice for {target.id}: {err}")
                results[target.id] = {"status": "notice", "message": str(err)}

    return results


def run_astrometry_validation(astrometrics: Astrometrics, camera_name: str) -> dict:
    """Execute astrometric plate-solving validation across targets.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The initialized library high-level interface instance.
    camera_name : `str`
        Filter frames matching this camera name.

    Returns
    -------
    metrics : `dict`
        Summary dictionary of astrometry validation results.
    """
    print("\n--------------------------------------------------")
    print("RUNNING PIPELINE 4/5: ASTROMETRIC CALIBRATION")
    print("--------------------------------------------------")
    results = {}

    for tid in ["NGC 1893", "M 45", "NGC 2403", "M 81"]:
        target = astrometrics.targets.get(tid)
        if target and newest_stack_path(target, spectral=False):
            print(f"Running Astrometry WCS Plate-Solve on target: {target.id}")
            try:
                answer = astrometrics.processing.astrometry.run(
                    target, newest_stack_of(target, spectral=False)
                )
                res = answer.results["astrometry"]
                if res:
                    wcs_found = res.get("wcs") is not None
                    stars_count = len(res.get("stellar_objects", []))
                    print(f"  Target {target.id} Solve Succeeded: {wcs_found}, Detected Stars: {stars_count}")
                    results[target.id] = {
                        "wcs_resolved": wcs_found,
                        "stars_detected": stars_count,
                    }

                astrometrics.targets._save()
                print(f"  Incremental save completed for target: {target.id}")
            except (AstrometricsError, OSError, *DATA_ERRORS) as err:
                print(f"  Astrometry error for {target.id}: {err}")
                results[target.id] = {"status": "error", "message": str(err)}

    return results


def run_stacking_validation(astrometrics: Astrometrics, camera_name: str) -> dict:
    """Execute image stacking Chauvenet outlier rejection validation.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The initialized library high-level interface instance.
    camera_name : `str`
        Filter frames matching this camera name.

    Returns
    -------
    metrics : `dict`
        Summary dictionary of stacking validation results.
    """
    print("\n--------------------------------------------------")
    print("RUNNING PIPELINE 5/5: IMAGE STACKING & CHAUVENET REJECTION")
    print("--------------------------------------------------")
    results = {}

    for tid in ["NGC 2403", "M 81", "M 13"]:
        target = astrometrics.targets.get(tid)
        if target:
            newest = newest_stack_of(target, spectral=False)
            summary = newest.quality.stacking if newest is not None else None
            if summary:
                print(f"  Target {target.id} Stack Quality Summary Found:")
                print(f"    Failed gates: {failed_gate_names(summary) or 'none'}")
                if summary.stacking_metrics:
                    m = summary.stacking_metrics
                    print(
                        f"    Stacked FWHM: {m.stacked_fwhm_px} px, Median Input: {m.median_input_fwhm_px} px"
                    )
                    print(f"    Rejected Pixel Fraction: {m.rejected_pixel_fraction}")
                results[target.id] = summary.model_dump(mode="json")

    return results


def main() -> None:
    """Parse CLI arguments and run master empirical validation suite."""
    parser = argparse.ArgumentParser(description="Astrometrics Master Empirical Pipeline Validation Suite")
    parser.add_argument(
        "--camera",
        type=str,
        default="ZWO ASI 533MM Pro",
        help=("Target camera model to filter exposures (defaults to 'ZWO ASI 533MM Pro')."),
    )
    args = parser.parse_args()

    print("==================================================")
    print("ASTROMETRICS MASTER EMPIRICAL VALIDATION SUITE")
    print("==================================================")
    print(f"Filtering targets for camera: {args.camera}")

    astrometrics = Astrometrics()

    try:
        # Pipeline 1: Spectroscopy
        _ = run_spectroscopy_validation(astrometrics, args.camera)

        # Pipeline 2: Photometry
        _ = run_photometry_validation(astrometrics, args.camera)

        # Pipeline 3: Asteroid Detection
        _ = run_asteroid_detection_validation(astrometrics, args.camera)

        # Pipeline 4: Astrometry
        _ = run_astrometry_validation(astrometrics, args.camera)

        # Pipeline 5: Stacking Quality Summary
        _ = run_stacking_validation(astrometrics, args.camera)

        # Final save
        astrometrics.targets._save()
        print("\n==================================================")
        print("EMPIRICAL PIPELINE VALIDATION COMPLETED")
        print("==================================================")
        print("All target quality summaries have been generated and recorded to astrometrics.db.")

    except AstrometricsError as fatal_err:
        print(f"\nFatal error during validation execution: {fatal_err}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
