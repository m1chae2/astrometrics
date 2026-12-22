"""Run the full M 13 analysis pipeline and save the results.

Populates the persisted stellar catalog that `09_end_to_end_pipeline_M13.ipynb`
section 9 and `m13_combined_dashboard.py` read from -- both only display
already-persisted results, neither runs any pipeline stage itself. Assumes
the target already has a Luminance stack and a SPEC stack in `target.stacks`
(i.e. stacking, sections 3-4 of the notebook, has already been done); this
script only runs the three analysis stages and saves.

**Architecture Note:** This script demonstrates the **Domain Logic Layer**.
The pipeline acts as a client orchestrating underlying scientific domain
tasks (`run_astrometry`, `run_photometry`, `run_spectroscopy`), managing
cross-pipeline persistence into the central `StellarCatalog`.

Run directly:

    python m13_analysis_pipeline.py [target_id]
"""

import logging
import sys

from astrometricslib import Astrometrics, FilterType, configure_logging

logger = logging.getLogger(__name__)

SPECTRAL_FILTER = "Star Analyzer 200"
"""The filter name a spectral stack records."""


def run_pipeline(target_id: str = "M 13") -> None:
    """Run astrometry, photometry, and spectroscopy analysis, then save.

    Parameters
    ----------
    target_id : `str`, optional
        Target to analyze, default `"M 13"`.

    Raises
    ------
    ValueError
        Raised if `target_id` doesn't exist, or has no image stack or no
        spectral stack.
    """
    astrometrics = Astrometrics()
    target = astrometrics.targets.get(target_id)
    if not target:
        raise ValueError(f"Target {target_id!r} not found in the library.")
    # A target's stacks are in `target.stacks`, one per camera, optic and
    # filter. The filter tells a spectrum from an image.
    spectral_stacks = [entry for entry in target.stacks if entry.filter == SPECTRAL_FILTER]
    image_stacks = [entry for entry in target.stacks if entry.filter != SPECTRAL_FILTER]
    if not image_stacks:
        raise ValueError(f"Target {target_id!r} has no image stack; stack the Luminance frames first.")
    if not spectral_stacks:
        raise ValueError(f"Target {target_id!r} has no spectral stack; stack the SPEC frames first.")
    image_stack = image_stacks[-1].stacked_image
    spectral_stack = spectral_stacks[-1].stacked_image

    l_frames = [
        frame
        for frame in target.frames
        if frame.capture.camera == "ZWO ASI 533MM Pro"
        and frame.capture.filter in (FilterType.L, FilterType.LUMINANCE, "L", "Luminance")
    ]
    logger.info("%s Luminance frames for photometry.", len(l_frames))

    logger.info("Running astrometry analysis...")
    astrometry = astrometrics.processing.astrometry.run(target, image_stack)
    logger.info(
        "Astrometry %s: solved %s; %s stars named.",
        astrometry.outcome,
        astrometry.stack.wcs is not None,
        len(astrometry.stack.field_stars),
    )

    logger.info("Running photometry analysis...")
    photometry = astrometrics.processing.photometry.run(target, image_stack, frames=l_frames)
    logger.info("Photometry %s %s", photometry.outcome, photometry.reason)

    logger.info("Running spectroscopy analysis...")
    spectroscopy = astrometrics.processing.spectroscopy.run(target, spectral_stack)
    logger.info("Spectroscopy %s %s", spectroscopy.outcome, spectroscopy.reason)
    spectral_stars = list(astrometrics.stars.query(target=target, has_spectra=True))
    # A star counts as registered when the star database holds a spectrum for it.
    matched = 0
    for star in spectral_stars:
        stored_star = astrometrics.stars.get(star.id)
        if stored_star is not None and stored_star.spectrum is not None:
            matched += 1
    logger.info(
        "Spectroscopy: %s stars with a spectrum, %s read from the star database.",
        len(spectral_stars),
        matched,
    )
    logger.info("Done.")


if __name__ == "__main__":
    configure_logging("m13_analysis_pipeline", level=logging.INFO, log_dir="", console_stream=sys.stdout)
    target_arg = sys.argv[1] if len(sys.argv) > 1 else "M 13"
    run_pipeline(target_arg)
