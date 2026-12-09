# Spectroscopy Validation and Tuning

*Version 1.0 · 2026-10-15 · Status: current*

This file holds the evidence behind the tuned values of the slitless spectroscopy pipeline: what was checked, on what kind of data, with which library calls, and what came out. It is written for a reader who wants to repeat a check on their own grating spectra and tune the pipeline to their own camera, grating and sky. The method itself is described in the pipeline READMEs under `astrometricslib/pipelines/spectroscopy/`. Terms are defined in the [glossary](../../Glossary.md), and the status labels (Measured, Partly measured, Design estimate) are explained in [index.md](index.md).

Wavelengths are in ångströms (Å; 1 Å is 0.1 nm). Most procedures below call internal functions of the spectroscopy pipeline. The public API (`from astrometricslib import Astrometrics`) runs whole pipelines, but it does not expose the single steps that a check needs. Every call marked "internal" may change between versions; the impl markers in this file let a test confirm that each named function still exists.

Two calls recur in many procedures. They are written out once here.

```python
import numpy as np

from astrometricslib._internal.drivers.image import AstrometricsImage  # internal
from astrometricslib.pipelines.astrometry.pipeline import AstrometryPipeline  # internal
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline  # internal
from astrometricslib.pipelines.spectroscopy.pre_processing.standard_star_selection import (  # internal
    select_standard_star,
)

# (a) The raw extraction of one star: brightness at each step, before any
#     colour correction. Wavelengths come back in nm.
raw = SpectroscopyPipeline().process_image(AstrometricsImage("stack.fits"), target_stars=[(x0, y0)])[0]
wavelength = np.asarray(raw["wavelengths"]) * 10.0  # Å
counts = np.asarray(raw["intensities"])

# (b) The fully calibrated result for one star (response corrected, classified,
#     with its quality checkpoints).
context = AstrometryPipeline().detect_stars("stack.fits")
context.stellar_objects = [select_standard_star(context.stellar_objects, context.image.data.shape, (x0, y0))]
star = SpectroscopyPipeline().process(context, limit=1)[0]
spectrum = star.spectroscopy  # a SpectroscopyResult
```

<!-- impl: astrometricslib._internal.drivers.image.AstrometricsImage -->
<!-- impl: astrometricslib.pipelines.astrometry.pipeline.AstrometryPipeline -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.SpectroscopyPipeline -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.SpectroscopyPipeline.process_image -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.SpectroscopyPipeline.process -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.standard_star_selection.select_standard_star -->
<!-- impl: astrometricslib._internal.results.SpectroscopyResult -->

Call (a) is called "the raw extraction" below and call (b) "the calibrated result". `(x0, y0)` is the star's zero-order pixel position (its undispersed point image).

## Measured and partly measured values

### SPE-01

**Placement of the sky strips beside the extraction box**

- **Claim:** Moving the two sky strips from 2 px to 6 px away from the extraction box cuts the star light wrongly removed as sky from 2.05% to 0.57% of the total. Beyond 6 px the share falls only slowly, and the line depths do not change.
- **Settings it supports:**
  - code constant `SKY_BAND_GAP_PX` = 6 in `astrometricslib/pipelines/spectroscopy/pre_processing/spectrum_extractor.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_BAND_GAP_PX -->
  - code constant `SKY_BAND_WIDTH_PX` = 10 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_BAND_WIDTH_PX -->
- **Status:** Partly measured. Swept on one frame of a sparse field, and then used unchanged on a crowded field where no sweep was run.
- **Data you need:** A stacked spectral image of one bright, isolated star with an unsaturated trail, on a sparse field, and the star's zero-order position. A second, crowded field is useful to check that the strips do not reach neighboring trails.
- **Procedure:**
  1. Extract the star once with sky subtraction switched off. This gives the total light in the box.
  2. For each gap and width, set the two module constants (internal, not part of the public API; may change) and extract again with subtraction on.
  3. The share removed is one minus the ratio of the two totals.
  4. Measure the depths of Na D, H-beta and H-gamma at each setting with `measure_local_dip_depth` (internal) and check that they do not move.

  ```python
  from astrometricslib.pipelines.spectroscopy.pre_processing import spectrum_extractor  # internal

  image = AstrometricsImage("isolated_star_stack.fits")
  base = SpectroscopyPipeline().config
  no_sky = base.model_copy(update={"subtract_sky_background": False})
  total = np.nansum(
      SpectroscopyPipeline(no_sky).process_image(image, target_stars=[(x0, y0)])[0]["intensities"]
  )
  for gap, width in [(2, 4), (3, 6), (5, 6), (6, 10), (8, 10), (12, 10), (20, 10), (30, 10)]:
      spectrum_extractor.SKY_BAND_GAP_PX = gap
      spectrum_extractor.SKY_BAND_WIDTH_PX = width
      kept = np.nansum(
          SpectroscopyPipeline(base).process_image(image, target_stars=[(x0, y0)])[0]["intensities"]
      )
      print(gap, width, 100.0 * (1.0 - kept / total))
  ```
  <!-- impl: astrometricslib.utilities.spectroscopy_models.SpectroscopyConfig -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.measure_local_dip_depth -->
- **Acceptance criterion:** The gap is at the knee of the curve, and the line depths do not change with the gap.
- **What to look at:** The removed share, in percent of the total light, against the gap. It falls fast while the strips still sit on the star's faint wings and then flattens. The gap to choose is at the knee: past it, more distance gains little and moves the strips toward neighboring trails. Line depths that change with the gap mean the strips are eating into the trail.
- **Our result:** Vega master stack (ZWO ASI 533MM Pro on a 405 mm telescope, vertical dispersion, traced extraction, extraction radius 10 px, trail tilt 2.03°), 2026-09-19. The stack had already been background-flattened upstream (image median exactly 0). Trail sigma: median 1.67 px, 10th percentile 1.32 px, 90th percentile 3.96 px.

  | Gap (px) | Width (px) | Removed (% of total) |
  | --- | --- | --- |
  | 2 | 4 | 2.05 |
  | 3 | 6 | 1.26 |
  | 3 | 10 | 0.87 |
  | 5 | 6 | 0.87 |
  | 6 | 10 | 0.57 |
  | 8 | 10 | 0.46 |
  | 10 | 10 | 0.39 |
  | 12 | 10 | 0.34 |
  | 16 | 10 | 0.27 |
  | 20 | 10 | 0.23 |
  | 30 | 10 | 0.17 |

  Raw line depths were Na D 0.050, H-beta 0.149 and H-gamma 0.271; with subtraction at gap 6, width 10 they were 0.050, 0.149 and 0.272. Across all widths tried, the depths moved by less than 0.002.
- **Verdict:** Not judged.
- **Limits:** One frame of one bright star on a sparse, background-flattened field. A 10 px strip gives 20 sky pixels per step; the width choice rests on that count and on the insensitive line depths, not on a separate sweep of crowded data. The same gap was later used on the crowded M 13 stack (SPE-02), but not swept there. The sky level was checked on four real stacks on 2026-12-07 (the sky bias check in [SPE-03](#spe-03)).
- **To tune for your setup:** If your trail is wider (worse seeing, softer focus, smaller pixels), the wings reach further and the knee moves out: raise the gap. In a crowded field where `contaminated_sky_fraction` is high on isolated stars, the strips may be reaching neighbors: lower the gap or the width. Re-run the sweep after each change. Tuner `foundation.typical_trail_width` sets the setup's typical streak width: the median over stored spectra of each spectrum's median streak FWHM (6.81 px over 249 spectra of the reference setup, 2026-11-16).
- **Regenerate with:** No script; measured by hand on 2026-09-19.
- **Guarded by tests:** `test_sky_band_settings_are_sensible` in `astrometricslib/pipelines/spectroscopy/test/test_sky_background_subtraction.py` (a sanity check of the values, not the sweep).
- **Raw record:** [`documentation/evidence/sky_band_sweep_vega_20260919.json`](../../evidence/sky_band_sweep_vega_20260919.json).

### SPE-02

**Sky subtraction on a crowded field**

- **Claim:** Without sky subtraction, the spectra of faint field stars in a crowded cluster frame are mostly background light, which is brightest in the red. That red excess made K stars classify as M stars. With the sky subtracted, five of the six stars that extract come within 0 to 5 subtype steps of their catalog type.
- **Settings it supports:**
  - config key `[Observatory.Camera.<camera name>] subtract_sky_background` (default true) <!-- impl: astrometricslib.utilities.spectroscopy_models.SpectroscopyConfig --> and the sky measurement `measure_sky` in `astrometricslib/pipelines/spectroscopy/pre_processing/spectrum_extractor.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.measure_sky -->
- **Status:** Partly measured. One frame, seven stars, and the sky estimator compared there is no longer the one the pipeline uses (see Limits).
- **Data you need:** A spectral stack of a crowded field (a globular cluster works) with a solved normal (non-spectral) stack of the same field, and at least five field stars of magnitude 7 to 9 with catalog spectral types, ideally K stars.
- **Procedure:**
  1. Back up the catalog (`python -m astrometricslib.scripts.backup_library_databases`), because a pipeline run saves its results.
  2. Set `subtract_sky_background = "false"` in the camera's section of the config file and run the spectroscopy stage through the public API. Read each star's type.
  3. Set it back to `"true"`, run again, and read the types again.
  4. For each star, the error in subtype steps is the difference of the two ladder positions (`ladder_position`, internal).
  5. To see how much of each spectrum was sky, compare the raw extraction of each star with and without subtraction in four wavelength bands.

  ```python
  from astrometricslib import Astrometrics
  from astrometricslib.models.stellar_source import ladder_position  # internal

  astrometrics = Astrometrics()
  target = astrometrics.targets.get("M 13")
  astrometrics.processing.spectroscopy.run(target)
  for star in astrometrics.stars.query(target=target, has_spectra=True):
      own = star.spectroscopy.self_determined_spectral_type
      if star.spectral_type and own not in ("", "Unknown"):
          print(
              star.id, star.spectral_type, own, abs(ladder_position(own) - ladder_position(star.spectral_type))
          )
  ```
  <!-- impl: astrometricslib.Astrometrics -->
  <!-- impl: astrometricslib.pipelines.pipeline_runs.run_spectroscopy -->
  <!-- impl: astrometricslib.models.stellar_source.ladder_position -->
- **Acceptance criterion:** A good sky stage removes the red excess and brings K stars back to K.
- **What to look at:** The sky share of each star's un-subtracted spectrum, by band (0 to 1; above about 0.5 the "spectrum" is mostly sky), and the mean error in subtype steps against the catalog type, with and without subtraction. A good sky stage removes the red excess and brings K stars back to K.
- **Our result:** M 13 spectral stack (ASI 533MM Pro, 405 mm), 2026-09-19. Field stars of V 6.8 to 9.2 with catalog types.

  Share of the un-subtracted spectrum that was background, by band 4200 to 5400 / 5400 to 6800 / 6800 to 7400 / 7400 to 8000 Å:

  | Star (V) | Shares |
  | --- | --- |
  | BD+36 2764 (9.16) | 0.67 / 0.68 / 0.82 / 0.91 |
  | BD+36 2775 (8.79) | 0.62 / 0.49 / 0.89 / 0.92 |
  | HD 150293 (8.74) | 1.02 / 1.01 / 1.00 / 1.00 |
  | HD 150679 (7.32) | 0.22 / 0.32 / 0.59 / 0.80 |
  | HD 150998 (6.83) | 0.25 / 0.17 / 0.29 / 0.44 |
  | HD 151023 (8.47) | 0.55 / 0.54 / no value / no value |
  | HD 151086 (8.68) | 0.55 / 0.49 / 0.92 / 0.92 |

  For comparison, the sky stage removed 0.6% of Vega's total flux (SPE-01).

  Types (catalog type: no subtraction, then pooled-median sky, then lower-of-two-strips sky; steps from the catalog type in brackets):

  | Star | Catalog | No sky | Pooled median | Lower of two |
  | --- | --- | --- | --- | --- |
  | BD+36 2764 | K0 | M2V (12) | K0V, RMS 0.084 (0) | K0V, RMS 0.07 (0) |
  | BD+36 2775 | K5 | M2V (7) | K3V, 0.19 (2) | K4V, 0.17 (1) |
  | HD 151086 | K2 | M1V (9) | G8V, 0.12 (4) | K0V, 0.11 (2) |
  | HD 150998 | K2 | M0V (8) | K5V, 0.13 (3) | K5V, 0.13 (3) |
  | HD 151023 | K0 | K2V, 0.105 (2) | K2V, 0.053 (2) | K2V, 0.05 (2) |
  | HD 150679 | A2 | G0V (18) | A7V, 0.081 (5) | A7V, 0.08 (5) |
  | HD 150293 | K0 | M1V (11) | Unknown | M5V, 0.76 (15) |

  Mean steps from the catalog type over the six stars that extract: pooled median 2.67, lower of two strips 2.17, pooled 25th percentile 2.17. HD 150293 fails with either estimator: all of its spectrum is removed as background. It sits at x = 85 px, near the left edge, and the trail is probably not being followed; this is not a sky-estimator problem and was not resolved.

  In the same frame, the residual of each corrected spectrum divided by its catalog-type reference was within about 6% of 1.00 at every wavelength for the bright A standards (Vega, the second star of the Alcor pair, g UMa). For six K stars it was 0.6 to 0.8 at 4200 to 6000 Å, about 1.0 at 6000 to 6800 Å, 1.4 to 1.7 at 6960 to 7700 Å and about 2.0 at 7720 to 8000 Å (spread 0.14 to 0.38), and 3.3 at 7720 to 8000 Å for HD 150679.
- **Verdict:** Not judged.
- **Limits:** One frame and seven stars; treat as provisional. The record compares a pooled median and the lower of the two strip medians. The pipeline now takes the mean of both strips and drops a strip only when it is brighter than noise allows (SPE-03); that rule was not run on this frame. Spectra stored before the sky stage existed must be re-extracted from the images, not only recomputed.
- **To tune for your setup:** Leave subtraction on. If faint stars still come out too red, check `contaminated_sky_fraction` and the strip placement (SPE-01), and re-run steps 2 to 4.
- **Regenerate with:** No script; measured by hand on 2026-09-19.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_sky_background_subtraction.py`.
- **Raw record:** [`documentation/evidence/k_star_sky_investigation_20260919.json`](../../evidence/k_star_sky_investigation_20260919.json).

### SPE-03

**The sky estimator: mean of both strips, with a contamination test**

- **Claim:** On simulated 10-pixel strips of normal noise, the mean-of-both rule reads clean sky 0.30 ADU low at 13 ADU of noise per pixel, against 2.6 ADU low (about 0.2 of one pixel's noise) for always taking the lower strip median. With the pooled-noise floor, about 4% of clean steps are wrongly called contaminated (about 11% without it), while a strip half filled by a neighbor's trail is still flagged in most cases.
- **Settings it supports:**
  - code constant `SKY_CONTAMINATION_SIGMA` = 3.0 in `astrometricslib/pipelines/spectroscopy/pre_processing/spectrum_extractor.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_CONTAMINATION_SIGMA -->
  - code constant `SKY_POOLED_NOISE_FLOOR` = 0.75 in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_POOLED_NOISE_FLOOR -->
- **Status:** Partly measured. The estimator's bias and false-positive rate are simulated only. The sky level itself was checked on four real stacks on 2026-12-07 (the sky bias check below, Measured).
- **Data you need:** None for the simulation. For a real-data check, spectral stacks with isolated stars (clean sky on both sides) and stars with a neighbor's trail beside them.
- **Procedure:**
  1. Simulate many cross-sections of pure sky noise and run `measure_sky` (internal) on each.
  2. The bias is the mean of the returned levels minus the true sky. The false-positive rate is the share of clean readings whose mode ends in `_contaminated`.
  3. Add a bright stripe to half of one strip and count how often that strip is dropped.
  4. On real data, read `extraction_diagnostics.contaminated_sky_fraction` of the calibrated result for isolated stars.

  ```python
  from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import measure_sky  # internal

  rng = np.random.default_rng(1)
  levels, modes = [], []
  for _ in range(5000):
      cross_section = rng.normal(100.0, 13.0, 61)  # sky 100 ADU, 13 ADU noise per pixel
      reading = measure_sky(cross_section, aperture_center=30.0, aperture_half_width=4.0)
      levels.append(reading.level_per_pixel)
      modes.append(reading.mode)
  print(np.mean(levels) - 100.0, np.mean([m.endswith("_contaminated") for m in modes]))
  ```

- **Acceptance criterion:** A bias near zero, a false-positive rate of a few percent, and `contaminated_sky_fraction` at a few percent on real isolated stars.
- **What to look at:** The bias in ADU (near zero is good; a negative bias leaves sky in a faint star's total) and the false-positive rate (a few percent is expected; much more means the noise floor is too low). On real isolated stars, `contaminated_sky_fraction` should stay at a few percent.
- **Our result:** Simulated 2026-10-10: 10-pixel strips of normal noise, 13 ADU per pixel. Mean-of-both rule: bias -0.30 ADU. Lower of two medians: -2.6 ADU. Clean steps flagged as contaminated: about 11% with the lower of the two strip scatters as the noise, about 4% with the 0.75 pooled floor.

  Sky bias check (Measured), 2026-12-07, scratch copy of the library, ASI533MM stacks of Vega, M 13, M 27 and M 57. The median of box minus sky in empty boxes (boxes with no star trail) is +0.08 to +0.16 of the robust sigma, so the sky is not over-subtracted (a small positive value means a little sky is left in). A trail with a real profile, injected into the stacks, is recovered to -0.4% of its flux. The band sky matches a far sky to 0.02e-6 per pixel (Vega). The mean of 28 steps scatters 1.7 to 2.5 times what independent per-step errors imply.

  Scatter of a window mean against independent steps: the scatter of the mean of L consecutive empty-box steps, divided by sqrt(L) times the single-step scatter (series of 200 steps, outliers clipped), as the range over Vega, M 13, M 57 and M 27.

  | Window length L (steps) | Inflation over independent steps |
  | --- | --- |
  | 2 | 1.13 to 1.22 |
  | 5 | 1.29 to 1.58 |
  | 12 | 1.37 to 1.83 |
  | 28 | 1.44 to 1.91 |
  | 60 | 1.50 to 1.92 |

  The factor rises quickly to about 12 steps and then slowly, which a correlation between neighboring steps alone would not give. The single-step scatter is about 1.22 times `FLUX_ERR` for Vega and M 13 (M 57 and M 27 have no capture to compare), so a window of 28 steps scatters about 1.8 to 1.9 times what `FLUX_ERR` implies on those two. `FLUX_ERR` is the error of one step and ignores the correlation along the trail.

  What this means for the tests, shown in simulation with correlated noise (window inflation 1.5 to 1.9, and 2.6 for the feature test): the feature verdicts, which are calibrated on the spectrum's own control windows ([SPE-24](#spe-24)), call "detected" in 0.59% of pure-noise features with white noise and 0.62% to 0.84% with correlated noise, so they do not over-state. The emission-line significance, which inflates its noise by the lag-1 correlation of the residuals ([SPE-25](#spe-25)), has a standard deviation below 1 and no false "detected" line; its 3σ "unclear" share rises from 0.14% (white) to 1.14% (inflation 2.5). The equivalent-width error ([SPE-23](#spe-23)), the classifier chi-square, the Gaia XP slope error and the noise summaries add steps as if independent, so they are too small by up to this factor. None of them decides a verdict; they are report-only.
- **Verdict:** Not judged.
- **Limits:** Simulation only, with normal (Gaussian) noise. Real sky has hot pixels, gradients and faint unresolved stars. The 2026-12-07 check covers four ASI533MM stacks with one telescope and grating, and it does not test the contamination rule. The window table is measured on empty boxes, so it holds for sky noise, not for a star's own light.
- **To tune for your setup:** If isolated stars show a high `contaminated_sky_fraction`, raise `SKY_CONTAMINATION_SIGMA` or the noise floor. If known neighbors are not caught, lower them. Re-run the simulation and the real-data check.
- **Regenerate with:** No script in the repository. The 2026-10-10 numbers were simulated by hand. The 2026-12-07 check was run with scripts kept outside the repository, in `~/.cache/astrometrics/realcheck230/sky234` (sky bias) and `~/.cache/astrometrics/realcheck230/winerr234` (window scatter and the simulations).
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_sky_estimate_bias.py` (`test_the_recovered_sky_is_within_half_an_adu_of_the_truth`, `test_a_faint_trail_is_not_read_bright_by_an_under_subtracted_sky`, `test_a_bright_neighbour_in_the_upper_band_leaves_the_sky_at_the_truth`, `test_a_clean_frame_uses_both_bands_for_most_readings`).
- **Raw record:** None kept.

### SPE-04

**Smoothing the trail width before it sets the box**

- **Claim:** A box that follows each step's fitted width directly changes size by a whole pixel and makes the extracted brightness jump by about 2%. A running median over 61 steps removes those jumps and still follows the real change of width along the trail, which on Vega is from 1.2 px at 4200 Å to 1.9 px at 5000 Å over about 400 steps of a 563-step trail.
- **Settings it supports:**
  - code constant `APERTURE_SIGMA_SMOOTHING_STEPS` = 61 in `astrometricslib/pipelines/spectroscopy/pre_processing/spectrum_extractor.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.APERTURE_SIGMA_SMOOTHING_STEPS -->
  - code constant `APERTURE_SIGMA_MULTIPLIER` = 2.5 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.APERTURE_SIGMA_MULTIPLIER -->
  - code constant `EXTRACTION_RADIUS_PX` (10 px on the reference setup, 1.47 trail widths) in `astrometricslib/utilities/spectroscopy_models.py`. Relation: sanity check only. <!-- impl: astrometricslib.utilities.spectroscopy_models.EXTRACTION_RADIUS_PX -->
- **Status:** Partly measured. The jumps are shown on synthetic frames and the width change on one real trail; 61 itself was chosen by judgment, not tuned.
- **Data you need:** A spectral stack of a bright star with a well-traced trail.
- **Procedure:**
  1. Take the raw extraction and its `trail_width_px` (the fitted sigma at each step).
  2. Look at how the fitted width changes along the trail and how noisy it is from step to step.
  3. Set `spectrum_extractor.APERTURE_SIGMA_SMOOTHING_STEPS` (internal) to 1 and to 61, extract again, and compare the step-to-step scatter of the brightness about a smooth curve.

  ```python
  from scipy.ndimage import median_filter

  from astrometricslib.pipelines.spectroscopy.pre_processing import spectrum_extractor  # internal

  for steps in (1, 61):
      spectrum_extractor.APERTURE_SIGMA_SMOOTHING_STEPS = steps
      raw = SpectroscopyPipeline().process_image(AstrometricsImage("stack.fits"), target_stars=[(x0, y0)])[0]
      counts = np.asarray(raw["intensities"])
      print(steps, np.nanstd(counts / median_filter(counts, 15) - 1.0))
  ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The relative scatter of the brightness about its smooth curve (a fraction; lower is steadier). Unsmoothed widths give sharp steps; smoothed ones should not. The fitted width itself (pixels) should change slowly over hundreds of steps.
- **Our result:** Vega's trail: 563 steps; fitted sigma 1.2 px at 4200 Å rising to 1.9 px at 5000 Å over about 400 steps. Synthetic frames (bright trail, sigma 1.78 px, about 0.6% noise per column): an unsmoothed box gives steps of about 2%; the smoothed box gives a flat continuum.
- **Verdict:** Not judged.
- **Limits:** The window length was not swept. A trail whose width changes faster than over about 60 steps (a very short trail) would be followed less well.
- **To tune for your setup:** For a much shorter trail, lower the window toward a tenth of the trail's length. Re-run the comparison above.
- **Regenerate with:** No script. The Vega width numbers were read by hand from the stored trail width.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_extraction_aperture_stability.py`.
- **Raw record:** None kept.

### SPE-05

**Resolution element from the trail width, and the 45 Å fallback**

- **Claim:** On Vega's stack the trail's cross-section gives a blur of 35 to 43 Å across the middle of the spectrum (about 40 Å at 5000 Å), and the estimator gives 43.3 Å for the whole trail. The fixed fallback of 45 Å sits inside both this and the zero-order image width (48 to 49 Å). Vega's classification score barely changes between 30, 43.3 and 45 Å.
- **Settings it supports:**
  - code constant `FALLBACK_RESOLUTION_ELEMENT_ANGSTROM` = 45.0 in `astrometricslib/pipelines/spectroscopy/pre_processing/spectral_resolution.py`. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.FALLBACK_RESOLUTION_ELEMENT_ANGSTROM -->
  - code constant `MINIMUM_FITTED_TRAIL_WIDTH_FRACTION` = 0.5 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.MINIMUM_FITTED_TRAIL_WIDTH_FRACTION -->
- **Status:** Partly measured. One star on one stack.
- **Data you need:** A spectral stack of a bright A-type star (strong Balmer lines) with a traced extraction, and a stored instrument response for the classification part.
- **Procedure:**
  1. Take the raw extraction and pass its wavelengths and `trail_width_px` to `estimate_resolution_element_angstrom` (internal) and `estimate_resolution_profile` (internal).
  2. To test robustness, set a random share of the widths to zero (failed fits) and estimate again.
  3. Classify the calibrated result's response-corrected spectrum with `classify_spectral_type` (internal) at several blur widths.

  ```python
  from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (  # internal
      estimate_resolution_element_angstrom,
      estimate_resolution_profile,
  )
  from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
      classify_spectral_type,
  )  # internal

  print(estimate_resolution_element_angstrom(wavelength, raw["trail_width_px"]))
  print(estimate_resolution_profile(wavelength, raw["trail_width_px"]))
  for width in (30.0, 45.0):
      result = classify_spectral_type(
          np.asarray(spectrum.wavelengths_angstrom),
          np.asarray(spectrum.response_corrected_intensities),
          resolution_element_angstrom=width,
      )
      print(width, result["spectral_type"], result["classification_rms"])
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.estimate_resolution_element_angstrom -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.estimate_resolution_profile -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier.classify_spectral_type -->
- **Acceptance criterion:** The resolution element agrees with the zero-order width converted to Å and moves little when a third to a half of the fits fail.
- **What to look at:** The resolution element, a FWHM in Å. It should agree with the zero-order width converted to Å and should not move much when a third to a half of the fits fail. The classification RMS (relative RMS, lower is closer) should change little across nearby widths.
- **Our result:** Vega master stack (140 frames, vertical dispersion, traced extraction, sky subtraction on), 2026-09-19. Instrument: 3.76 µm pixels, 200 lines/mm grating, grating distance fitted then at 16.54 mm. Dispersion: 11.37 Å/px (small-angle formula), 10.96 to 11.24 Å/px (instrument model), 11.04 Å/px (median sample spacing).

  | Measure | Value |
  | --- | --- |
  | Zero-order FWHM | 4.39 px (x), 4.45 px (y), about 48 to 49 Å; the peak is the frame maximum and may be saturated, which would overestimate |
  | Trail FWHM by band (px) | 3800 to 4200: 6.6; 4200 to 4600: 2.57; 4600 to 5000: 3.81; 5000 to 5500: 3.86; 5500 to 6000: 3.41; 6000 to 6600: 3.15; 6600 to 7200: 3.32; 7200 to 8000: 4.61 |
  | Trail blur, middle bands | 35 to 43 Å |
  | Estimator on the whole trail | 563 samples, all fitted; median sigma 1.666 px, FWHM 3.92 px, 43.3 Å |
  | Estimator on parts | blue half below 6000 Å 41.1 Å; red half 51.7 Å; 4600 to 7200 Å 37.8 Å |
  | Random fit failures | 30% failed: 43.8 Å; 50%: 43.5 Å; 60% and 80%: no estimate |
  | Template blur that matches Vega's line depths | H-alpha 60 Å, H-beta 60 Å, H-gamma 45 to 50 Å, H-delta 30 Å |
  | Vega's observed depths | H-alpha 5.1%, H-beta 8.7%, H-gamma 12.8%, H-delta 23.3% |
  | A0V template depths at 30 Å blur | 14.3, 19.4, 20.0, 21.7% |
  | A0V template depths at 45 Å blur | 10.4, 14.3, 13.4, 14.2% |
  | Template pairs with a dip of at least 1% (of 272) | 210 at 30 Å (median depth 7.6%); 189 at 45 Å (5.7%) |
  | Vega classification RMS (A0V) | 0.0843 at 30 Å; 0.0774 at 45 Å; 0.0781 at 43.3 Å |
  | Change of the re-derived response's shape against the stored one | 0.37% at 30 Å, 0.39% at 45 Å, 0.38% at 43.3 Å |

  The value used before 45 Å was 30 Å. It was never measured: it came from assuming a resolving power of about 150, and it made the expected line depths too deep (H-beta 19% instead of 14%).
- **Verdict:** Not judged.
- **Limits:** One star on one stack. The estimate assumes a round star image, so the width across the trail equals the blur along it. The pixel size and grating fix only the Å per pixel; the blur depends on seeing and focus.
- **To tune for your setup:** Measure your own trail width this way and set the fallback near it. Re-run the classification check at the new value.
- **Regenerate with:** No script; measured by hand on 2026-09-19.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_spectral_resolution.py`.
- **Raw record:** [`documentation/evidence/spectral_resolution_estimate_vega_20260919.json`](../../evidence/spectral_resolution_estimate_vega_20260919.json).

### SPE-06

**The stored line-spread profile**

- **Claim:** The Gaussian blur that makes each catalog-type reference spectrum match the observed line depths of three bright stars grows from about 45 Å near 4400 Å to 148 Å at H-alpha. Between those, it follows a straight line of 119 Å plus 27 Å per 1000 Å about 5500 Å. Above about 4400 Å it is wider than the trail width.
- **Settings it supports:**
  - data file `astrometricslib/pipelines/spectroscopy/data/line_spread_zwo_asi_533mm_pro.json` (42, 45, 102, 110, 130, 148 and 148 Å at 4200, 4400, 4861, 5175, 5893, 6563 and 9000 Å), read by `load_line_spread_profile`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.load_line_spread_profile -->
- **Status:** Partly measured. Three stars, one setup; the values below 4400 Å come from trail widths and the value beyond 6563 Å is held constant because nothing was measured there.
- **Data you need:** Spectral stacks of three or more bright stars of well-known type from one night and one focus setting, covering lines across the spectrum (Balmer lines, Mg b, Na D). Cool stars give Mg b and Na D; hot stars give the Balmer lines. Hold out a few more stars to check the result.
- **Procedure:**
  1. Take each star's calibrated result.
  2. For each line and each trial blur width, blur the star's catalog-type reference with `blurred_reference_spectrum` (internal) and measure the depth of the line in the reference and in the observed spectrum with `measure_local_dip_depth` (internal).
  3. Keep the width at which the two depths agree. Fit a smooth curve through the widths of all stars and lines.
  4. On the held-out stars, read `measured_vs_stored_line_spread_ratio_halpha` from checkpoint 1.

  ```python
  from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
      blurred_reference_spectrum,
  )  # internal
  from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
      measure_local_dip_depth,
  )  # internal

  observed_wl = np.asarray(spectrum.wavelengths_angstrom)
  observed = np.asarray(spectrum.response_corrected_intensities)
  for line in (4861.0, 5175.0, 5893.0, 6563.0):
      for width in np.arange(30.0, 200.0, 5.0):
          ref_wl, ref = blurred_reference_spectrum(
              catalog_type, resolution_element_angstrom=width
          )  # e.g. "K0III"
          ref_depth = measure_local_dip_depth(ref_wl, ref, line, 0.5 * width, width)
          obs_depth = measure_local_dip_depth(observed_wl, observed, line, 0.5 * width, width)
          print(line, width, ref_depth, obs_depth)
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier.blurred_reference_spectrum -->
- **Acceptance criterion:** On held-out stars, the H-alpha ratio of measured to stored blur is near 1.
- **What to look at:** The blur width (FWHM, Å) at which reference and observed depths match, for each line. A smooth rise toward the red is expected for a grating in a converging beam. On held-out stars, the H-alpha ratio of measured to stored blur should be near 1.
- **Our result:** Fitted 2026-09-26 to the Balmer, Mg b and Na D line depths of Schedar, Mirach and Mirfak (frames of 2026-09-25, Star Analyzer 200 on the Apertura 75Q). Vega, Albireo B, Deneb and Albireo A were held out. Vega's H-gamma at 4340 Å needed 41 Å, where the trail says 36 to 45 Å. Focuser temperature 18 to 22 °C across the stars.
- **Verdict:** Not judged.
- **Limits:** A fit to line depths may include scattered light that the trail width does not see. A star whose true line strength differs from its catalog-type template (luminosity class, metal content) biases the width. One setup only.
- **To tune for your setup:** Refit after any change of focus, optics or grating. Until then, the option `SpectroscopyPipeline(config, use_measured_line_spread=True)` blurs with each spectrum's own trail-width profile instead (design estimate; see the table below).
- **Regenerate with:** No script; fitted by hand on 2026-09-26.
- **Guarded by tests:** `test_the_stored_line_spread_grows_toward_the_red_and_is_found_by_camera` in `astrometricslib/pipelines/spectroscopy/test/test_spectral_resolution.py` (checks the file, not the fit).
- **Raw record:** None kept.

### SPE-07

**The per-sample error model**

- **Claim:** On one small synthetic frame, the reported 1σ error of each sample matches the scatter over many noise realizations. The median ratio of reported error to measured scatter is 1.00 for the flare-mask extraction with sky subtraction, 0.97 for the dispersion-line extraction and 0.96 for the traced dispersion-line extraction. The traced flare-mask extraction scatters more than its errors (median ratio 0.73, and 0.2 at the 5th percentile of the samples). The `+ 1.4` and `+ 0.4` terms of the small-sample median variance match a simulation to about 1%.
- **Settings it supports:**
  - code constants `MEDIAN_VARIANCE_EVEN_OFFSET` = 1.4 and `MEDIAN_VARIANCE_ODD_OFFSET` = 0.4 in `astrometricslib/pipelines/spectroscopy/pre_processing/intensity_variance.py`. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.MEDIAN_VARIANCE_EVEN_OFFSET --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.MEDIAN_VARIANCE_ODD_OFFSET -->
  - the noise model `PixelNoiseModel` in the same file. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.PixelNoiseModel -->
- **Status:** Partly measured. Synthetic frames only.
- **Data you need:** Ten or more single (unstacked) frames of one bright star, same exposure, taken close together, with the camera's gain and read noise in its profile or the `EGAIN` and `RDNOISE` header cards.
- **Procedure:**
  1. Run the calibrated result on each frame separately.
  2. Put every frame's spectrum on one wavelength grid.
  3. Compare the scatter between frames at each wavelength with the median reported error.

  ```python
  grid = np.arange(4200.0, 8000.0, 11.0)
  values, errors = [], []
  for path in frame_paths:
      context = AstrometryPipeline().detect_stars(path)
      context.stellar_objects = [select_standard_star(context.stellar_objects, context.image.data.shape)]
      result = SpectroscopyPipeline().process(context, limit=1)[0].spectroscopy
      wl = np.asarray(result.wavelengths_angstrom)
      values.append(np.interp(grid, wl, result.intensities))
      errors.append(np.interp(grid, wl, result.intensity_errors))
  ratio = np.median(errors, axis=0) / np.std(values, axis=0, ddof=1)
  print(np.median(ratio))
  ```

- **Acceptance criterion:** The ratio of reported error to measured scatter is near 1.
- **What to look at:** The ratio of reported error to measured scatter, unitless. Near 1 means the errors are right. Below 1 means the errors are too small (the data scatter more than they say); above 1, too large. Seeing and pointing change between real frames, so a real ratio somewhat below 1 is expected.
- **Our result:** One small synthetic frame. Flare-mask with sky subtraction: 1.00 (200 realizations). Dispersion line: 0.97. Traced dispersion line: 0.96 (60 realizations). Traced flare mask: 0.73 median and 0.2 at the 5th percentile (200 realizations). Its box switched between the fitted width and the fixed fallback width from one realization to the next, because the width fit fails in about 40% of the steps on that small frame.
- **Verdict:** Not judged.
- **Limits:** Synthetic frames only. The model leaves out the covariance between neighboring samples, the errors of the QE curve and the instrument response, the error of the neighbor-wing subtraction, and the scatter from the traced box moving between exposures.
- **To tune for your setup:** Nothing to tune directly. If the real ratio is far below 1, check the gain and read noise in the camera profile (the checkpoint 1 flags `gain_assumed` and `read_noise_assumed`).
- **Regenerate with:** No script. The traced flare-mask ratio of 0.73 is not asserted by a test; it was measured by hand.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_intensity_variance.py`: `test_flare_mask_errors_match_the_scatter_over_200_noise_realizations`, `test_dispersion_line_errors_match_the_scatter_between_columns`, `test_traced_dispersion_line_errors_match_the_scatter`, `test_median_variance_factor_matches_a_simulation`.
- **Raw record:** None kept.

### SPE-08

**Variance where the stacker rejected frames**

- **Claim:** On real stacks the rejection map raises the variance of the brightest pixels (the star and its trail) by a factor of 1.02 to 1.28 for most targets, and by up to 1.48. Without the map, the reported variance of those stacks is too small by 21 to 32% (the errors by 11 to 18%). On simulated stacks that lost frames, the model with the map recovers the known variance to 1%, and the model without it reports under 70% of it.
- **Settings it supports:**
  - the use of the stack's rejection map (`<stem>_RejMap.fits`) through `find_rejection_map` and `rejection_variance_scale` in `astrometricslib/pipelines/spectroscopy/pre_processing/intensity_variance.py` (no tuned value). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.find_rejection_map --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.rejection_variance_scale -->
- **Status:** Measured. 19 real spectral stacks and a simulation.
- **Data you need:** Spectral stacks made by Siril with their rejection maps beside them, and the `STACKCNT` header card.
- **Procedure:**
  1. Find the rejection map with `find_rejection_map` (internal).
  2. Turn its rejected fractions into variance factors with `rejection_variance_scale` (internal).
  3. Average the factor over the brightest pixels of the stack.

  ```python
  from astropy.io import fits

  from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (  # internal
      find_rejection_map,
      rejection_variance_scale,
  )

  stack = fits.getdata("stack.fits", memmap=False)
  frames = int(fits.getheader("stack.fits")["STACKCNT"])
  rejected = fits.getdata(find_rejection_map("stack.fits"), memmap=False)
  scale = rejection_variance_scale(rejected, frames)
  bright = stack > np.nanpercentile(stack, 99.9)
  print(np.mean(scale[bright]))
  ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The mean variance factor over the bright pixels (unitless, at least 1). Near 1, the map changes little. Well above 1, the errors without the map would be too small by the square root of that factor.
- **Our result:** 19 real spectral stacks, 2026-10-11. Most targets 1.02 to 1.28. Alnath 1.27, Vega 1.28, Arcturus 1.48; for these the variance without the map was too small by 21 to 32% (errors by 11 to 18%). Simulation: a 9-pixel cross-section of a 20-frame stack where even pixels kept 8 frames; the model with the map matches the known variance to 1%, the model without it reports under 70%.
- **Verdict:** Not judged.
- **Limits:** The sky term is not scaled, because it uses the scatter measured in the sky strips.
- **To tune for your setup:** Nothing to tune. Keep the rejection map next to the stack.
- **Regenerate with:** No script. The 19-stack survey: no script; measured by hand on 2026-10-11.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_intensity_variance.py`: `test_the_box_variance_follows_the_frames_each_pixel_kept`, `test_the_extractor_reports_more_variance_where_frames_were_rejected`, `test_a_rejection_map_is_found_beside_the_stack_and_its_processed_picture`.
- **Raw record:** None kept.

### SPE-09

**The two signal-to-noise estimates**

- **Claim:** On four synthetic frames run through the whole pipeline with the true gain and read noise, the ratio of the variance-based signal-to-noise to the post-hoc one (`snr_estimate_ratio`) was 1.0 to 1.8. The post-hoc estimate alone ranged from 29 to 69, and from 40 to 69 between two noise seeds of one frame with the traced extraction.
- **Settings it supports:**
  - the decision to report `median_snr_per_resolution_element`, `fraction_samples_snr_below_5` and `snr_estimate_ratio` without a limit (`summarize_spectrum_noise` in `astrometricslib/pipelines/spectroscopy/pre_processing/intensity_variance.py`). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.summarize_spectrum_noise -->
- **Status:** Partly measured. Four synthetic frames.
- **Data you need:** Spectral stacks of stars over a range of brightness, with known gain and read noise.
- **Procedure:**
  1. Take the calibrated result.
  2. Read the checkpoint 1 metrics.

  ```python
  checkpoint = next(c for c in spectrum.stage_quality if c.stage == "pre_processing")
  values = {m.name: m.value for m in checkpoint.metrics}
  print(values["signal_to_noise"], values["median_snr_per_resolution_element"], values["snr_estimate_ratio"])
  ```

- **Acceptance criterion:** `snr_estimate_ratio` is near 1.
- **What to look at:** `snr_estimate_ratio`, unitless. Near 1 means the two estimates agree. Far from 1 means either the gain or read noise in the model is wrong or the spectrum scatters for a reason the model does not include.
- **Our result:** Four synthetic frames: ratio 1.0 to 1.8; post-hoc estimate 29 to 69.
- **Verdict:** Not judged.
- **Limits:** The post-hoc estimate is itself noisy, so a ratio up to about 2 can come from it alone.
- **To tune for your setup:** Collect the ratio over many real spectra (the run summary keeps its median per run) before choosing a limit.
- **Regenerate with:** No script. The four-frame numbers: no script; measured by hand (date not recorded).
- **Guarded by tests:** `test_the_variance_estimate_agrees_with_the_post_hoc_estimate_on_noise` in `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_intensity_variance.py` (a flat synthetic spectrum, agreement to 20%).
- **Raw record:** None kept.

### SPE-10

**The minimum signal-to-noise for analyzing a spectrum**

- **Claim:** On 170 stored spectra, the two stars that are pure noise score 0.4 and 0.3, and the faintest real spectra score 0.9, 1.4 and 2.1, then 2.3 and 2.7 (median 3.8). A cut at 1.5 stops the same four faintest stars that an earlier cut of 2.0 stopped with an earlier estimator.
- **Settings it supports:**
  - code constant `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE` = 1.5 in `astrometricslib/pipelines/spectroscopy/processing/spectrum_signal.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.MINIMUM_SPECTRUM_SIGNAL_TO_NOISE -->
- **Status:** Partly measured. Only two pure-noise spectra exist in that set.
- **Data you need:** All stored spectra of a library, including some known to be pure noise (stars fainter than the frames can reach).
- **Procedure:** For every stored spectrum, call `estimate_spectrum_signal_to_noise` (internal) and sort the scores.

  ```python
  from astrometricslib import Astrometrics
  from astrometricslib.pipelines.spectroscopy.processing.spectrum_signal import (
      estimate_spectrum_signal_to_noise,
  )  # internal

  astrometrics = Astrometrics()
  for star in astrometrics.stars.query(has_spectra=True):
      s = star.spectroscopy
      print(
          star.id,
          estimate_spectrum_signal_to_noise(
              np.asarray(s.wavelengths_angstrom),
              np.asarray(s.intensities),
              s.resolution_element_angstrom or 45.0,
          ),
      )
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.estimate_spectrum_signal_to_noise -->
- **Acceptance criterion:** Pure-noise spectra fall below the cut and real ones above it, with a gap between them.
- **What to look at:** The signal-to-noise per resolution element (unitless). Pure-noise spectra should fall below the cut and real ones above it, with a gap between them.
- **Our result:** 170 spectra stored on 2026-09-25 (137 on 2026-09-21). Pure noise (Gaia DR3 2097952543255224448 and 2098050434148460544, magnitude 13.6 to 13.7, 79 to 81% of samples at or below zero): 0.4 and 0.3. Faintest real spectra: 0.9, 1.4, 2.1, 2.3, 2.7. Median 3.8. The earlier estimator scored the four faintest 0.5, 0.7, 1.2 and 1.9 and the next ones 2.6, 3.1 and 3.7; the current one reads about 0.66 of it on noisy spectra.
- **Verdict:** Not judged.
- **Limits:** Two pure-noise spectra. Not tested on a broad mix of faint stars.
- **To tune for your setup:** If your faint stars pass the cut but give meaningless types, raise it. Re-run the survey.
- **Regenerate with:** No script. The survey: no script; measured by hand on 2026-09-25.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_spectrum_signal_gate.py`.
- **Raw record:** None kept.

### SPE-11

**Line significance for the wavelength zero point**

- **Claim:** On synthetic noise-only spectra, no fake line reached 6 noise widths: 4 of 9000 trials reached 5.0 and the highest was 5.85. Real lines in a clean spectrum reach 20 or more. The hydrogen lines are also fitted together with one shared shift, so faint lines that fail alone still count. On 9000 noise-only spectra the joint fit was accepted once (limits 6 in total and 4 with the strongest line left out). On real A and F spectra degraded with added noise, the joint fit applied the right shift in 52% of trials at signal-to-noise 4 to 8 against 7% for single lines, with no wrong shift.
- **Settings it supports:**
  - code constant `MINIMUM_LINE_SIGNIFICANCE` = 6.0 in `astrometricslib/pipelines/spectroscopy/pre_processing/wavelength_zero_point.py`. Relation: derived from this entry. It also holds the joint hydrogen fit's total. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MINIMUM_LINE_SIGNIFICANCE -->
  - code constants `JOINT_REST_MINIMUM_SIGNIFICANCE` = 4.0, `LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE` = 2.0 and `LINE_AGREEMENT_MAXIMUM_SIGMAS` = 3.0 in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.JOINT_REST_MINIMUM_SIGNIFICANCE --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.LINE_CONTRIBUTION_MINIMUM_SIGNIFICANCE --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.LINE_AGREEMENT_MAXIMUM_SIGMAS -->
- **Status:** Partly measured. The false-alarm rates use synthetic noise only. The recovery rates use eight real A and F spectra with added noise. Neither was checked on real faint spectra, whose noise may be correlated. The allow-list rows for the three joint-fit limits stay in `automatic_not_measured.csv` until the status is decided.
- **Data you need:** None for the synthetic part. For the real part, calibrated results of stars over a range of brightness.
- **Procedure:**
  1. Set the module constant to 0 (internal) so that every best dip is returned, and run `measure_line` (internal) for each line in `ZERO_POINT_LINES` on many noise-only spectra.
  2. Record the largest significance. On real spectra, read `wavelength_zero_point.lines[i].significance` of the calibrated result. For the joint fit, call `fit_balmer_lines` (internal) on the same noise-only spectra with the Balmer lines and their line spreads, and count the spectra for which it returns a result. Then take real A or F spectra, add noise, shift the wavelengths by a known amount (0, ±10, ±25, ±50 Å) and compare `measure_wavelength_zero_point` with the single-line search.

  ```python
  from astrometricslib.pipelines.spectroscopy.pre_processing import wavelength_zero_point as zp  # internal

  zp.MINIMUM_LINE_SIGNIFICANCE = 0.0
  rng = np.random.default_rng(0)
  wl = np.arange(4000.0, 8000.0, 11.3)
  best = []
  for _ in range(1000):
      flux = 1000.0 + rng.normal(0.0, 20.0, wl.size)
      for line in zp.ZERO_POINT_LINES:
          found = zp.measure_line(wl, flux, line, 40.0)
          if found is not None:
              best.append(found.significance)
  print(np.max(best), np.mean(np.array(best) >= 6.0))
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.measure_line -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.ZERO_POINT_LINES -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.fit_balmer_lines -->
- **Acceptance criterion:** The cut sits clearly above the largest significance that noise alone reaches.
- **What to look at:** The largest significance (in noise widths) that noise alone reaches. The cut should sit clearly above it.
- **Our result:** 1500 flat trails with Poisson and read noise, line spread 40 Å (9000 trials): 4 reached 5.0, 1 reached 5.5 (5.85), none reached 6.0. 1000 sloped, curved continua with 2% white noise at 11.3 Å per sample with the stored line spread of 100 to 150 Å (6000 trials): 1 reached 5.0, none reached 6.0. Joint fit, 2026-11-29, 3000 spectra of each kind (flat, sloped, correlated 3% noise) on the 3800 to 10000 Å grid: accepted 1, 0 and 0 times at 6 and 4. It was accepted 1, 0 and 5 times at 5 and 3.5, 2, 2 and 20 at 4.5 and 3, and 8, 9 and 48 at 4 and 2.5. The one hit was H-gamma and H-beta at 4.3 and 4.5 noise widths with the same 32 Å shift. Those runs used the stored line spread of 42 to 148 Å as the dip width. With 4.5 in place of 4 for the leftover test: 0, 0 and 0. Recovery on 8 real A and F spectra (Vega, Mizar B, Alcor, Stella Ludoviciana, HD 172741, HD 171872, HD 189657, 14 Vul) with added white noise (8 draws per level) and the shifts above, applied / right within 10 Å, single lines against the joint fit at 4.0 (4.5 in brackets): signal-to-noise 2 to 4: 0 / 0 against 8.6 / 8.3 (6.3 / 6.2); 4 to 8: 6.8 / 6.6 against 55.2 / 51.7 (50.6 / 47.7); 8 to 16: 32.7 / 32.3 against 82.6 / 78.8 (78.6 / 75.4); 16 to 40: 40.5 / 40.5 against 80.8 / 78.2 (77.2 / 75.1); over 40: 63.1 / 63.1 against 85.3 / 84.1 (83.7 / 82.5). No shift was wrong by more than 20 Å in any bin. At 4 to 40 and a 50 Å shift the joint fit applied 63.9% (54.3% right) against 10.6% for single lines. The limit of 4 is kept: 4.5 costs 3 to 5 points of recovery.

  Width, emission and O2 A band, 2026-11-29 (issue #212). Cause: the fit used the stored line spread (42 Å at H-delta, 102 at H-beta, 148 at H-alpha) and not the blur the run measured (26 to 70 Å). On the stored spectra of both libraries that put the fitted centers about 10 Å too far red at H-beta and 18 Å at H-alpha. Fits at the measured width and a width-free peak estimator agree within 1 Å. Applied shifts were often the wrong sign: Mizar B applied +17.5 Å, residual -13 to -15 Å; Vega +4.2 Å, residual -10 to -13 Å. The fit now uses the spectrum's own measured line spread (`measure_line_spread`), the side bands included, and the stored profile only when there is none. The O2 A band (rest 7605 Å) is no longer an anchor: across 10 spectra its center sat +15.3 ± 3.4 Å (median 15.7, range 2 to 40) above the star's own Balmer-line trend extrapolated to 7605 Å, and the blurred band's center moves with the blur (7609 to 7620 Å). A Be star shows hydrogen peaks, so the joint fit is also made for peaks, and the fit with the larger total is kept. Gamma Cas peaks, matched width: H-alpha -22.1 ± 1.5 Å, H-beta -21.6 ± 3.4 Å. No scale (stretch) term was added: the stretch is not established (-2 to -5 Å per 1000 Å, sign depends on the width).

  Noise-only false alarms at measured widths of 27, 45 and 70 Å, 2000 spectra of each kind, limits 6 and 4. Flat and sloped: no dip, peak or joint fit accepted. Correlated 3% noise: dips 0, 3 and 5, peaks 0, 3 and 3 (at 27, 45 and 70 Å), so 0, 6 and 8 spectra of 2000 got a joint shift; with 4.5 in place of 4: 0, 1 and 4. The earlier runs at the stored widths had none in 3000. Single lines on correlated noise: 23, 32 and 38 of 2000 (1.2 to 1.9%) against 8 of 1000 at the stored widths. The limits are kept (see the Limits below).

  Injection recovery against the injected shift, synthetic A-star spectra (Vega's continuum shape, Lorentzian-wing hydrogen lines, blur 27 and 60 Å, shifts -20, -10, 0 and +10 Å, 80 noise draws each). Per-sample signal-to-noise 200, 100, 50, 25 and 12. Bias in Å, recovered minus injected, stored width against measured width. Blur 27 Å: +1.2 / -0.03, +0.9 / -0.01, +0.7 / -0.06, +0.5 / -0.14 and -0.2 / -0.4. Blur 60 Å: +1.6 / -0.2, +1.3 / -0.3, +1.1 / +0.1, +0.9 / +0.05 and +1.0 / +1.0. Right within 5 Å (share of trials), stored / measured: blur 27 Å at 25 and 12: 96.6% / 97.8% and 52.2% / 40.6%; blur 60 Å at 50, 25 and 12: 96.6% / 99.1%, 75.3% / 83.1% and 13.8% / 18.4%; all others 99.4% or more. More than 10 Å wrong, blur 60 Å at 25 and 12: 3.1% / 0% and 6.9% / 5.9%. The synthetic bias is small because Vega's smooth continuum has none of the structure that biases real spectra.

  Injection on real spectra: 40 stored spectra (38 stars) of both libraries whose matched-width fit was applied (of 762 with a measured line spread), shifted by -15, 0 and +15 Å, with white noise of 0, 0.01, 0.02, 0.04 and 0.08 of the flux added (3 draws). Truth is the matched-width offset plus the shift, so this shows the effect of the width and not the absolute accuracy. Bias, stored / measured width: +5.0 / -0.1 Å with no added noise, +4.9 / +0.1, +4.8 / +0.4, +5.1 / +2.2 and +4.3 / +3.2 with the noise. Right within 5 Å: 42.5% / 83.3% with no added noise, then 40% / 76%, 41% / 63%, 36% / 49% and 16% / 15%. Wrong by over 10 Å: 6.7% / 0.8% with no added noise and 5 to 10% / 2 to 4% with it. The measured width applies less often at 0.08 (23% against 34%).
- **Verdict:** Not judged.
- **Limits:** Synthetic white or Poisson noise. Real spectra have correlated noise and response errors. The joint-fit recovery uses eight spectra and white added noise, not faint real stars. The shift's error is a little low for faint spectra (pull 1.3 against 1.0). The stored line spread is 42 Å at H-delta by extension of its first value. The false-alarm test at measured widths uses strongly correlated synthetic noise (lag-1 correlation about 0.6); the rate on real faint spectra is not known, and the joint fit's rate there (0.3 to 0.4% at 45 and 70 Å) is higher than at the stored widths. The search covers plus or minus one measured line spread (27 to 70 Å), so a true offset over about 27 Å is no longer found in a sharp run. The emission fit gives the bump's peak, which a Be star's disc can move by a few Å (not measured). The width test on real spectra takes its truth from the same estimator.
- **To tune for your setup:** If real noise-only stretches reach 6, raise the cut.
- **Regenerate with:** No script. The trial counts: no script; simulated by hand (date not recorded).
- **Guarded by tests:** `test_a_noise_only_spectrum_finds_no_lines`, `test_a_25_angstrom_zero_point_error_with_three_lines_is_corrected`, `test_the_run_s_own_blur_removes_the_bias_of_the_camera_profile_width`, `test_the_pipeline_fits_the_zero_point_at_the_spectrum_s_own_blur`, `test_the_oxygen_a_band_is_not_a_zero_point_line` and `test_a_deep_oxygen_a_band_alone_gives_no_zero_point` in `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_wavelength_zero_point.py`, and `test_a_faint_a_star_gives_the_shift_though_no_line_passes_alone`, `test_a_noise_bump_near_h_beta_no_longer_gives_a_big_offset`, `test_a_cool_star_is_measured_from_its_metal_lines`, `test_noise_alone_gives_no_hydrogen_shift`, `test_a_be_star_gives_its_shift_from_the_emission_peaks`, `test_one_emission_peak_alone_is_not_a_shift`, `test_an_ordinary_a_star_still_gives_dips_not_peaks` and `test_noise_alone_gives_no_emission_shift` in `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_joint_balmer_fit.py`.
- **Raw record:** None kept.

### SPE-12

**Fitting the grating distance (wavelength calibration)**

- **Claim:** On synthetic frames with Balmer lines at known positions, the calibration tuner recovers each line to 0.5 px and the grating-to-sensor distance to 1%, whether or not leading samples were dropped. A noisy frame gives at most 12 candidate dips, including the three true lines, and finishes in under 10 s. Refined dip centers bring the fitted distance within 0.02% of the truth. Each flare-mask sample distance lands within 0.01 px of the true distance. On the real Vega stack, the fit left an RMS error of 0.42 nm over H-beta, H-gamma and H-delta.
- **Settings it supports:**
  - the fit's rejection tolerance of 10 nm RMS (a literal in `SpectroscopyCalibrationTuner._fit_grating_distance`, `astrometricslib/pipelines/spectroscopy/utilities/calibration_tuner.py`). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner.SpectroscopyCalibrationTuner._fit_grating_distance -->
  - code constant `_MAX_DIP_CANDIDATES` = 12 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._MAX_DIP_CANDIDATES -->
  - code constant `SPECTRUM_SMOOTHING_WINDOW_ANGSTROM` (5 samples on the reference setup, 1.32 resolution elements; odd number of samples at the run's dispersion) in `astrometricslib/pipelines/spectroscopy/pre_processing/spectrum_calibrator.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_calibrator.SPECTRUM_SMOOTHING_WINDOW_ANGSTROM -->
  - the result is written to config key `[Observatory.Camera.<camera name>] grating_distance_mm` (fallback 0, which the pipeline reports as a missing hardware setting; 16.49 in the example config for the ASI 533MM Pro). Relation: derived from this entry.
- **Status:** Partly measured. The accuracy claims are synthetic; the one real fit was made with an earlier version of the extraction (see the first validation campaign, [index.md](index.md#6-validation-sessions) Section 6).
- **Data you need:** A spectral stack of a bright A-type star with strong Balmer lines (Vega is ideal), its trail unsaturated, and the zero-order position if the star is not the one nearest the frame center.
- **Procedure:**
  1. Back up the config file: the tuner writes the fitted distance into it.
  2. Run the tuner with the internal function that `scripts/run_empirical_validation.py` calls, and read the RMS error and the per-line deviations.

  ```python
  from astrometricslib import Astrometrics
  from astrometricslib._internal.processing_scripts import tune_spectroscopy_calibration  # internal

  summary = tune_spectroscopy_calibration(
      Astrometrics().processing, "vega_stack.fits", camera_id="ZWO ASI 533MM Pro"
  )
  print(summary.rms_error_nm)
  ```
  <!-- impl: astrometricslib.api.script_calls.tune_spectroscopy_calibration -->
- **Acceptance criterion:** An RMS well below one pixel of dispersion (about 1.1 nm). A fit above 10 nm is refused.
- **What to look at:** `rms_error_nm`, the RMS difference between the fitted and the true wavelengths of the three lines, in nm. One pixel of dispersion is about 1.1 nm; an RMS well below that is good. Above 10 nm the fit is refused.
- **Our result:** Synthetic frames: measured value not recorded (the tests assert the bounds listed under Guarded by tests). On a noisy frame (3000 ADU continuum with Poisson noise), the unfiltered search had found about 60 dips and run for minutes. Real data: Vega session (DS-VEGA), RMS 0.42 nm (4.2 Å) over H-beta, H-gamma and H-delta.
- **Verdict:** Not judged.
- **Limits:** The Vega figure predates the current extraction and has not been repeated. Three lines fit one free parameter, so the RMS has only two degrees of freedom.
- **To tune for your setup:** Run the tuner once per camera and grating setup, and again after any mechanical change to the grating spacing.
- **Regenerate with:** `python -m astrometricslib.scripts.run_empirical_validation` (runs the tuner on Vega and prints the RMS).
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/utilities/test/test_calibration_tuner_sample_distances.py` (`test_tuner_recovers_lines_and_grating_distance`, `test_noisy_adu_frame_gives_few_candidates_and_finishes_quickly`, `test_refined_dip_centres_improve_the_fitted_distance`, `test_refined_dip_positions_hold_for_a_zero_order_between_pixels`, `test_flare_mask_sample_distances_match_the_true_zero_order`) and `test_calibration_tuner_dip_detection.py`. The tests assert these bounds on synthetic frames. Line positions are within 0.5 px and the grating distance within 1%, with and without dropped samples. A noisy frame gives at most 12 candidate dips, including the three true lines, in under 10 s. With refined dip centers, the fitted distance is within 0.02% of the truth on both the dispersion-line and flare-mask extractions, with zero orders between pixels. Flare-mask sample distances are within 0.01 px of the true distance. A smooth valley's center is within 0.1 sample.
- **Raw record:** None kept.

### SPE-13

**The instrument response**

- **Claim:** Without the instrument response, every reference spectrum correlates at 0.95 or higher with every observed star, and the classifier matched Vega to F6V instead of A0V. Blurring the reference to one width when fitting the response leaves the response up to 0.5% wrong (a 0.3% red-to-blue tilt) at 45 Å and up to 2.6% wrong at 119 Å, while the wavelength-dependent line spread recovers it exactly. With the response, the second star of the Alcor pair (A5V) matches A5V or A7V and HD 151023 (K0) matches K2V.
- **Settings it supports:**
  - data file `astrometricslib/pipelines/spectroscopy/data/instrument_response_zwo_asi_533mm_pro.json`, read by `load_instrument_response`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response.load_instrument_response -->
  - code constant `DEFAULT_RESPONSE_WAVELENGTH_RANGE_ANGSTROM` = (4200, 8000) in `astrometricslib/pipelines/spectroscopy/pre_processing/instrument_response.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response.DEFAULT_RESPONSE_WAVELENGTH_RANGE_ANGSTROM -->
- **Status:** Partly measured. The template-blur error is synthetic, and the check on stars uses two stars of independently known type.
- **Data you need:** A master spectral stack of a bright standard star of known type (an A0V star such as Vega), and a few stars of known type observed with the same setup. A second standard star from the same night checks that the response is a property of the instrument.
- **Procedure:**
  1. Derive the response with the script (it writes into the data folder; copy the old file first), or call `derive_instrument_response` (internal) on a calibrated result to keep it in memory.
  2. Derive a second response from another standard star and compare the two with `compare_instrument_responses.py`.
  3. Classify the check stars and compare with their catalog types (SPE-16).

  ```python
  from astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response import (  # internal
      apply_instrument_response,
      derive_instrument_response,
  )
  from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
      load_line_spread_profile,
  )  # internal

  response = derive_instrument_response(
      np.asarray(spectrum.wavelengths_angstrom),
      np.asarray(spectrum.quantum_efficiency_corrected_intensities),
      "A0V",
      "ZWO ASI 533MM Pro",
      source="check",
      line_spread_profile=load_line_spread_profile("ZWO ASI 533MM Pro"),
  )
  other = check_star.spectroscopy  # the calibrated result of a check star, taken as in call (b)
  corrected = apply_instrument_response(
      np.asarray(other.wavelengths_angstrom),
      np.asarray(other.quantum_efficiency_corrected_intensities),
      response,
  )
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response.derive_instrument_response -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response.apply_instrument_response -->
- **Acceptance criterion:** A fractional difference below 0.02 passes the comparison script.
- **What to look at:** From `compare_instrument_responses.py`, the largest and RMS fractional difference between two responses and the difference in red-to-blue tilt (fractions; below 0.02 passes the script). For the check stars, the subtype steps from the catalog type.
- **Our result:** The stored response came from Vega (40 frames of 0.25 s, 2026-09-25, airmass 1.15). Without any response, every reference correlated at 0.95 or more with every star, and Vega matched F6V. Synthetic Vega observed through the stored line spread: response error up to 0.5% (0.3% tilt) with one 45 Å blur, up to 2.6% with one 119 Å blur, none with the wavelength-dependent blur. Check stars: Alcor pair star 2 (A5V) matched A7V, 2 steps, RMS 0.049 in the score calibration of 2026-09-19, and A5V in the atmospheric-band test (SPE-15); HD 151023 (K0) matched K2V. Most other stored spectra did not match any reference closely at that time.
- **Verdict:** Not judged.
- **Limits:** Vega is not independent of a response fitted on Vega. The stored coefficients came from a fit that blurred the reference to one width and skipped a fixed 60 Å band around each line, so they carry some of Vega's line wings. Two responses made at different airmasses differ by the air's extinction, which the comparison script reports as a mismatch.
- **To tune for your setup:** Re-derive after any change to camera, grating or telescope. Use a standard star high in the sky and record its airmass. Tuner `spectroscopy.usable_range` sets the range where the median signal-to-noise of the stored spectra stays above half its peak; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** `python -m astrometricslib.scripts.derive_instrument_response [--target Vega] [--reference-type A0V] [--maximum-wavelength 8000] [--reference-airmass X]`; `python -m astrometricslib.scripts.compare_instrument_responses first.json second.json --tolerance 0.02`; `python -m astrometricslib.scripts.validate_spectral_and_period_analysis` (real standards and stored typed stars). The "0.95 correlation, Vega as F6V" observation: no script or record found.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_response_template_blur.py`.
- **Raw record:** [`documentation/evidence/spectral_score_calibration_20260919.json`](../../evidence/spectral_score_calibration_20260919.json).

### SPE-14

**Upper wavelength limit of the comparison (8000 Å)**

- **Claim:** Extending the comparison and the response fit to 10000 Å leaves the match residual of Vega, HD 151023 and the second star of the Alcor pair about the same (0.08, 0.11 and 0.08) but raises it sharply for other stars. HD 150679 (A2) goes from 0.19 to 0.28 to 0.5 to 1.8. Weighting each wavelength by the sensor's sensitivity does not fix it: HD 150679 then matches F6V.
- **Settings it supports:**
  - code constant `DEFAULT_RESPONSE_WAVELENGTH_RANGE_ANGSTROM` = (4200, 8000) in `astrometricslib/pipelines/spectroscopy/pre_processing/instrument_response.py`, and the derivation script's `--maximum-wavelength` option. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response.DEFAULT_RESPONSE_WAVELENGTH_RANGE_ANGSTROM -->
- **Status:** Partly measured. Four stars, no recorded date or script.
- **Data you need:** A standard-star stack and a handful of stars of known type, including some bright in the blue (A and B stars), whose red end is most exposed to second-order light.
- **Procedure:**
  1. Derive a response in memory for each upper limit with `derive_instrument_response(..., wavelength_range_angstrom=(4200.0, upper))` (internal; see SPE-13).
  2. Apply it to each check star and classify with `classify_spectral_type` (internal).
  3. Compare the best RMS and the type for each upper limit.
- **Acceptance criterion:** A limit is too high when stars bright in the blue get much worse.
- **What to look at:** The best match's relative RMS (lower is closer) and the subtype steps from the catalog type, per star and per upper limit. A limit is too high when stars bright in the blue get much worse.
- **Our result:** Vega (A0V), HD 151023 (K0), Alcor pair star 2 (A5V): residual about 0.08, 0.11 and 0.08 at either limit. HD 150679 (A2): 0.19 to 0.28 at 8000 Å, 0.5 to 1.8 at 10000 Å; F6V with sensitivity weighting.
- **Verdict:** Not judged.
- **Limits:** Few stars. A setup with a filter that blocks second-order light may gain from the full range.
- **To tune for your setup:** With a second-order blocking filter, re-derive with `--maximum-wavelength 10000` and re-run the comparison.
- **Regenerate with:** No script; measured by hand (date not recorded).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### SPE-15

**The atmospheric bands left out of comparisons**

- **Claim:** Between 5000 and 8400 Å, the dips deeper than 3% that Earth's air puts into this setup's spectra lie in three bands: oxygen B (6860 to 6940 Å), oxygen A (7490 to 7720 Å) and water (8100 to 8320 Å). Leaving them out of the classification does not make any of 11 test stars worse at upper limits of 7300 Å and above. Leaving them out of the feature detector would change 12.5% of its verdicts, so the detector keeps them.
- **Settings it supports:**
  - code constant `ATMOSPHERIC_BANDS_ANGSTROM` in `astrometricslib/pipelines/spectroscopy/pre_processing/atmospheric_mask.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_mask.ATMOSPHERIC_BANDS_ANGSTROM -->
- **Status:** Partly measured. Two stars for the band edges, 11 stars for the classification test.
- **Data you need:** Stacks of two or more bright A-type stars of known type (few lines of their own in the red), with an instrument response.
- **Procedure:**
  1. Divide each star's response-corrected spectrum by its catalog-type reference blurred to about 43 Å, then by a 600 Å running median.
  2. List the stretches more than 3% below 1 between 5000 and 8400 Å.
  3. Classify stars of known type with `classify_spectral_type(..., exclude_atmospheric_bands=True)` and `False` (internal), for several upper limits, and compare the steps from the catalog type.

  ```python
  from scipy.ndimage import median_filter

  wl = np.asarray(spectrum.wavelengths_angstrom)
  flux = np.asarray(spectrum.response_corrected_intensities)
  ref_wl, ref = blurred_reference_spectrum("A0V", resolution_element_angstrom=43.0)
  ratio = flux / np.interp(wl, ref_wl, ref)
  window = int(round(600.0 / np.median(np.diff(wl))))
  ratio = ratio / median_filter(ratio, size=window)
  dips = (wl > 5000.0) & (wl < 8400.0) & (ratio < 0.97)
  ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The start, end and deepest percentage of each dip; the mean steps from the catalog type and the count of stars with the right letter, mask off against mask on.
- **Our result:** Vega master stack (A0V, 2026-05-24) and Alcor pair star 2 (A5V, 2026-05-02), same camera and telescope, analyzed 2026-09-19.

  | Band | Vega | Alcor pair star 2 |
  | --- | --- | --- |
  | Oxygen B | 6882 to 6915 Å, 4.6% | under 3% |
  | Oxygen A | 7543 to 7686 Å, 16% (also 7510 to 7521 Å, 3.0%) | 7521 to 7697 Å, 14.4% |
  | Water | 8123 to 8298 Å, 11.5% | 8134 to 8167 Å 4.7%, 8200 to 8211 Å 4.3%, 8254 to 8265 Å 3.4% |

  Also seen in both stars at 3 to 5%, outside any named band and left out of the mask: 7740 to 7773 Å and 7894 to 7916 Å. Alcor star 2 also showed 5449 to 5461 Å at 3.2%. Not seen above 3%: the oxygen band near 6280 Å and the water band near 7160 to 7340 Å. Each chosen band is the widest measured extent plus about 20 to 30 Å.

  Classification test (11 stored spectra with a catalog type, response re-derived from Vega for each upper limit), mask off then on:

  | Upper limit (Å) | Mean steps off | True type in top 3 | Letter right | Good match |
  | --- | --- | --- | --- | --- |
  | 7000 | 7.4, 8.5 | 6, 5 | 6, 5 | 5, 6 |
  | 7300 | 9.3, 9.3 | 3, 3 | 5, 5 | 4, 4 |
  | 7600 | 11.0, 10.4 | 2, 2 | 4, 4 | 3, 3 |
  | 7800 | 11.2, 10.9 | not recorded | not recorded | not recorded |
  | 8000 | 11.3, 11.0 | 2, 2 | 4, 4 | 3, 3 |

  No star got worse at or above 7300 Å. At 7000 Å, g UMa went from 0 to 2 steps, 2MASS J05182233+4554089 from 1 to 8 and 2MASS J05192973+4616552 from 7 to 10. With the mask at 8000 Å, BD+36 2764, HD 150293 and HD 151086 were still M stars (13, 11 and 10 steps off). Standards: Vega A0V/A0V at 7000 Å, B9V to A0V at 7600 Å, A0V to B9V at 8000 Å; Alcor star 2 A3V/A3V at 7000 Å and A5V/A5V at 7600 and 8000 Å; Alcor star 1 (A2V) F2V at every setting.

  Feature detector test (mask applied before `detect_named_features`, 131 stored spectra): 1016 feature tests, 127 verdicts changed (12.5%); median p-value shift -0.0015 (5th to 95th percentile -0.187 to 0.161).
- **Verdict:** Not judged.
- **Limits:** Two stars, with unknown altitude, so bands that grow at high airmass may be missing. The water band overlaps hydrogen Paschen lines in A stars. The K stars in this test were extracted before the sky stage existed (SPE-02), which explains why a 7000 Å limit looked better for them.
- **To tune for your setup:** Repeat the dip search on your own standards, especially low in the sky, and widen or add bands where dips appear.
- **Regenerate with:** No script; measured by hand on 2026-09-19.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_atmospheric_mask.py`.
- **Raw record:** [`documentation/evidence/atmospheric_mask_validation_20260919.json`](../../evidence/atmospheric_mask_validation_20260919.json).

### SPE-16

**Poor-match limit (0.15 relative RMS)**

- **Claim:** On 14 stars with a known type, the stars matched within three subtype steps of their catalog type scored 0.046 to 0.105, and the stars matched to a wrong type scored 0.181 to 0.283. 0.15 sits between the two groups. A low score means the reference is close to the spectrum, not that the type is right: two known-wrong matches scored below the limit.
- **Settings it supports:**
  - code constant `NO_GOOD_MATCH_RMS` = 0.15 in `astrometricslib/models/stellar_source.py`. Relation: derived from this entry. <!-- impl: astrometricslib.models.stellar_source.NO_GOOD_MATCH_RMS -->
- **Status:** Partly measured. 14 stars, and the score was calibrated with the instrument response fitted on one of them (Vega).
- **Data you need:** Calibrated spectra of 10 or more stars with reliable catalog types, across several spectral classes, with a response from a standard star.
- **Procedure:**
  1. Run the spectroscopy stage on the targets (public API, as in SPE-02).
  2. For each star with a catalog type, list the best type, its `self_determined_spectral_type_rms` and the steps from the catalog type (`ladder_position`, internal).
  3. Sort by RMS and look for the value that separates right from wrong matches.
- **Acceptance criterion:** Right matches fall below the limit and wrong matches above it.
- **What to look at:** The relative RMS of the best match (unitless; 0.05 means a typical sample is 5% off) against the steps from the catalog type. A good limit has right matches below it and wrong matches above it.
- **Our result:** Score calibration of 2026-09-19 (response applied, atmospheric bands excluded, upper limit 8000 Å):

  | Star | Catalog | Best | RMS | Steps off | Gap to second | Quality |
  | --- | --- | --- | --- | --- | --- | --- |
  | Vega | A0V | A2V | 0.053 | 2 | 0.0030 | good |
  | Alcor pair star 2 | A5V | A7V | 0.049 | 2 | 0.0019 | good |
  | Alcor pair star 1 | A2V | F2V | 0.048 | 10 | 0.0150 | good |
  | g UMa | A5V | A7V | 0.046 | 2 | 0.0112 | good |
  | 2MASS J05182233+4554089 | M1V | M4V | 0.607 | 3 | 0.0035 | poor |
  | 2MASS J05192973+4616552 | M0V | M3V | 0.638 | 3 | 0.0030 | poor |
  | BD+36 2764 | K0V | M2V | 0.283 | 12 | 0.0068 | poor |
  | BD+36 2775 | K5V | M2V | 0.202 | 7 | 0.0167 | poor |
  | HD 150293 | K0V | M1V | 0.205 | 11 | 0.0070 | poor |
  | HD 150679 | A2V | G0V | 0.181 | 18 | 0.0052 | poor |
  | HD 150998 | K2V | M0V | 0.086 | 8 | 0.0183 | good |
  | HD 151023 | K0V | K2V | 0.105 | 2 | 0.0138 | good |
  | HD 151086 | K2V | M1V | 0.218 | 9 | 0.0027 | poor |
  | TYC 3358-979-1 | B8V | M4V | 0.632 | 46 | 0.0053 | poor |

  The two known-wrong matches below the limit are HD 150998 (K2 as M0, 0.086) and Alcor pair star 1 (A2 as F2, 0.048). Median gap between best and second-best: 0.011; median gap among the top six neighbors: 0.0284 (both with the score of that time).

  Giant offsets, 2026-12-07 (Measured on templates; suggestive on stars). The ladder that sets the type is the 34 main-sequence references (O5V to M6V); the 56 giant and supergiant references are used only for feature depths and the "closest giant" note. Each bundled giant template, fed to the ladder as if observed (no noise, no dust), reads: G2I as K0V (+8 subtypes), G0I as G8V (+8), G5I as K2V (+7), G0III as G5V (+5), G5III as K0V (+5), G8III as K2V (+4), K0III as K2V (+2), K1III as K2V (+1), F2II as F0V (-2) and F5I as F0V (-5). So a G or K giant reads about 3 to 8 subtypes late and an early F giant 2 to 5 early. On 95 stored spectra with a SIMBAD type, run again through the analysis, the median of the best ladder type minus the catalog type was +8 subtypes for 7 giants and supergiants (median signal-to-noise 9.7), 0 for 14 dwarfs and subgiants, and +1.5 for 66 types with no luminosity class. A permutation test on the median difference gave a one-sided p of 0.02, and a Mann-Whitney test 0.19 (n = 7), so the sign is suggestive and the sample too small to call it established. Gaia reddening was off in these runs (the lookup was switched off), and for a low-reddening cluster such as M 13 it would move the type by 1 to 2 steps at most. The decision (the user's option 1) is to state the limit and change no code: the note in the type's output and the READMEs say a dwarf ladder reads giants late.
- **Verdict:** Not judged.
- **Limits:** The two M dwarfs (2MASS J05182233+4554089 and J05192973+4616552) are within three steps but scored 0.61 and 0.64, so the "0.046 to 0.105" range of the claim covers the right matches other than these two. Several K stars in this set were extracted before the sky stage (SPE-02). Vega is not independent of the response. Decision (2026-11-29): The Star Analyser 200 on the Apertura 75Q gives about 11 Å per pixel and a line spread of 42 to 148 Å, so it cannot measure a subtype. The stored type is now the class letter (O, B, A, F, G, K, M); the subtype number is added only when the best reference stands clear of the second best (`AMBIGUOUS_RMS_GAP`, SPE-18), and an "e" for a detected emission feature or a possible one at least as deep as `INCONCLUSIVE_MINIMUM_DEPTH` (SPE-24). Recomputed in memory on the 1,000 stored spectra of the 2026-11-29 copy: 10 get an "e" (gamma Cassiopeiae, whose template match is A, so it reads "Ae"; nine M, K, G and F stars with strong H-alpha or H-beta) and the four shallow possible bumps (depth 0.013 to 0.047) do not. The "steps off" column above describes the earlier full-subtype type and no longer applies to the stored type. Since 2026-12-07 the "e" also needs the emission-line detector to detect the same Balmer line ([SPE-41](#spe-41)). The reference ladder holds main-sequence (dwarf) templates only, so G and K giants read 3 to 8 subtypes late (the giant offsets below).
- **To tune for your setup:** Repeat the table on your own stars. If right matches score above 0.15 with your response, raise the limit; if wrong ones score below it, a limit alone cannot separate them. Tuner `spectroscopy.match_limits` reclassifies the stored spectra and places the limit where it best separates right and wrong types; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** `python -m astrometricslib.scripts.validate_spectral_and_period_analysis` (reports good matches at RMS ≤ 0.15 and whether the class letter agrees, for stored stars with a catalog type). The giant check used scripts kept outside the repository, in `~/.cache/astrometrics/realcheck230/giant234`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_threshold_single_definition.py` (checks the single definition, not the value).
- **Raw record:** [`documentation/evidence/spectral_score_calibration_20260919.json`](../../evidence/spectral_score_calibration_20260919.json).

### SPE-17

**No-type limit (0.45 relative RMS)**

- **Claim:** Of 55 stars classified on 2026-09-24, 19 scored above 0.45, and 18 of those had no catalog type: they had been matched to the wrong part of the sky. Above this limit the closest reference would only invent a type.
- **Settings it supports:**
  - code constant `UNRELIABLE_MATCH_RMS` = 0.45 in `astrometricslib/models/stellar_source.py`. Relation: derived from this entry. <!-- impl: astrometricslib.models.stellar_source.UNRELIABLE_MATCH_RMS -->
- **Status:** Partly measured. One night's run.
- **Data you need:** A run with many classified stars, some with catalog types.
- **Procedure:** As SPE-16, but list every classified star with its best RMS and whether it has a catalog type. Look at the stars above the candidate limit.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The relative RMS distribution. Stars far above the poor-match limit that also lack a catalog type point to misidentified stars, not to the classifier.
- **Our result:** 55 stars on 2026-09-24: 19 above 0.45; 18 of the 19 had no catalog type.
- **Verdict:** Not judged.
- **Limits:** One run. The limit mainly catches identification failures. Decision (2026-11-29): This limit applies to the best reference as before; the type that is stored is now the class letter (see SPE-16).
- **To tune for your setup:** Raise it if real, correctly identified stars land above it. Tuner `spectroscopy.match_limits` sets this limit where 90% of the stored stars above it have no catalog type; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** No script; measured by hand on 2026-09-24.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### SPE-18

**Ambiguity gap (0.02 relative RMS)**

- **Claim:** The smallest relative RMS distance between two neighboring reference spectra on the main-sequence ladder is 0.019 (A0V and A2V). Neighboring rungs sit 0.02 to 0.19 apart (median 0.043, 10th percentile 0.024) at resolutions from 25 to 70 Å. A typical interstellar reddening, E(B-V) of 0.065, shifts a score by about 0.060, as much as one rung.
- **Settings it supports:**
  - code constant `AMBIGUOUS_RMS_GAP` = 0.02 in `astrometricslib/models/stellar_source.py`. Relation: derived from this entry. <!-- impl: astrometricslib.models.stellar_source.AMBIGUOUS_RMS_GAP -->
- **Status:** Measured. On the bundled reference spectra.
- **Data you need:** None; the reference library is bundled. Repeat at your own resolution.
- **Procedure:**
  1. Blur each main-sequence reference to your resolution with `blurred_reference_spectrum` (internal).
  2. For each pair of neighbors, scale one to the other by least squares over 4200 to 8000 Å and take the RMS difference over the mean.

  ```python
  from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
      REFERENCE_SPECTRAL_TYPES,
  )  # internal

  gaps = []
  for first, second in zip(REFERENCE_SPECTRAL_TYPES, REFERENCE_SPECTRAL_TYPES[1:]):
      wl, a = blurred_reference_spectrum(first, resolution_element_angstrom=45.0)
      _, b = blurred_reference_spectrum(second, resolution_element_angstrom=45.0)
      keep = (wl >= 4200.0) & (wl <= 8000.0)
      scale = np.dot(a[keep], b[keep]) / np.dot(b[keep], b[keep])
      gaps.append(np.sqrt(np.mean((a[keep] - scale * b[keep]) ** 2)) / np.mean(a[keep]))
  print(min(gaps), np.median(gaps), np.percentile(gaps, 10))
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier.REFERENCE_SPECTRAL_TYPES -->
- **Acceptance criterion:** The ambiguity gap sits near the smallest neighbor distance.
- **What to look at:** The smallest, median and 10th-percentile neighbor distance (relative RMS). The ambiguity gap should sit near the smallest.
- **Our result:** A0V to A2V 0.019; median 0.043; 10th percentile 0.024; range 0.02 to 0.19, at resolutions from 25 to 70 Å. Median neighbor gap 0.043 to 0.087 depending on resolution, against a shift of about 0.060 for E(B-V) 0.065.
- **Verdict:** Not judged.
- **Limits:** Templates, not real stars. The classifier masks atmospheric bands and excluded windows, which the snippet above does not. Decision (2026-11-29): The same limit now decides whether a subtype is reported at all: the subtype number is shown only when `rms_gap_to_second_best` is at or above it. The earlier subtype claims for the stored type no longer apply (SPE-16).
- **To tune for your setup:** At a very different resolution, recompute and set the gap near the smallest neighbor distance. Tuner `spectroscopy.ambiguity_gap` sets the gap from the closest pair of reference spectra at the stored resolution; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** No script; computed by hand (date not recorded).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### SPE-19

**Catalog disagreement (same class letter; 20 steps for the index check)**

- **Claim:** Of 29 stars with a catalog type classified on 2026-09-24, 27 were within 12 subtype steps of it (F8 matched as K0 was the worst). The two beyond were wrong for reasons other than the templates (34.5 and 45 steps). On the templates, the line-index leave-one-out miss never passes 20 (worst 19).
- **Settings it supports:**
  - code constant `DIFFERS_FROM_CATALOG_SUBTYPES` = 20.0 in `astrometricslib/models/stellar_source.py`. Relation: derived from this entry. <!-- impl: astrometricslib.models.stellar_source.DIFFERS_FROM_CATALOG_SUBTYPES -->
  - code constant `DIFFERS_FROM_CATALOG_LETTER_STEPS` = 0.0 in `astrometricslib/models/stellar_source.py`. Relation: derived from this entry. <!-- impl: astrometricslib.models.stellar_source.DIFFERS_FROM_CATALOG_LETTER_STEPS -->
- **Status:** Partly measured. One night's run.
- **Data you need:** As SPE-16.
- **Procedure:** As SPE-16; take the distribution of steps from the catalog type.
- **Acceptance criterion:** The limit sits above the ordinary misses and below the gross failures.
- **What to look at:** Steps on the O-to-M ladder (ten to a letter class). The limit should sit above the ordinary misses and below the gross failures.
- **Our result:** 29 stars, 2026-09-24: 27 within 12 steps; two at 34.5 and 45 steps. A limit of 8 steps has no measurement behind it and would call the F8-as-K0 match a disagreement.
- **Verdict:** Not judged.
- **Limits:** One run, 29 stars. Decision (2026-11-29): The measured type is a class letter, so the gate compares class letters (ten steps for each letter between them); the subtype steps above no longer enter it. A user decision (2026-11-29) sets the run-gate limit to 0 steps, so any class letter difference fails; the 20-step limit stays for the line-index check.
- **To tune for your setup:** Lower the limit only if your ordinary misses are much smaller.
- **Regenerate with:** No script; measured by hand on 2026-09-24.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### SPE-20

**Giant and supergiant references**

- **Claim:** With only dwarf references, the classifier matched catalog type K3II (HD 183753) and K1.5III (Arcturus) both to a K7V template. Deneb (A2Ia) matches the A2I reference best, at RMS 0.036 against 0.063 for its stored A5V. Ranking all luminosity classes together mislabeled ordinary stars as giants, so the giant references are used only for catalog giants.
- **Settings it supports:**
  - code constant `GIANT_REFERENCE_SPECTRAL_TYPES` in `astrometricslib/pipelines/spectroscopy/processing/spectral_classifier.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier.GIANT_REFERENCE_SPECTRAL_TYPES -->
- **Status:** Partly measured. Three stars.
- **Data you need:** Calibrated spectra of a few catalog giants and supergiants.
- **Procedure:** Classify each with `classify_spectral_type(..., reference_types=REFERENCE_SPECTRAL_TYPES)` and with `reference_types=GIANT_REFERENCE_SPECTRAL_TYPES` (internal), and compare the types and scores.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** Whether the giant reference fits clearly better (lower relative RMS) than the closest dwarf.
- **Our result:** HD 183753 (K3II) and Arcturus (K1.5III) both matched K7V among dwarfs. Deneb: A2I at 0.036, against 0.063 for A5V.
- **Verdict:** Not judged.
- **Limits:** Class II has only eight references, so a bright giant's match can be several subclasses off.
- **To tune for your setup:** Nothing to tune; extend the giant library if your targets need it.
- **Regenerate with:** No script; measured by hand (date not recorded).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### SPE-21

**Dereddening on the templates**

- **Claim:** A G0V template reddened with E(B-V) = 0.3 and blurred to the stored line spread classifies as K2V (12 subtypes too late) without dereddening, and as G0V when the known E(B-V) is removed. With E(B-V) 0.25 for a star that has 0.30, the type still moves closer to G0V.
- **Settings it supports:**
  - the dereddening step (`deredden_spectrum`, Cardelli, Clayton and Mathis law with `STANDARD_R_V` = 3.1 in `astrometricslib/pipelines/spectroscopy/processing/interstellar_extinction.py`). Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction.deredden_spectrum --> <!-- impl: astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction.STANDARD_R_V -->
- **Status:** Partly measured. Templates only; a real star improves by less, because the catalog E(B-V) is itself an estimate.
- **Data you need:** None for the template test. For real data, stars with a Gaia DR3 id and a known spectral type.
- **Procedure:**

  ```python
  from astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction import (  # internal
      deredden_spectrum,
      redden_spectrum,
  )

  profile = load_line_spread_profile("ZWO ASI 533MM Pro")
  wl, flux = blurred_reference_spectrum("G0V", resolution_profile=profile)
  reddened = redden_spectrum(wl, flux, 0.3)
  for ebv in (0.0, 0.25, 0.3):
      result = classify_spectral_type(wl, deredden_spectrum(wl, reddened, ebv), resolution_profile=profile)
      print(ebv, result["spectral_type"])
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.interstellar_extinction.redden_spectrum -->

  On real data, read `reddening.type_shift_steps` of the calibrated result.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The type found and its steps from the true type, for each E(B-V) removed.
- **Our result:** G0V with E(B-V) 0.3: K2V without dereddening, G0V with 0.3 removed; with 0.25 removed, closer to G0V. Gaia lookup on real data (2026-11-01, M 13, 313 stars with a Gaia id): the batched query and the one-star query gave the same value for each of 30 stars compared and no value for the same 6 more (a random sample of 40; 4 of the 40 one-star queries timed out at 60 s, so they were not compared), with a largest difference in E(B-V) of 0. The archive's answer time was erratic: one-star queries took up to 46 s, and batches of 100, 200 and 313 stars took 6 s, 3 s and 63 s. A full M 13 spectroscopy run with one batched lookup took 671 s, of which 136 s was the lookup, and no star went without reddening because of a failed lookup; the same run with one query for each star took 1155 s, of which 815 s was the per-star step. The batch wait is therefore 180 s (`GAIA_BATCH_TIMEOUT_SECONDS`), paid at most once for each run.
- **Verdict:** Not judged.
- **Limits:** Templates only.
- **To tune for your setup:** Nothing to tune; check `ebv_used` and `dereddening_type_shift_steps` at checkpoint 2.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_dereddened_classification.py` (`test_a_reddened_g0v_is_classified_several_subtypes_too_late_without_dereddening`, `test_dereddening_with_the_known_colour_excess_recovers_g0v`, `test_a_modest_error_in_the_colour_excess_still_helps`).
- **Raw record:** None kept.

### SPE-22

**Line-index cross-check**

- **Claim:** On the 34 bundled main-sequence templates with the ZWO ASI 533MM Pro line spread, the six line indices name each template's own type exactly (34 of 34). With each template left out of the references, 50% land within two subtypes and 71% within five, and the worst miss is 19 subtypes (B3 read as F2). With 0.5% noise on every 10 Å sample, 99% stay within two subtypes; with 1%, 85%; with 2%, 72%. Adding E(B-V) = 0.3 to a G0V template moves every index by under 0.01.
- **Settings it supports:**
  - the index set `LINE_INDICES` and `CORE_RESOLUTION_FRACTION` = 0.5 in `astrometricslib/pipelines/spectroscopy/processing/spectral_line_indices.py`. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices.LINE_INDICES --> <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices.CORE_RESOLUTION_FRACTION -->
  - the checkpoint 2 limit `DIFFERS_FROM_CATALOG_SUBTYPES` (SPE-19). Relation: confirmed by this entry.
- **Status:** Partly measured. Templates only.
- **Data you need:** None for the template test. For real data, calibrated spectra of stars of known type.
- **Procedure:** For each template, blur it to the line spread, add noise if wanted, and call `classify_by_line_indices` (internal), optionally with `reference_types` that leave the template out.

  ```python
  from astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices import (
      classify_by_line_indices,
  )  # internal

  # profile = load_line_spread_profile(camera name), as in SPE-21
  for true_type in REFERENCE_SPECTRAL_TYPES:
      wl, flux = blurred_reference_spectrum(true_type, resolution_profile=profile)
      others = [t for t in REFERENCE_SPECTRAL_TYPES if t != true_type]
      found = classify_by_line_indices(wl, flux, resolution_profile=profile, reference_types=others)
      print(true_type, found.best_type, abs(ladder_position(found.best_type) - ladder_position(true_type)))
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices.classify_by_line_indices -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The share of templates within two and within five subtypes, and the worst miss, in subtype steps.
- **Our result:** As in the claim. The ladder has gaps of three to five subtypes in places, so even a perfect method could not reach two subtypes everywhere.
- **Verdict:** Not judged.
- **Limits:** Templates only. The 1% and 2% noise figures are not asserted by a test.
- **To tune for your setup:** Nothing to tune; on real stars, compare `index_vs_template_type_steps` at checkpoint 2 with the catalog.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_spectral_line_indices.py` (`test_each_template_is_recovered_within_two_subtypes`, `test_a_template_left_out_of_the_references_lands_near_its_neighbours`, `test_light_noise_does_not_move_the_type_far`, `test_the_indices_barely_change_when_the_spectrum_is_reddened`).
- **Raw record:** None kept.

### SPE-23

**Equivalent widths and their errors**

- **Claim:** On a synthetic Gaussian line (equivalent width 9.6 Å, blur 45 Å, 200 noise realizations), the mean equivalent width is within one standard error of the truth. The mean reported error is 0.95 times the scatter of the results (0.99 with noise only in the window, 1.01 with noise only in the continuum bands). With the center chosen by the detector's best-dip search, a faint line reads about 3% high.
- **Settings it supports:**
  - code constant `EQUIVALENT_WIDTH_WINDOW_LINE_SPREADS` = 1.5 in `astrometricslib/pipelines/spectroscopy/processing/equivalent_width.py`. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.equivalent_width.EQUIVALENT_WIDTH_WINDOW_LINE_SPREADS -->
- **Status:** Partly measured. Synthetic, plus a replay on stored spectra (2026-12-07) that shows the size of the error, not its correctness.
- **Data you need:** None for the synthetic test. For real data, several frames of one star (as SPE-07), to compare the scatter of the measured widths with their errors.
- **Procedure:** Build a noisy Gaussian dip many times and call `measure_equivalent_width` (internal) on each; compare the mean with the truth and the mean error with the scatter.

  ```python
  from astrometricslib.pipelines.spectroscopy.processing.equivalent_width import (
      measure_equivalent_width,
  )  # internal

  wl = np.arange(4000.0, 6000.0, 11.0)
  sigma = 45.0 / 2.355
  rng = np.random.default_rng(3)
  widths, errors = [], []
  for _ in range(200):
      flux = 1000.0 * (1.0 - 0.2 * np.exp(-0.5 * ((wl - 4861.0) / sigma) ** 2))
      noisy = flux + rng.normal(0.0, 5.0, wl.size)
      m = measure_equivalent_width(wl, noisy, np.full(wl.size, 5.0), 4861.0, 45.0, 1.5 * 45.0, 135.0)
      widths.append(m.equivalent_width_angstrom)
      errors.append(m.equivalent_width_error_angstrom)
  print(np.mean(widths), np.mean(errors) / np.std(widths, ddof=1))
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.equivalent_width.measure_equivalent_width -->
- **Acceptance criterion:** The ratio of mean reported error to measured scatter is near 1.
- **What to look at:** The mean equivalent width against the truth (Å) and the ratio of mean reported error to measured scatter (near 1 is right).
- **Our result:** As in the claim.

  2026-12-07, replay on the realcheck230 library (4,420 features that have an equivalent width before and after): the excess-scatter inflation, the square root of the reduced chi-square of the band samples, applied when their scatter is clearly above the stated errors, now multiplies the window variance as well as the continuum variance (before, only the continuum part). The median relative error went from 0.468 to 0.508. 37.7% of the errors rose (median ratio 1.00, 90th percentile 1.20, largest 10.9) and none fell. A scale-down for stated errors far above the scatter was tried and removed: an error wrong by that much is an extraction fault, found by the stack scale check ([SPE-38](#spe-38)), and the equivalent width never reports less than the stated error. The correctness of the larger errors was not tested on real data.
- **Verdict:** Not judged.
- **Limits:** Synthetic white noise. Neighboring samples on real spectra are correlated (SPE-07), which the error does not include. The excess-scatter inflation catches the correlation only when the band samples show the excess: correlated noise with the right size per sample does not raise the band chi-square at all. A window of a few samples on real spectra scatters 1.3 to 1.5 times what independent samples would (the table in [SPE-03](#spe-03)). The error is report-only: no verdict uses it.
- **To tune for your setup:** Nothing to tune directly.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_equivalent_width.py` (`test_the_equivalent_width_of_a_gaussian_dip_is_recovered`, `test_the_reported_error_matches_the_scatter_over_200_realizations`, `test_the_window_noise_alone_is_the_error_when_the_bands_are_exact`, `test_the_continuum_covariance_alone_is_the_error_when_only_the_bands_are_noisy`). The 2026-12-07 inflation is pinned by `test_the_window_error_is_inflated_for_excess_scatter_too` and `test_errors_far_above_the_scatter_are_not_rescaled` in the same file.
- **Raw record:** None kept.

### SPE-24

**False verdicts of the absorption-feature test**

- **Claim:** On synthetic featureless spectra, the share of features called "inconclusive" is 0.4% at 2% noise, 15% at 5%, 19% at 10% and 20% at 20%. On 131 stored spectra, 17% of 1,025 tested features were inconclusive, and 95 stars had at least one.
- **Settings it supports:**
  - code constants `DETECTED_P_VALUE` = 0.01, `POSSIBLE_P_VALUE` = 0.05, `INCONCLUSIVE_P_VALUE` = 0.25 and `INCONCLUSIVE_MINIMUM_DEPTH` = 0.065 in `astrometricslib/pipelines/spectroscopy/processing/spectral_feature_detector.py`. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.DETECTED_P_VALUE --> <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.INCONCLUSIVE_P_VALUE --> <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.INCONCLUSIVE_MINIMUM_DEPTH -->
  - code constant `MINIMUM_CONTROL_POSITIONS` = 20 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.MINIMUM_CONTROL_POSITIONS -->
- **Status:** Partly measured. The stored-spectra figures were taken before the resolution changed from 30 Å to 45 Å and have not been re-run. 2026-12-07: below 20 controls a feature gets no verdict (inconclusive); replay on the realcheck230 library changed 33 of 6,272 entries, 12 of them from detected.
- **Data you need:** None for the synthetic part; the stored spectra of a library for the real part.
- **Procedure:** Run the script below. It builds featureless spectra with a curved continuum and correlated noise, runs `detect_named_features` (internal) on each, and prints the share called detected, the share called inconclusive at each noise level, and the share of injected H-alpha dips and bumps found.
- **Acceptance criterion:** The share of pure-noise features called "detected" stays near 1%. The script fails above 3%.
- **What to look at:** The share of pure-noise features called "detected" (should stay near 1%; the script fails above 3%), and the share called "inconclusive" (expected to approach the 25% p-value cutoff in loud noise).
- **Our result:** Inconclusive in pure noise: 0.4% (2% noise), 15% (5%), 19% (10%), 20% (20%). 131 stored spectra: 17% of 1,025 features inconclusive; 95 stars with at least one.

  2026-12-07, replay on the realcheck230 library (6,272 feature entries, 25 cluster spectra measured): a feature with fewer than `MINIMUM_CONTROL_POSITIONS` (20) controls no longer falls back to a Gaussian p-value. It is inconclusive, limited by noise, with the reason "too few control positions", and it has no depth, p-value or equivalent width. 33 entries changed verdict, all to inconclusive, on 11 spectra, all blue features (Ca H&K, H-delta, H-gamma and the G band). Before the change 12 of them were detected, 1 possible and 20 not detected. The reason for the change: in pure-noise simulation the Gaussian p-value was below 0.01 on a control in 1.7% of cases with white noise and 6.4% to 9.1% with correlated noise, an over-statement of 4 to 5 times ([SPE-03](#spe-03)). The depth fix of the same day is in [SPE-42](#spe-42).
- **Verdict:** Not judged.
- **Limits:** Synthetic noise is Gaussian smoothed over 1.2 samples. The real figures are from 30 Å resolution. A 2026-11-01 speed-up (one shared set of control measurements for features with the same window, and a cheaper fit of the same continuum polynomial) changed no result: on 19 real M 13 detector inputs the new output equals the old one exactly. A 2026-12-07 speed-up of the same detector (batched continuum fits) gave the same verdicts, with floats within 3.5e-12 relative ([SPE-37](#spe-37)). The stored-spectra figures above date from before the change to no verdict below 20 controls.
- **To tune for your setup:** Run the script with `--trials 1000` for tighter rates.
- **Regenerate with:** `python -m astrometricslib.scripts.validate_spectral_and_period_analysis [--trials 100] [--skip-standards]`. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.detect_named_features -->
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_spectral_feature_detector.py`. The no-verdict rule is pinned by `test_a_feature_with_too_few_controls_gets_no_verdict_and_no_gaussian_p_value` and `test_a_p_value_is_the_gumbel_tail_of_the_controls` in the same file.
- **Raw record:** None kept.

### SPE-25

**What the emission-line detector can see**

- **Claim:** The continuum under each line is fitted in a region around that line, the line's box plus 6 resolution elements on each side, not over the whole spectrum, and the noise is read from that region's residual. On 228 stored spectra of stars not known to emit, the detector reports a false "detected" line in 1 (0.4%) and calls none an emission-line source. A box-shaped line added to those spectra is detected only about half the time (44% to 47%) when its height is 1.6 times the spectrum's median brightness, and 2% to 6% of the time at 0.4 to 0.8 times.
- **Settings it supports:**
  - code constant `REGION_SHOULDER_RESOLUTION_ELEMENTS` = 6 in the same file, how far the region fitted around a line reaches past its box. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.REGION_SHOULDER_RESOLUTION_ELEMENTS -->
  - code constants `DETECTED_SIGNIFICANCE` = 5.0 and `UNCLEAR_SIGNIFICANCE` = 3.0 in `astrometricslib/pipelines/spectroscopy/processing/emission_line_detector.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.DETECTED_SIGNIFICANCE --> <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.UNCLEAR_SIGNIFICANCE -->
- **Status:** Partly measured. The false-positive rate and completeness are measured on stored spectra, but the thresholds were set on one nebula (M 57) only. The local continuum (2026-12-07) was tested on synthetic correlated noise and on 711 stored spectra, not on a faint real emitter.
- **Data you need:** A catalog with many stored spectra of ordinary stars, and a spectral stack of a bright emission nebula.
- **Procedure:** Run the script. It reads every stored spectrum except glowing-gas targets and star types that usually emit, runs `detect_emission_lines` (internal) as the pipeline does. It then adds box-shaped H-alpha + [N II] and [O III] lines of heights 0.05 to 1.6 times the median brightness and counts how many are detected.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The share of ordinary-star spectra with a false detected line (an upper bound, since some stars may truly emit), and the share of injected lines detected at each height.
- **Our result:** 2026-10-09: 228 spectra; 1 false detected line (0.4%); 0 emission-line sources. Injected lines: 44% to 47% detected at height 1.6; 2% to 6% at 0.4 to 0.8. Thresholds: set on M 57; a half-width scan there (2026-09-23) gave the strongest fit at 200 Å (blend 21.9 error bars, H-alpha 6.0), weaker at 100 and 300 Å.

  2026-12-07, local continuum. The earlier detector fitted one quadratic continuum over 4200 to 8000 Å. On a hot star (gamma Cassiopeiae in the Navi stack) the misfit left a residual rms of 0.27 against a real point-to-point noise of 0.017; its lag-1 autocorrelation of 0.997 hit the cap of the correlated-noise inflation (0.25 times the sample count), which widened every error bar about 12 times (every line had an uncertainty of 0.76 to 0.85). It had worked on M 57 because a nebula's continuum is smooth. Now each region is the line's box plus 6 resolution elements on each side; lines whose regions overlap are fitted together; a region with too few samples gives "not covered"; and the continuum is projected out so that the line amounts are solved exactly with non-negative least squares (`nnls`), which kept the run time from growing (a per-region `lsq_linear` made it 80% slower). Blend grouping still uses the whole-spectrum continuum, because the 0.6 threshold was measured with it. The shoulder of 6 was chosen on synthetic noise correlated over 1 to 2.5 samples: 3 resolution elements gave 1 to 3% of lines above 3σ and 6 gave 0.2% (0.1% is expected). Region widths of 9 and 12 were tested too. Result on gamma Cas: H-alpha + [N II] is detected, 0.343 ± 0.040 (8.6σ; before, 0.292 ± 0.801), and the feature test sees the same dip at 18.8σ. H-beta reaches only 2.3σ (the absorption wings cancel the emission in one resolution element), below the 3σ "unclear" cut, so gamma Cas has one detected line and is not called an emission-line source: the rule needs two detected lines or blends (`MINIMUM_DETECTED_FOR_EMISSION_SOURCE` = 2, a design estimate, SPE-D40). The "e" in the type comes from the feature test with this detector's agreement ([SPE-41](#spe-41)). The same 711 stored spectra (191 M 13, 307 M 27, 148 M 57, 54 Vega, 11 Navi), run before and after: detected lines M 13 1 and 1, M 27 9 and 9, M 57 3 and 4, Vega 1 and 0, Navi 1 and 1; emission-line sources 1 (the M 57 nebula) before and after, with its two blends bit-identical (15.5 and 9.6σ). New single detections are gamma Cas H-alpha, two faint stars in the M 57 field (5.3 and 5.5σ) and five in the M 27 field (5.3 to 6.8σ); 8 detections went away (5 in M 27, 1 in M 57, 1 Vega field, 1 Navi field). No spectrum has two detected lines.
- **Verdict:** Not judged.
- **Limits:** Built for a bright nebula; a faint emitter passes unseen. Thresholds tuned on one nebula. The 228-spectrum false-positive and completeness figures were measured before the local continuum and have not been re-run; the single new detections in nebular fields are probably nebular light, not checked. The detector's sensitivity to H-beta emission is not measured on a real star.
- **To tune for your setup:** Lower `DETECTED_SIGNIFICANCE` to catch fainter lines and re-run the script to see the false-positive rate it costs.
- **Regenerate with:** `python -m astrometricslib.scripts.validate_emission_line_detector` (read-only). <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.detect_emission_lines -->
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_emission_line_detector.py`. The local continuum is pinned by `test_a_be_star_halpha_emission_is_found_with_the_right_amplitude_and_error`, `test_a_second_known_emission_line_of_a_be_star_is_found_too` and `test_a_curved_continuum_with_noise_only_has_no_detected_line` in the same file.
- **Raw record:** None kept.

### SPE-26

**Second-order light**

- **Claim:** Fitting the stored spectra of catalog-typed stars in two stacks gave second-order fractions between -0.7% and +2.0% of the first-order brightness at half the wavelength, and almost every uncertainty range included zero. 2% is the largest value seen, not a measured amount.
- **Settings it supports:**
  - code constant `SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION` = 0.02 in `astrometricslib/pipelines/spectroscopy/processing/second_order_risk.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.second_order_risk.SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION -->
- **Status:** Partly measured. Two stacks, estimates indistinguishable from zero.
- **Data you need:** Stacks of hot stars of known type whose red end reaches beyond 7600 Å.
- **Procedure:** Model each observed spectrum as the reference of its type plus a fraction of the reference at half the wavelength, and fit the fraction. `compute_second_order_blue_to_red_ratio` (internal) gives the ratio of the brightness at half the wavelength to that at the wavelength.
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.second_order_risk.compute_second_order_blue_to_red_ratio -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The fitted fraction and its uncertainty, per star.
- **Our result:** 2026-09-23, Albireo and Vega stacks: -0.7% to +2.0%. A pooled fit over five stacks was less certain (4% to 8% half-widths, driven by giants matched to dwarf templates).
- **Verdict:** Not judged.
- **Limits:** Two stacks.
- **To tune for your setup:** With a blocking filter, the fraction may be near zero; without one, measure it on a hot star.
- **Regenerate with:** No script; measured by hand on 2026-09-23.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_second_order_risk.py`.
- **Raw record:** None kept.

### SPE-27

**Color agreement with the catalog (0.4 mag)**

- **Claim:** On 2026-09-24, 30 of 36 stars had a spectrum B-V within 0.30 mag of the catalog color, and the problem spectra were further out. 0.4 mag sits above every ordinary star seen and well above the 0.09 mag median excess for F, G and early K stars.
- **Settings it supports:**
  - code constant `COLOUR_DISAGREEMENT_MAGNITUDES` = 0.4 in `astrometricslib/pipelines/spectroscopy/post_processing/compare_to_catalog.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog.COLOUR_DISAGREEMENT_MAGNITUDES -->
- **Status:** Partly measured. One data set; the gap is thin.
- **Data you need:** Calibrated spectra of 20 or more stars with catalog B-V.
- **Procedure:** For each star, compute `synthetic_b_minus_v` (internal) on the observed response-corrected spectrum and subtract the catalog `b_minus_v`.

  ```python
  from astrometricslib.pipelines.spectroscopy.processing.synthetic_colour import synthetic_b_minus_v  # internal

  colour = synthetic_b_minus_v(
      np.asarray(spectrum.wavelengths_angstrom), np.asarray(spectrum.response_corrected_intensities)
  )
  print(colour - float(star.b_minus_v))
  ```
  <!-- impl: astrometricslib.pipelines.spectroscopy.processing.synthetic_colour.synthetic_b_minus_v -->
- **Acceptance criterion:** Ordinary stars cluster near zero, and the limit sits above them.
- **What to look at:** The color difference in magnitudes. Ordinary stars should cluster near zero; the limit should sit above them.
- **Our result:** 36 stars, 2026-09-24: 30 within 0.30 mag (worst ordinary star HD 150293, 0.30 too red). Out: TYC 3105-899-1 -0.58, Elnath +1.04, HD 172449 +1.0 (also unclassified). Arcturus (+0.39 to +0.47 across reruns) sits at the limit and is not reliably flagged.
- **Verdict:** Not judged.
- **Limits:** One data set.
- **To tune for your setup:** Repeat on your stars and set the limit above the ordinary spread. Tuner `spectroscopy.colour_limit` sets the limit from the spread of synthetic minus catalog B-V; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** No script; measured by hand on 2026-09-24.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/post_processing/test_compare_to_catalog.py`.
- **Raw record:** None kept.

### SPE-28

**The Gaia XP comparison**

- **Claim:** Gaia XP's own blur, measured by fitting a blurred A0V template to the XP spectra of 12 A0V stars, is 95 Å at H-gamma, 130 Å at H-beta, 70 Å at H-alpha and 185 Å at the Paschen lines. These are medians, and the spread between stars is 20 to 40%. Synthetic tests recover a tilt of 5% per 1000 Å to within 0.2 and a 20 Å shift to within 1 Å. Between a real XP spectrum and a template of a different star of the same type, the shift ranged from -23 to +36 Å over the 12 stars (median +11 Å).
- **Settings it supports:**
  - code constant `XP_RESOLUTION_FWHM_NODES_ANGSTROM` in `astrometricslib/pipelines/spectroscopy/post_processing/compare_to_gaia_xp.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.XP_RESOLUTION_FWHM_NODES_ANGSTROM -->
  - code constants `XP_RESOLUTION_WAVELENGTHS_ANGSTROM` and `XP_RESOLUTION_FWHM_ANGSTROM`, the two halves of that table, in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.XP_RESOLUTION_WAVELENGTHS_ANGSTROM --> <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.XP_RESOLUTION_FWHM_ANGSTROM -->
  - code constant `MINIMUM_SHIFT_CORRELATION` = 0.3 in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.MINIMUM_SHIFT_CORRELATION -->
- **Status:** Partly measured. The XP blur on 12 stars; the method on synthetic spectra; the limits are design estimates (see the table below).
- **Data you need:** A processed target whose stars have Gaia DR3 ids and response-corrected spectra; Gaia XP spectra already in the cache (the spectroscopy run does not download them; see AST-D28).
- **Procedure:**
  1. Run the script on a processed target. It calls `compare_to_gaia_xp` (internal) for each star with the public `GaiaXpDriver`, then `summarize_gaia_xp` and `gaia_xp_gate` (internal).
  2. For one star by hand:

  ```python
  from astrometricslib._internal.drivers.driver_set import Drivers  # internal
  from astrometricslib.pipelines.shared.catalog_star_identity import gaia_dr3_source_id_of  # internal
  from astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp import (
      compare_to_gaia_xp,
  )  # internal

  comparison = compare_to_gaia_xp(
      Drivers().gaia_xp_or_default(),
      gaia_dr3_source_id_of(star),
      np.asarray(spectrum.wavelengths_angstrom),
      np.asarray(spectrum.response_corrected_intensities),
      line_spread=load_line_spread_profile("ZWO ASI 533MM Pro"),
  )
  print(
      comparison.slope_pct_per_1000_angstrom,
      comparison.residual_rms_fraction,
      comparison.wavelength_shift_angstrom,
  )
  ```
  <!-- impl: astrometricslib._internal.drivers.GaiaXpDriver -->
  <!-- impl: astrometricslib._internal.drivers.driver_set.Drivers.gaia_xp_or_default -->
  <!-- impl: astrometricslib.pipelines.shared.catalog_star_identity.gaia_dr3_source_id_of -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.compare_to_gaia_xp -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.summarize_gaia_xp -->
  <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.gaia_xp_gate -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The tilt of observed / XP (percent per 1000 Å; a tilt points at the response or the airmass correction). The RMS residual (a fraction). The wavelength shift (Å; it points at the wavelength scale). At run level, the median ratio per band (the residual instrument response).
- **Our result:** XP blur, 2026-10-10, 12 Gaia A0V stars (G 6.0 to 6.6): 95 Å (4340 Å), 130 Å (4861 Å), 70 Å (6563 Å), 185 Å (8800 Å); spread 20 to 40%; a star-template mismatch makes these slightly too large. Synthetic: 5% per 1000 Å tilt recovered within 0.2; 20 Å shift within 1 Å. In synthetic tests, two spectra of the same star correlate at 0.9 or more, and chance correlation for about 700 independent points is about 0.04, which places the 0.3 correlation floor. Real XP against a different A0V star's template: shift -23 to +36 Å, median +11 Å; this spread measures how real stars differ from the template, not the instrument.
- **Verdict:** Not judged.
- **Limits:** The shift's noise floor for a real spectrum of the same star is not known. No real target has yet been run through the comparison for this file.
- **To tune for your setup:** Run the script on a target with many Gaia stars. Divide your response by the run's median band ratio if it is consistent across nights.
- **Regenerate with:** `python -m astrometricslib.scripts.compare_spectra_with_gaia_xp "<target>" [--camera "<camera name>"]` (read-only). The XP blur fit: no script; measured by hand on 2026-10-10.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/post_processing/test_compare_to_gaia_xp.py` (`test_a_tilt_of_five_percent_per_1000_angstrom_is_recovered`, `test_a_wavelength_shift_of_twenty_angstroms_is_recovered`).
- **Raw record:** None kept.

### SPE-29

**Registration of spectral frames (zero-order tracking)**

- **Claim:** On the M 13 grating session, all 86 frames were extracted with no zero-order tracking failure, and the zero-order position was stable to ±0.2 px.
- **Settings it supports:**
  - the registration-quality thresholds (design estimate; see the table below), held as `MIN_MATCHED_STAR_PAIRS`, `ZERO_ORDER_AMPLITUDE_OUTLIER_SIGMA` and `ZERO_ORDER_POSITION_JUMP_OUTLIER_SIGMA`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.utilities.registration_quality.MIN_MATCHED_STAR_PAIRS -->
- **Status:** Partly measured. One session, measured with an earlier version of the extraction (see the first validation campaign, [index.md](index.md#6-validation-sessions) Section 6).
- **Data you need:** A session of 30 or more grating frames of one field, and Siril installed.
- **Procedure:** Run the script on the target and date. It registers the frames with Siril's shift-only transform, parses the per-frame star lists and flags frames with too few matched pairs or a zero-order star that jumps or fades. `--sweep-filters` also stacks with several sharpness filters and measures the stacked zero-order FWHM.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The count of flagged frames and the zero-order position scatter (pixels).
- **Our result:** M 13 session (DS-M13; 86 frames, 2520 s total): 86 extracted, 0 tracking failures, position stable to ±0.2 px.
- **Verdict:** Not judged.
- **Limits:** Predates the current extraction and registration checks; not repeated. Note added 2026-10-23: the per-frame number this check called the fit RMSE is the frame's sky background level, because Siril's sequence file holds no registration error. The check no longer tests that number (removed 2026-10-23). The evidence above is unchanged.
- **To tune for your setup:** If good frames are flagged, raise the sigma thresholds; if bad frames pass, lower them.
- **Regenerate with:** `python -m astrometricslib.scripts.spectral_registration_quality_analysis "M 13" [--date 2026-05-23] [--camera "ZWO ASI 533MM Pro"] [--sweep-filters]`; `python -m astrometricslib.scripts.run_empirical_validation`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/utilities/test/test_spectral_registration_quality.py`.
- **Raw record:** None kept.

### SPE-30

**Signal-to-noise at the classifying lines, and the class gap against signal-to-noise**

- **Claim:** Two things are stored. First, each spectrum's signal-to-noise per resolution element inside the cores of the six line indices (H-beta, H-alpha, Mg b, Na D and the two TiO bands), using the measured line spread; its run median is a new checkpoint-1 roll-up. Second, a table made by degrading the stored high-signal-to-noise spectra with white noise, classifying each copy with `classify_spectral_type`, and recording the gap to the next class and to the second-best reference at each signal-to-noise. Both are on the same scatter scale (see Limits). The class letter agrees with the spectrum's own undegraded class in 65 percent of copies at a signal-to-noise of 3, 84 at 5, 94 at 8 and 99 at 30, so noise alone moves the class at the low end; the class separation (a gap at or above the limit) is reached from a signal-to-noise of 20 and the subtype separation never, which is a statement about the classifier's confidence, called confidence-limited, not about whether the classes can be told apart.
- **Settings it supports:**
  - code constants `DEFAULT_SNR_GRID` and `REACHED_SHARE` = 0.5 in `astrometricslib/pipelines/spectroscopy/processing/class_gap_calibration.py`. Relation: sanity check only ([SPE-D25](#design-estimates)). <!-- impl: astrometricslib.pipelines.spectroscopy.processing.class_gap_calibration.REACHED_SHARE -->
  - the stored table `astrometricslib/pipelines/spectroscopy/data/class_gap_against_snr_zwo_asi_533mm_pro.json` (one file for each camera, with its definition version, ambiguity threshold and estimator), read by `class_gap_for_snr`, which gives `None` and a reason when the file is missing, does not read, or does not match the code. Nothing in the pipeline calls it. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.class_gap_calibration.class_gap_for_snr -->
- **Status:** Partly measured. The line signal-to-noise is measured on 83 stored spectra with errors; the table is made from 53 spectra of 15 fields, injection only, and the white-noise assumption is not tested against real faint spectra.
- **Data you need:** Stored spectra with a catalog type on the O-to-M ladder, a response-corrected spectrum and a signal-to-noise of 30 or more by the spectrum's own scatter, from several star fields.
- **Procedure:**
  1. Select the spectra, degrade each to every grid value with five noise draws, classify, and take medians and the shares of cases whose gap is at least `AMBIGUOUS_RMS_GAP` (0.02). The uncertainty is the 16th and 84th percentile over 400 resamples of the star fields, for the median gap and for each share; the range with each field left out in turn is stored too. Each row also holds the share of copies whose class letter equals the spectrum's own undegraded class, and the table holds the native class agreement for each field.

```bash
python -m astrometricslib.scripts.calibrate_class_gap_against_snr
```

  The script `astrometricslib/scripts/calibrate_class_gap_against_snr.py` does this and, with `--apply`, stores the table. <!-- impl: astrometricslib.scripts.calibrate_class_gap_against_snr.select_samples --> <!-- impl: astrometricslib.pipelines.spectroscopy.processing.class_gap_calibration.class_gap_table -->

  1. For the line signal-to-noise, call `line_window_signal_to_noise` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices.line_window_signal_to_noise --> on a stored spectrum's response-corrected brightness and errors.

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** For each signal-to-noise: the median gap to the next class and to the second-best reference with its range, the share of cases at or above the ambiguity limit, the share of cases whose class letter equals the catalog's, and the median distance in subtype steps. The share of copies that keep the spectrum's own undegraded class (this isolates what noise did). A level is "reached" where at least half of the cases pass at that value and at every higher one; when no value passes, the verdict is "confidence-limited at this resolution".
- **Our result:** 2026-10-23 and 2026-10-24, scratch copy, `science/s5/real_spectra_snr.py` and `science/s5/run_class_gap.py`. Line signal-to-noise on 83 spectra with errors: median 54.0 (interquartile range 24.8 to 93.4) on the scatter scale, against 130.3 (23.6 to 361.9) when the extractor's per-sample variance was used; the whole-spectrum scatter estimate of the same spectra has median 22.8, so the line value is 1.9 times it (5.5 times before the change, and the variance-based whole-spectrum value is 4.9 times it). Class-gap table, 53 spectra, 15 fields, five draws, 400 field resamples, shares with 16 to 84 percent intervals. Undegraded: median gap to the next class 0.0302 (0.0266 to 0.0424), class separated 0.69 (0.62 to 0.74), subtype separated 0.16 (0.11 to 0.19), class equals catalog 0.67 (0.59 to 0.74). By signal-to-noise 3, 5, 8, 12, 20, 30: class separated 0.17, 0.23, 0.35, 0.46, 0.60, 0.64; subtype separated 0.00, 0.00, 0.00, 0.00, 0.04, 0.12; class equals catalog 0.54, 0.63, 0.68, 0.68, 0.68, 0.68; class equals own undegraded class 0.65 (0.56 to 0.73), 0.84 (0.79 to 0.88), 0.94, 0.95, 0.98, 0.99 (0.98 to 1.00). Native class agreement by field: Albireo 0.50 (n 6), Alcor 1.00 (1), Aldebaran 1.00 (1), Alhena 0.00 (1), Alnath 0.00 (1), Deneb 1.00 (2), M 13 0.86 (7), M 27 0.86 (7), M 57 0.50 (2), Mirach 0.50 (8), Mirfak 1.00 (1), Navi 0.25 (6), Schedar 0.83 (6), Sirius 0.00 (1), Vega 1.00 (3). The agreement with the catalog stays near 0.68 as noise falls, so it is limited by the catalog labels and the classifier, not by noise; it is carried by a few fields (several have one spectrum). Class separation is reached from a signal-to-noise of 20; subtype separation is confidence-limited. Sample: 53 spectra; held out by star field.
- **Verdict:** Not judged.
- **Limits:** Nothing is fitted, so no spectrum is held out for training; the uncertainty is found by resampling the star fields, and 15 fields is a small number. The noise is white and Gaussian, and real spectra also carry error that does not shrink with exposure (response, sky residue), so the table says what noise alone does. The classifier ignores the errors (it ranks by relative RMS), so the gap changes with noise only through the fit. The catalog type is a label with its own scatter (SIMBAD types come from many sources). The signal-to-noise is the estimate from the spectrum's own scatter; the per-sample-variance estimate stored beside it reads about five times higher on these spectra, so it must not be used to read the table. The line signal-to-noise is on the same scatter scale: it reads `estimate_spectrum_signal_to_noise` on the stretch within 6 resolution elements of each line (an unmeasured choice), so it is local and uses 12 or so elements; the errors only decide which samples are usable. The share of copies that equal the catalog class is a mix of noise and the catalog's own scatter, which is why the share that equals the spectrum's own undegraded class is given beside it.
- **To tune for your setup:** Rebuild the table after a change of classifier, references or instrument response, with `--apply`. Change `REACHED_SHARE` to demand a larger share.
- **Regenerate with:** `python -m astrometricslib.scripts.calibrate_class_gap_against_snr --apply`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_class_gap_calibration.py` (the injected noise reads the target signal-to-noise, the verdict logic, the field resampling, the lookup that never gives a better row and refuses a table of another camera, version, threshold or estimator, the shares' intervals and the undegraded-class share) and `astrometricslib/pipelines/spectroscopy/test/test_uncertainty_checkpoints.py` (the new checkpoint metric).
- **Raw record:** `astrometricslib/pipelines/spectroscopy/data/class_gap_against_snr_zwo_asi_533mm_pro.json` is the stored table.

### SPE-31

**Which spectra are worth feature detection: recovery of injected lines against signal-to-noise**

- **Claim:** Below a signal-to-noise of about 7 per resolution element, the feature detector finds no realistic line. Lines with a depth of 0.30 (30 percent of the continuum) injected into real faint spectra were reported as detected in 2 of 265 Balmer cases and 3 of 298 other cases at a signal-to-noise of 1.5 to 4.5, and in 2 of 35 and 1 of 39 at 4.5 to 7. Above that, the share found depends on the line. At a signal-to-noise of 35 and above and a depth of 0.30 (23 spectra of 12 targets), the red lines (H-alpha, H-beta, Mg b, Na D) were found in 97 of 108 cases (0.90) with the reference-spectrum shape and 104 of 108 (0.96) with a Gaussian of the resolution element's width. The blue lines (H-gamma, H-delta, Ca H&K, G band) were found in 13 of 74 (0.18) and 18 of 74 (0.24). A pooled curve over both groups levels off near 0.5 to 0.65, but that is the mix of the two groups and not a limit of the detector. Pooled over depths, the recovery is 25 percent where the line depth times the signal-to-noise is about 5, and 50 percent at 10 to 12. The same measure that gates the whole spectrum at 1.5 is used, so the floor for absorption-feature detection is set at 7. Emission lines are tested from 1.5 (see [SPE-32](#spe-32)).
- **Settings it supports:**
  - code constant `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` = 7.0 in `astrometricslib/pipelines/spectroscopy/processing/spectrum_signal.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE -->
  - code constant `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE` = 1.5, kept for the "no measurable spectrum" decision and the input-quality check. It is also the floor for the emission-line test ([SPE-32](#spe-32)). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.MINIMUM_SPECTRUM_SIGNAL_TO_NOISE -->
- **Status:** Partly measured. The injected lines are model shapes put into 94 real spectra of 17 targets, not real faint lines; the cut was read from curves of the detector's "detected" verdict only. The emission-line detector is measured separately in [SPE-32](#spe-32).
- **Data you need:** Stored spectra with their errors and a response-corrected brightness, from several star fields, bright enough that noise can be added to reach a range of signal-to-noise values, and where the detector finds none of the lines to be injected at the start.
- **Procedure:**
  1. Select spectra from many targets and split them into a tune half and a held-out half by spectrum (here 49 and 45). Degrade each by adding noise that follows the spectrum's own error shape, to target signal-to-noise values of the spectrum as stored, 60, 22, 9 and 4, measured with `estimate_spectrum_signal_to_noise`. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.estimate_spectrum_signal_to_noise -->
  2. Add a dip with the shape of a blurred reference spectrum (the Balmer lines from an A0V template, Ca II H&K and the G band from G2V, Mg b and Na D from K0V) at depths of 0.03, 0.06, 0.10, 0.17 and 0.30 of the continuum, for three groups of lines so that neighboring lines do not interfere.
  3. Run `detect_named_features` on each copy and count the lines reported as "detected". Count only lines the same detector did not report on the spectrum before the injection. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.detect_named_features -->
  4. Fit the share detected against signal-to-noise for each depth, and against depth times signal-to-noise for all depths, with a logistic curve that levels off below 1. Fit the tune half and the held-out half separately.
  5. Theory check: the depth uncertainty the detector reports, times the signal-to-noise, has a median of 0.70 to 1.03 across six signal-to-noise bins. The detector's reported errors are of the size that the noise theory of a line depth gives (R. Cayrel, "Data Analysis", IAU Symposium 132, pp. 345-353, DOI 10.1017/S0074180900035269; a web search confirmed that this paper exists, but its text was not read, so its exact factor is not quoted here), so the weak recovery at low signal-to-noise is not caused by an overstated error. A line needs a depth of about 5 divided by the signal-to-noise to be found a quarter of the time, which is the 25 percent crossing found above.
  6. Split the lines into red (H-alpha, H-beta, Mg b, Na D) and blue (H-gamma, H-delta, Ca H&K, G band) and repeat the count at a signal-to-noise of 35 and above, with three controls. Use a Gaussian line of the resolution element's width in place of the reference shape. Use a line-free twin of each spectrum (a smooth continuum with noise at the same signal-to-noise) with the same injected line. And compare the detector's thresholds, depth uncertainties and verdict rules on the real spectrum with the twin's. A matched-filter statistic (a statistic that weights each pixel by the line shape) with central matching of the control distribution was also tried, tuned on the tune half and checked on the held-out half, with two null tests (shifting the wavelengths by a fixed amount, and shuffling blocks of the residual).
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The share of injected lines reported as detected in each signal-to-noise bin, for each depth and class of line, with the Wilson 95 percent interval; the level the curve reaches at high signal-to-noise (its ceiling); and the signal-to-noise at which it crosses 10, 25 and 50 percent.
- **Our result:** 2026-11-01, a scratch copy of the library, code version da45b4e9. Data: 94 spectra of 17 targets (49 tune, 45 held out), 275 noise-degraded copies, each with 5 depths of injection. Lines reported as detected at a depth of 0.30: signal-to-noise 1.5 to 4.5, 2 of 265 Balmer and 3 of 298 other; 4.5 to 7, 2 of 35 and 1 of 39; 7 to 10, 15 of 154 and 12 of 177; 10 to 15, 3 of 28 and 1 of 28; 15 to 22, 9 of 56 and 17 of 67. At lower depths the shares are lower still (0.10: 1 of 35 and 0 of 39 at 4.5 to 7). The pooled curve levels off at 0.5 to 0.65 at depths 0.17 and 0.30 (all spectra: Balmer 0.51 and 0.63, other 0.59 and 0.66). That level mixes red and blue lines, which behave very differently (see the follow-up below), so it is not a ceiling of the detector. At a depth of 0.30 the curve crosses 25 percent at a signal-to-noise of 16 to 17 (tune 17.8 and 17.7, held out 14.8 and 15.9 for Balmer and other lines) and 50 percent at about 30 (tune 31.1 and 28.6, held out 32.7 and 30.4). Pooled over depths against depth times signal-to-noise, the curve crosses 25 percent at about 5 in both halves and 50 percent at 12 and 13 (held-out and tune halves of the Balmer lines) and at 9 and 12 (held-out and tune halves of the other lines); pooled over all spectra, 12 for the Balmer lines and 10 for the others. The detector re-run on the stored spectra agreed with the stored verdicts in 1,811 of 1,813 comparisons. Follow-up on the ceiling, 2026-11-01, code commit b93b3a18, the same 94 stored spectra (49 tune, 45 held out); detector verdict "detected", depth 0.30, signal-to-noise 35 and above, 23 spectra of 12 targets. Red lines: 97 of 108 (0.90, 95 percent interval 0.83 to 0.94) with the reference-spectrum shape and 104 of 108 (0.96, 0.91 to 0.99) with a Gaussian. Blue lines: 13 of 74 (0.18, 0.11 to 0.28) and 18 of 74 (0.24, 0.16 to 0.35). A line-free twin with a Gaussian line raises the blue share only to 35 of 74 (0.47, 0.36 to 0.59), and the red share is unchanged (98 of 108). At signal-to-noise 15 to 35 the blue shares are 10 of 116 (0.09) and 19 of 116 (0.16), against red 101 of 181 (0.56) and 108 of 181 (0.60). The causes, as far as they were separated: (1) Local noise at the blue end. The depth uncertainty on the real spectra at the blue lines (Ca H&K 0.056, H-delta 0.026) is larger than the twin's (0.034 and 0.016) at a signal-to-noise of 35 and above, and the whole-spectrum signal-to-noise does not describe it. (2) Extra scatter in the blue shoulders of real spectra. Its origin is inferred from the comparison with the twin and was not measured. (3) The rule for a dip shared by two names (a blend rule). It affects 8 percent of lines at a signal-to-noise of 35 and above, including 10 of 17 H-gamma lines. Without it the held-out recovery at 35 and above rises from 0.61 to 0.71 with the reference shape and from 0.68 to 0.80 with a Gaussian. (4) The injection shape. On a noiseless flat spectrum, a "0.30" Ca H&K line made from the reference shape measures only 0.067 deep, so this is a flaw in the test, not in the detector. The detector's control threshold on the real spectrum is about 2 to 2.4 times the twin's for red and blue lines alike, so it does not separate the two groups. A better calibration was tested and is not justified. On the held-out half, today's detector found 0.61 (51 of 83) at signal-to-noise 35 and above and 0.38 (56 of 146) at 15 to 35, with a false rate of 2.1 percent (21 of 1,024) on shuffled blocks and 0.6 percent (3 of 495) on shifted wavelengths. The matched filter with central matching (p at or below 0.0005) found 0.61 (51 of 83) and 0.52 (76 of 146), with a shuffle false rate of 1.6 percent (16 of 1,023) against the promised 1 percent, and a shift rate of 0.6 percent (3 of 495). The gain is at 15 to 35 only, and none at 35 and above. Shared dips, measured later on the same held-out spectra with the working-tree detector that followed commit d5725944: when two named lines find one dip, both now keep their verdicts and each names the other, where one was set to inconclusive before. With a Gaussian line one resolution element wide at a depth of 0.30, recovery at a signal-to-noise of 35 and above rose from 56 of 83 (0.675) to 66 of 83 (0.795, Wilson 95 percent interval 0.696 to 0.868), from H-gamma (2 of 10 to 8 of 10) and the G band (7 of 13 to 11 of 13). At a signal-to-noise of 7 and above, false detections stayed at 3 of 495 on shifted spectra and went from 21 to 24 of 1024 on shuffled spectra (2.3 percent, interval 1.6 to 3.5 percent); the 3 added are second names of dips that were already false, and the same 15 of 44 spectra carry a false detection. Of 247 stored spectra, 23 change verdict, all on H-gamma or the G band. Quality counts count a shared dip once. The study scripts are `work/issue144_shared_dip/s1_inputs.py`, `s2_detect.py` and `s3_report.py` in the scratch folder of the 134 validation.

  2026-12-07, shared dips. A dip is now shared when two features of the same kind measure centers within one resolution element and at least one of them is detected or possible. Both get `blended_with`, whatever the partner's verdict, and `blend_owner` names the line the star's reference type expects when it expects one and essentially none of the other (B stars give H-gamma, K stars give the G band). Verdicts are unchanged. On the 719 stored spectra, 36 of 64 G band and H-gamma pairs with at least one reported were not fully labeled before, and 0 of 80 after. The depth fix of the same day is in [SPE-42](#spe-42).
- **Verdict:** Not judged.
- **Limits:** The injected dips are model shapes with the depth and width of a blurred reference line, put on the stored faint spectra, so the result says what the detector does with a clean line in real noise; it does not show how often real faint lines look like this. The noise added follows the spectrum's own error shape, and real error also contains parts that do not shrink with exposure (sky residue, the instrument response). The cut of 7 is read from the curves at the lowest signal-to-noise where any realistic line is found; the share at 4.5 to 7 rests on 35 and 39 cases, so it is a floor, not a fitted point (no curve reaches 90 percent, so there is no 90 percent point). Only the "detected" verdict was counted; "possible" was not. An extended target is not held to the cut. The emission-line detector is measured in [SPE-32](#spe-32). Zero-order brightness does not predict this signal-to-noise tightly enough to skip stars before they are read (scatter about 0.4 in log10 across the studied targets), so the cut is applied after the spectrum is extracted. The lines used were the eight named features of `detect_named_features`; other features were not tested. The study is run on one telescope and camera. The red and blue split rests on 23 spectra of 12 targets at a signal-to-noise of 35 and above. The Wilson intervals treat the trials as independent, but the lines of one spectrum share its noise, so the true intervals are wider. The lines are model lines. The extra blue scatter has a cause that is inferred, not measured. The shuffle false rate of the detector (2.1 percent) stays above the 1 percent that its thresholds promise, and the shift test has no H-delta or Ca H&K trials, so it says nothing about those two lines. Decision (2026-11-29): The spectrum of any star below this limit is dropped after extraction and not stored, before analysis, classification and any catalog download, and one job warning counts the dropped spectra. The stack's target star is kept and flagged. The emission-line test is then run only on spectra at or above the limit; the 1.5 floor of [SPE-32](#spe-32) still holds for the target star and extended targets.
- **To tune for your setup:** Run the procedure on your own faint spectra, find the signal-to-noise below which no injected line of the depth you care about is found, and set `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` to it. Rebuild it after any change to the feature detector or the instrument response.
- **Regenerate with:** There is no script in the repository. The study scripts are kept in the scratch folder of the 134 validation (`work/feature_limit/scripts`: `inject.py`, `analyze_inject.py`, `extra.py`, `theory.py`; the red and blue follow-up is in `work/issue144_ceiling`, with its tables in `out`). Issue #144 tracks making the procedure a script.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_spectrum_signal_gate.py` (a spectrum below the limit keeps its signal-to-noise and gets no absorption features, response-corrected spectrum or type, but still gets the emission-line test; one below 1.5 gets nothing; an extended target is not held to the limit; one above is analyzed as before) and `astrometricslib/pipelines/spectroscopy/test/test_star_selection.py` (the filters that run before extraction).
- **Raw record:** None kept.

### SPE-32

**How faint a spectrum the emission-line detector can work on: recovery of injected emission lines against signal-to-noise**

- **Claim:** The emission-line detector works well below the signal-to-noise of 7 that the absorption-feature test needs, so its floor is the 1.5 that separates a spectrum from noise. An emission line added to real spectra is reported as detected in a share that follows the line's height (its strength, as a fraction of the local continuum) times the signal-to-noise. For a box-shaped line (the detector's own model) the curve levels off at about 0.6 (held out 0.60, 68 percent interval 0.57 to 0.65) and reaches 50 percent where strength times signal-to-noise is about 7.7. For a Gaussian line of the resolution element's width it levels off at about 0.4 and never reaches 50 percent. The recovery falls at high signal-to-noise for a line of fixed strength. The detector's own estimate of a line's amplitude uncertainty, as a share of the continuum, is 0.18 at a signal-to-noise of 4.5 to 7 and 0.48 at 55 to 130, so it does not shrink as the signal-to-noise grows. At a signal-to-noise of 1.5 to 7, a box line as tall as the continuum is found in 28 to 54 percent of cases and one three times as tall in 86 to 90 percent, while a line 0.3 times as tall is found in 3.5 to 8.5 percent. The false rate on line-free spectra at this signal-to-noise is about 0.6 percent of runs. So a star between 1.5 and 7 is tested for emission lines, and only strong lines are found.
- **Settings it supports:**
  - code constant `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE` = 1.5 in `astrometricslib/pipelines/spectroscopy/processing/spectrum_signal.py`, as the floor for the emission-line test in `analyze_spectrum`. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.MINIMUM_SPECTRUM_SIGNAL_TO_NOISE -->
- **Status:** Partly measured. The injected lines are model shapes put into 94 real spectra of 17 targets, no real faint emission star was tested, and the code that applies the floor was changed after the commit that was measured.
- **Data you need:** Stored spectra with their errors, from several star fields, bright enough that noise can be added to reach a range of signal-to-noise values, and where the detector reports no emission line to begin with.
- **Procedure:**
  1. Use the 94 spectra of [SPE-31](#spe-31) (49 tune, 45 held out). Degrade each, with three noise draws, to target signal-to-noise values of 60, 35, 22, 14, 9, 6, 4 and 2.5 (and the value as stored), by adding noise that follows the spectrum's own error shape, as in SPE-31.
  2. For each copy, add emission lines in two groups of four named lines each, so that neighboring lines do not interfere. Each line is added at 0.03, 0.1, 0.3, 1 and 3 times the local continuum, with a box profile (the detector's own model, with half the width of the resolution element) or a Gaussian profile (full width at half maximum equal to the resolution element). The local continuum is a running median over five resolution elements.
  3. Run `detect_emission_lines` on each copy as the pipeline calls it for a point-like source, and count the lines reported "detected". Count only lines that the detector did not report on the spectrum before the injection. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.detect_emission_lines -->
  4. Fit the share detected against strength times signal-to-noise with a logistic curve that levels off below 1, for the tune half, the held-out half and both. Also tabulate it by strength and signal-to-noise, and against strength divided by the detector's reported amplitude uncertainty.
  5. For the false rate, run the detector on line-free copies: the spectrum with its wavelengths shifted by -250, 150 and 350 Å, and with blocks of its residual shuffled (two shuffles). Do this on every stored spectrum at its own noise, and on the degraded copies. Leave out spectra that already show a detected line.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The share of injected lines reported as detected, by strength and signal-to-noise, with Wilson 95 percent intervals; the ceiling of the curve and where it crosses 10, 25 and 50 percent; the share of line-free runs that report any detected line, and the share that call the spectrum an emission-line source (two or more detected lines).
- **Our result:** 2026-11-01, a scratch copy of the library, code commit b93b3a18. Data: the 94 stored spectra of 17 targets of SPE-31, 107,110 trials (53,555 for each shape). Box shape, share detected by signal-to-noise 1.5 to 3, 3 to 4.5, 4.5 to 7: at strength 1, 0.28, 0.45 and 0.54; at strength 3, 0.86, 0.90 and 0.86; at strength 0.3, 0.035, 0.068 and 0.085; at strength 0.1 under 0.01. At a signal-to-noise of 55 to 130 the same strengths give 0.17 (strength 1), 0.60 (strength 3) and 0.08 (strength 0.3). Gaussian shape at 1.5 to 3, 3 to 4.5 and 4.5 to 7: at strength 1, 0.16, 0.27 and 0.31; at strength 3, 0.55, 0.69 and 0.63; at strength 0.3, 0.011, 0.026 and 0.023. Fit against strength times signal-to-noise, box: ceiling 0.62 on the tune half (68 percent interval 0.58 to 0.67), 0.60 held out (0.57 to 0.65), 0.61 on both; 10, 25 and 50 percent at 2.0, 3.4 and 7.7 held out (50 percent at 7.65 tune, 7.68 both; 68 percent interval for both 6.85 to 8.54); the curve never reaches 90 percent. Gaussian: ceiling 0.44 tune, 0.41 held out (0.37 to 0.45), 0.42 both; 10 and 25 percent at 2.9 and 5.2 held out; 50 percent not reached. The detector's amplitude uncertainty as a share of the continuum, median over lines, is 0.32 at a signal-to-noise of 1.5 to 3, 0.22 at 3 to 4.5, 0.18 at 4.5 to 7, 0.20 at 7 to 10, 0.28 at 10 to 15, 0.36 at 15 to 22, 0.44 at 22 to 35, 0.43 at 35 to 55 and 0.48 at 55 to 130; white noise alone would make it fall as one over the signal-to-noise. Measured against the line's height divided by that uncertainty, a box line is found in 0.62 of cases at 5 to 6, 0.95 at 6 to 8 and 0.99 or more at 8 and above (5,081 of 5,082 at a signal-to-noise of 1.5 to 7, 2,612 of 2,615 at 7 to 22, 851 of 856 at 22 to 130); a Gaussian line is found in 0.81, 0.75 and 0.84 of those cases. By line, a box line of strength 1 at a signal-to-noise of 22 and above is found in 0.30 of H-beta, 0.30 of He II 4686, 0.27 of [O III], 0.25 of He I 5876, 0.15 of [O I] 6300, 0.13 of H-alpha + [N II], 0.08 of [S II] and 0 of 198 [Ar III] 7136 cases. False rates, stored spectra at their own noise (226 spectra, signal-to-noise 1.5 and above): with shifted wavelengths 4 of 678 runs report any detected line (0.6 percent, interval 0.2 to 1.5) and with shuffled blocks 0 of 452 (0 to 0.8); none is called an emission-line source. On the degraded copies from the SPE-31 selection at a signal-to-noise of 1.5 and above, 23 of 4,122 shifted runs (0.6 percent) and 11 of 2,748 shuffled runs (0.4 percent) report any detected line, and 1 of 4,122 and 0 of 2,748 are called emission-line sources; below a signal-to-noise of 4.5 the rate is 0.6 percent for both, and at 4.5 to 7 it is 0.6 percent shifted (4 of 624) and 0 of 416 shuffled. Copies with nothing injected report a detected line in 3 of 2,179 cases at 1.5 to 3, 2 of 1,979 at 3 to 4.5, 1 of 1,619 at 4.5 to 7 and none above 7. Of 240 stored spectra analyzed, 2 have a detected emission line (M 57 and Capella); 1 of 100 at a signal-to-noise of 7 or more.
- **Verdict:** Not judged.
- **Limits:** The injected lines are model shapes on real spectra, so the result says what the detector does with a clean line in real noise, not how often real faint emitters look like this. No real faint emission star was tested; the only two stored spectra with a detected line are M 57 (a nebula) and Capella, and neither is a faint emission star. The Wilson intervals treat the trials as independent, but the lines of one spectrum share its noise, so the true intervals are wider. The explanation that the amplitude uncertainty includes structure the continuum fit cannot follow is inferred from the trend with signal-to-noise and was not isolated by a separate test. The false-rate runs use shifted or shuffled copies of the spectra, which keep the real noise but not a real faint star's lines. The code that applies the floor (`analyze_spectrum` calling the detector from 1.5) was changed after commit b93b3a18; the measurements ran the detector directly, with the call the pipeline makes, and the change was checked only with unit tests. One telescope and camera. The thresholds of the detector (5 and 3 error bars) were not changed.
- **To tune for your setup:** Run the procedure on your own spectra. Find the signal-to-noise below which no injected line of the strength you care about is found with an acceptable false rate, and set the floor for the emission-line test to it. If the false rate is too high at the low end, raise `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE`; it also gates the whole spectrum, so that changes the other tests. Rebuild after any change to the detector.
- **Regenerate with:** There is no script in the repository. The study scripts are kept in the scratch folder of the 134 validation (`work/issue144_emission/scripts`: `run_emission.py`, `analyze.py`, `analyze_unc.py`, `check_stored.py`; tables in `out`). Issue #144 tracks making the procedure a script.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_spectrum_signal_gate.py` (a spectrum between 1.5 and 7 with a strong injected emission line reports it and gets no features or type; below 1.5 nothing is tested) and `astrometricslib/pipelines/spectroscopy/test/processing/test_emission_line_detector.py`.
- **Raw record:** None kept.

### SPE-33

**Naming spectral stars with a sky map fitted from registered stars, and keeping strong unnamed stars**

- **Claim:** With no solved stack, a tangent-plane map fitted from registered detections names detections by catalog sky position, with few chance names, even when stored pixel positions lie on several pixel grids. A star that stays unnamed keeps its spectrum at the feature-analysis signal-to-noise or above, under a position-based id.
- **Settings it supports:**
  - code constant `_SKY_MAP_MINIMUM_STARS` = 12. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SKY_MAP_MINIMUM_STARS -->
  - code constant `_SKY_MAP_MATCH_RADIUS_PX` = 3.0. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SKY_MAP_MATCH_RADIUS_PX -->
  - code constant `_SKY_MAP_CLIP_FLOOR_PX` = 1.0. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SKY_MAP_CLIP_FLOOR_PX -->
  - code constants `_SKY_MAP_MAXIMUM_MEDIAN_ERROR_PX` = 1.0, `_SKY_MAP_MINIMUM_KEPT_FRACTION` = 0.5 and `_SKY_MAP_MINIMUM_SPAN_FRACTION` = 0.5. Relation: sanity check only; these are design limits. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SKY_MAP_MAXIMUM_MEDIAN_ERROR_PX --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SKY_MAP_MINIMUM_KEPT_FRACTION --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SKY_MAP_MINIMUM_SPAN_FRACTION -->
- **Status:** Partly measured. Two star fields and one camera, checked against catalog positions and not a plate solution.
- **Data you need:** A spectral stack with no plate solution, of a target whose catalog rows came from more than one camera or stack, and a second target where they did not.
- **Procedure:**
  1. Run `processing.spectroscopy.run(target)` and count named detections, stored stars and stars at a signal-to-noise of 7 or above.
  2. Refit the map with 5-fold hold-out and with random subsets of 6 to 24 stars, and record the largest held-out error.
  3. Repeat the naming with detections shifted by 8 fixed offsets, to count chance names.
- **Acceptance criterion:** Set after the result: matches flat across the radius, chance names far below real names, no temporary star ids stored, and stored position-only stars carry no catalog-derived values.
- **What to look at:** Named detections against shifted-control names, held-out map error, and which stored names changed.
- **Our result:** 2026-11-01, a scratch copy of the library, code version d5725944 plus this change, one run per target. Cause of the original loss: a catalog row keeps the pixels of the first pass that found the star, so one target's rows sit on several grids (M 27: 6768 rows on the Nikon grid and about 1466 on 7 ZWO grids). Held-out map error, median and largest: M 27 0.10 and 0.92 px; Mirach 0.65 and 1.25 px. Named detections: M 27 67 to 400, against a mean of 1.25 with shifted positions; Mirach 92 to 92, against at most 1. Stored stars at a signal-to-noise of 7 or above and named: M 27 13 to 108; Mirach 3 to 3. Position-only stars stored: 6 on each target. Of M 27's 102 strong unnamed stars, 96 are now named and 6 are position-only. An independent affine check agreed on 73 of the 96 names, could not confirm 22 and differed on 1, a close pair (HD 345343A and B). No uncertainty was estimated on the counts. These are in-sample results: the limits were set on these two fields.
- **Verdict:** Not judged.
- **Limits:** Registration had also given some chance names: 15 M 27 names changed, and rows named wrongly by earlier runs keep those names until overwritten. The route through a solved stack is covered only by a unit test on real-data terms. Stored position-only spectra have no neighbor correction or contamination check. The span limit was changed after these runs to measure against all detections; both fields span 93 percent or more by the earlier measure, but the runs did not exercise that code. Run time on M 27 rose from 779 s to 3539 s on a shared, uncontrolled machine, because many more stars are analyzed; the cause per star was not measured.
- **To tune for your setup:** Repeat the hold-out and shifted-control checks on your own field and set the radius where matches stop rising and chance names stay low.
- **Regenerate with:** There is no script in the repository. The study scripts are `issue144_gridcheck.py`, `issue144_skyfit_design.py`, `issue144_skyfit_run.py` and `issue144_skyfit_compare.py` in the scratch folder of the 134 validation.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_spectral_star_registration.py` and `astrometricslib/pipelines/spectroscopy/test/test_star_selection.py`.
- **Raw record:** None kept.

### SPE-34

**Whether the neighbor wing correction helps: model neighbors injected beside real stars**

- **Claim:** The fit's residual limit of 2 percent does not tell good wing corrections from bad ones, so the correction is turned off. A rough geometric estimate of the neighbors' share of a star's box light works as a warning only.
- **Settings it supports:**
  - code constant `NEIGHBOR_WING_CORRECTION_IS_ON` = `False` in `astrometricslib/pipelines/spectroscopy/pre_processing/neighbor_wing_correction.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.NEIGHBOR_WING_CORRECTION_IS_ON -->
  - code constant `MAXIMUM_TRUSTED_RELATIVE_RESIDUAL` = 0.02 in `astrometricslib/pipelines/spectroscopy/pre_processing/neighbor_trail_deblending.py`. Relation: challenged by this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending.MAXIMUM_TRUSTED_RELATIVE_RESIDUAL -->
- **Status:** Partly measured. The neighbors are model neighbors made from real trails and put on real images; the correction on the real stars (46 corrected on M 13, 40 on Albireo) was not tested directly.
- **Data you need:** A spectral stack of a crowded field and one of a sparser field, with the stored cross-trail blur of the camera, and the extraction inputs of the stars (their positions and traces).
- **Procedure:**
  1. Capture the extraction inputs of every star on the image. Cut the trails of well isolated stars into two donor sets (A and B). Make a field blur from each set, to test a blur measured on the same image.
  2. For each star that is not itself a donor, add one to three donor trails beside it. The offset across the trail is drawn log-uniform from 4 to 60 px on either side, and the donor-to-star flux ratio log-uniform from 1 to 100. Even-numbered stars with donors of set A form the tune set, odd-numbered stars with donors of set B the held-out set.
  3. Extract the star again on the changed image. The truth is the change in the star's own extracted flux. For each method, the flux error is the sum over the spectrum of (flux after the injection, less the method's wing, less the flux before) divided by the flux before. The methods are no correction, the library fit (`correct_neighbor_wings`, with its 2 percent gate), the stored blur at stretch 1.0 (d1), the same with the stretch fitted on the image, the field blur, and each of these with the sky taken off as the extractor does it (`+sky`, as in `sky_aware_neighbor_wing_flux`). <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.correct_neighbor_wings --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending.sky_aware_neighbor_wing_flux -->
  4. Report the median absolute flux error with a 95 percent interval from resampling stars (not injections), the median signed error, and the share of injections where a method is closer to the truth than no correction. Split by whether the library gate passed, whether the trace moved by 0.3 px or more, the neighbor count and the star's brightness.
  5. For the estimate (`neighbor_share_estimate`, which is the d1 plus sky method summed over the spectrum and divided by the sum of the positive box flux), bin it into below 0.03, 0.03 to 0.1, 0.1 to 0.3, 0.3 to 1 and above 1, and give the share of injections in each bin whose true neighbor share was 10 percent or more. The true share is the added flux divided by the flux after the injection. Also give the rank correlation of estimate and true share. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.neighbor_share_estimate -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** Whether stars that pass the residual limit have a smaller flux error with the correction than without; the signed error (a negative value means too much was taken out); the share of injections improved; the stars with many neighbors; the stars whose trace moved; and whether the estimate separates large shares from small ones.
- **Our result:** 2026-11-01, a scratch copy of the library, code commit b93b3a18. M 13: 1,439 injections (710 tune, 729 held out). Albireo: 870 (428 tune, 442 held out). Held-out tables, median absolute flux error without and with the library correction, for injections whose fit passed the gate: M 13 0.725 and 0.694 (256 injections of 103 stars; the gate passed on 256 of 705, and on 245 of 683 in the tune set), Albireo 0.518 and 0.462 (145 of 432; 72 of 416 in the tune set). The correction was closer to the truth than none in 0.32 of those M 13 injections and 0.54 of the Albireo ones. The median signed error with the correction was -0.671 on M 13 (-0.013 without) and -0.342 on Albireo (+0.113 without): too much was taken out. Over all held-out injections the median error was 0.326 without and 0.438 with the correction on M 13, and 0.276 and 0.289 on Albireo. For crowded stars (nine or more neighbors, M 13 held out, 164 injections of 41 stars) the error was 0.126 with no correction, against 0.205 for the stored blur and 0.346 to 0.412 for the fitted methods. When the injected neighbor moved the star's trace by 0.3 px or more, the error without correction was 1.908 on M 13 (314 injections) and 1.236 on Albireo (201), against 0.071 (415) and 0.078 (241) when it moved less; the cut at 0.3 px was chosen after seeing the outcome. Estimate bands, held out, share of injections with a true neighbor share of 10 percent or more (M 13, then Albireo): below 0.03, 0.04 (348 injections) and 0.19 (219); 0.03 to 0.1, 0.07 and 0.19; 0.1 to 0.3, 0.39 and 0.30; 0.3 to 1, 0.94 and 0.87; above 1, 0.97 and 0.92. Rank correlation of the estimate with the true share: 0.79 on M 13 and 0.65 on Albireo for all injections, and 0.81 and 0.68 where the original fit had failed; without the sky step, 0.61 and 0.52 for all injections. The median distance between estimate and true share was 0.120 and 0.147.
- **Verdict:** Not judged.
- **Limits:** The neighbors are model neighbors cut from real trails and put on real images, not real pairs. The 46 corrected stars of M 13 and the 40 of Albireo in the real run were not tested directly. Injected stars pass the gate partly because of the injected neighbor, which the fit then matches. The causes (a stretch that is too stiff, the trace moving, sky strips holding the neighbor's wing) are inferred from the splits, not measured one by one. The test with a blur measured from the field itself was void: it gave errors of 1.8 and above on Albireo, so it says nothing about the method. The 0.3 px trace cut depends on the outcome. Stars near the image edge were not validated, so the estimate is unvalidated there. The estimate is a ratio and can exceed 1 or fall below 0; it was tested at the stretch of 1.0 only. Two fields and one camera. The intervals resample stars, but injections on one star share its noise.
- **To tune for your setup:** Run the procedure on your own crowded fields with your camera's stored blur. If the correction gives smaller errors than none for the stars that pass the residual limit, and for crowded stars, set `NEIGHBOR_WING_CORRECTION_IS_ON` to `True` and the configuration option `subtract_neighbor_wings` to `True`. Use the bands of the estimate to decide what share you accept.
- **Regenerate with:** There is no script in the repository. The study scripts are kept in the scratch folder of the 134 validation (`work/issue144_wings`: `ip_capture.py`, `ip_inject.py`, `ip_final.py`, `ip_model.py`; the tables are in `out/final.txt`). Issue #144 tracks making the procedure a script.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_neighbor_wing_correction.py` (the pipeline leaves spectra alone while the correction is off, records the status and the estimate, and corrects when switched on) and `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_neighbor_trail_deblending.py`.
- **Raw record:** None kept.

### SPE-35

**How much of a spectrum must be usable for the feature tests: control windows and verdicts against the usable share**

- **Claim:** A spectrum needs about a quarter of its trail usable for the absorption-feature tests to be calibrated on its own noise (the chosen floor is 0.25; the random masking alone would put it at 0.5, see the decision under Limits). Real spectra were cut to a usable share of 0.8 down to 0.1 by masking random stretches, and the detector was rerun on each. At a usable share of 0.5 or more, 97.5 percent of the 276 runs kept every feature's p-value calibrated (269 of 276; each half and masking scheme at least 0.956). At 0.4 the share fell to 0.844, with the smallest masked runs having no control windows at all, and at 0.3 to 0.787. At 0.1 only 0.052 stayed calibrated, which is the case that turned the `feature_significance` gate red. The agreement of the verdicts with the full-spectrum verdicts falls slowly (0.94 at 0.8, 0.88 at 0.5, 0.77 at 0.3, 0.38 at 0.1), so it does not set a sharper floor than the control windows do.
- **Settings it supports:**
  - code constant `MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION` = 0.25 in `astrometricslib/pipelines/spectroscopy/processing/spectrum_signal.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION -->
  - code constant `MINIMUM_CONTROL_POSITIONS` = 20 in `astrometricslib/pipelines/spectroscopy/processing/spectral_feature_detector.py`, the number of control windows below which a feature gets no verdict ([SPE-24](#spe-24); it used to fall back to Gaussian p-values). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.MINIMUM_CONTROL_POSITIONS -->
- **Status:** Partly measured. The usable share was changed by masking real spectra, not by observing thin spectra, one telescope and camera were used, and the 72 spectra come from 13 targets.
- **Data you need:** Stored spectra of stars bright enough that a masked copy still has a continuum (signal-to-noise of 15 or more by `estimate_spectrum_signal_to_noise`), from several fields. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal.estimate_spectrum_signal_to_noise -->
- **Procedure:**
  1. From the stored spectra of copies of the library, keep one of each distinct spectrum (by a hash of its brightness values) with a signal-to-noise of 15 or more and at least 40 samples. Take the best brightness the pipeline would use: response-corrected when 90 percent of it is finite, else quantum-efficiency-corrected, else counts. Sort by hash, keep every fourth, and alternate tune and held-out halves down the list (36 and 36).
  2. For each spectrum, run `detect_named_features` on the whole spectrum for the reference verdicts. The stored `validFraction` is the share of the full trail the stored samples came from, so a spectrum of `n` samples came from `n` divided by that share. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.detect_named_features -->
  3. For each target share 0.8, 0.6, 0.5, 0.4, 0.35, 0.3, 0.25, 0.2, 0.15 and 0.1 of the full trail, keep that many samples (never more than the stored count) with two masking schemes, two draws each: (a) one contiguous stretch kept at a random position, and (b) one to three contiguous stretches removed at random positions. Drop the masked samples, as the pipeline does, and rerun `detect_named_features`.
  4. For each run record (a) how many control windows each feature window had (read by wrapping the detector's internal control measurement) and whether any covered feature's `p_value_method` was `"gaussian"`, and (b) among the features covered in both the masked and the full run, how many have the same verdict, and how many were `detected` or `possible` only in the masked run (new) or only in the full run (lost).
  5. Report by half and masking scheme: the share of runs with every covered feature calibrated, the share with fewer than 20 control windows for some feature window, the median and 5th-percentile smallest control count, and the verdict agreement. Pick the lowest share at which at least 0.95 of the runs are calibrated in both halves and both schemes.
  6. Check against real thin spectra: group the distinct stored spectra that have feature tests by their stored `validFraction` and count how many in each group have a Gaussian p-value.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The share of calibrated runs and the smallest control count at each usable share, and where the two masking schemes disagree (a contiguous stretch kept at a random place is harsher than the end cuts a trail makes in practice).
- **Our result:** 2026-12-05, scratch copies of the library, code version e76365a1. Data: 72 distinct spectra of 13 targets (Alcor, Albireo, Aldebaran, Deneb, M 13, M 27, M 57, Mirach, Mirfak, Navi, Schedar, Sirius, Vega), signal-to-noise 15 to 129 (median 29), 60 to 563 samples; 36 tune and 36 held out; 2,876 runs. The 72 full spectra gave calibrated p-values for all but one. Share of runs with every covered feature calibrated, with the share of runs having fewer than 20 control windows in a feature window in brackets (tune, held out; each cell has 67 to 72 runs, and the last two columns pool both halves and both schemes, 268 to 286 runs):

  | Usable share | Tune: window / stretches | Held out: window / stretches | Both halves, both schemes | Median smallest control count | Verdict agreement |
  | --- | --- | --- | --- | --- | --- |
  | 0.80 | 0.985 / 0.985 | 1.000 / 1.000 | 0.993 (0.007) | 269 | 0.942 |
  | 0.60 | 0.985 / 0.985 | 1.000 / 1.000 | 0.993 (0.007) | 199 | 0.912 |
  | 0.50 | 0.971 / 0.956 | 0.986 / 0.986 | 0.975 (0.025) | 153 | 0.880 |
  | 0.40 | 0.718 / 0.915 | 0.786 / 0.957 | 0.844 (0.156) | 102 | 0.877 |
  | 0.30 | 0.634 / 0.915 | 0.700 / 0.900 | 0.787 (0.213) | 66 | 0.769 |
  | 0.20 | 0.563 / 0.718 | 0.611 / 0.667 | 0.640 (0.360) | 27 | 0.747 |
  | 0.10 | 0.113 / 0.000 | 0.083 / 0.014 | 0.052 (0.948) | 0 | 0.382 |

  The first scheme in each pair is the one contiguous stretch kept ("window"), the second the removed stretches ("stretches"). At 0.5 the 5th-percentile smallest control count is 93 and at 0.4 it is 0, so the count drops below 20 between them. Verdict agreement is the share of features covered in both runs with the same verdict. Features first reported as `detected` or `possible` in the masked run only, over all runs: 20 at 0.5, 19 at 0.4, 93 at 0.1 (of the 286 runs at each share), and lost ones 31, 29 and 3. Real thin spectra, 537 distinct stored spectra with feature tests: with a stored `validFraction` below 0.2, 10 of 12 had a Gaussian p-value (the shares run from 0.084 to 0.183); from 0.2 to 0.5, 1 of 30 (at 0.249); from 0.5 to 0.89, 0 of 23; 0.89 and above, 3 of 472 (the three have only 42 to 96 samples and a share of 1.0).
- **Verdict:** Not judged.
- **Limits:** The masking is a model. The random-position stretches are harsher than the end cuts a trail makes in practice: real spectra with a stored share from 0.2 to 0.5 were calibrated in 29 of 30 cases, so a floor of 0.5, the lowest share meeting the 0.95 criterion in the masking study, would set aside spectra that real data shows were tested well. Decision (2026-12-05, the user): the floor is 0.25, the lowest share at which the real end-cut spectra were all calibrated (the one real fallback in the 0.2 to 0.5 band is at 0.249). The known cost is that 16 to 21 percent of the randomly masked runs at 0.3 to 0.4 fall back to Gaussian p-values and turn the gate red for that star; the real data did not show this. The 0.25 floor is a choice between two evidence sets, not a fitted point. The verdict agreement compares the masked run with the full run, not with the truth, and the masked spectrum has gaps that the continuum fit has to bridge. No errors were passed to the detector (they do not change a verdict). Spectra with few samples and a share of 1.0 (3 of 472 real spectra fell back to Gaussian this way) are not caught by the share. One telescope and camera; 13 targets; every fourth spectrum of the pool was used to fit the run time into a day.
- **To tune for your setup:** Rerun the procedure on your own stored spectra and set `MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION` from your own real thin spectra (the lowest stored share that is still calibrated), and read the masking table for the cost. Rebuild it after any change to the feature detector's control windows or to `MINIMUM_CONTROL_POSITIONS`.
- **Regenerate with:** There is no script in the repository. The study was run with a short script that loads the stored spectra, masks them and calls `detect_named_features`, kept in the scratch folder of issue 231 (`feature_floor_study.py`, with `aggregate.py` for the tables).
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_spectrum_signal_gate.py` (a spectrum below the usable-share limit keeps its signal-to-noise and emission lines and gets no features or type; one at the limit, or with an unknown share, is analyzed; an extended target is not held to it) and `astrometricslib/pipelines/spectroscopy/test/post_processing/test_record_quality.py` (a star skipped for a thin spectrum does not turn the `feature_significance` gate red).
- **Raw record:** None kept.

### SPE-36

**Reference stars from the stack's identification: the source of the list and how faint it goes**

- **Claim:** Spectroscopy names and places the stars of a spectral stack with the stars photometry names: the identification of the stack that gives the plate solution (its detected stars and its catalog-only stars), down to Gaia G 15.0, plus the target's saved stars outside the identification's footprint and the target's own star at any brightness. The limit is the point where the quick trail estimate of the stars from G 8 to G 13 falls to the save limit of 15 on M 27 (G 13.95), plus 1.0 magnitude. The estimate does not fall further: beyond G 13 it holds a floor of about 20 to 33 (the trails of brighter neighbors), and 58 to 76 percent of the stars still read 15 or more, so a fainter limit would only add stars whose estimate is neighbor light. The faintest star with a saved spectrum on the three stacks is G 14.80 (one more, at G 16.72, is the exception under Limits).
- **Settings it supports:**
  - code constant `REFERENCE_FAINT_LIMIT_G` = 15.0 in `astrometricslib/pipelines/spectroscopy/runner.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.runner.REFERENCE_FAINT_LIMIT_G -->
  - code constant `PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE` = 15 in `astrometricslib/pipelines/spectroscopy/pre_processing/zero_order_placement.py`, the level the crossing is read at ([SPE-D60](#design-estimates)). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement.PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE -->
- **Status:** Partly measured. The crossing is read from a fit that scatters by 0.5 dex, on one telescope, camera and grating, and three fields; the margin of 1.0 magnitude is chosen, not fitted, and the check against today's spectra rests on three targets and one standard star.
- **Data you need:** A spectral stack with a plate-solved imaging stack of the same camera and optic, and the identification of that imaging stack (`read_stack_identification`), from a field with many stars brighter than G 15 (a cluster or a rich Milky Way field), and a stored spectrum for each star the run saved before the change. <!-- impl: astrometricslib.pipelines.astrometry.processing.stack_identification.read_stack_identification -->
- **Procedure:**
  1. On a copy of the library, run spectroscopy up to the end of the placement with no brightness limit, every star of the identification listed (set `REFERENCE_FAINT_LIMIT_G` to 40), and save nothing. For each star the placement kept, record its Gaia G (from the identification) and its quick trail estimate, `star_data["trail_signal_to_noise"]`, which `place_zero_orders` stores for every placed star before the trail limit is applied. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement.place_zero_orders -->
  2. Keep the stars with a Gaia G and a positive estimate. For G from 8 to 13 (where the estimate falls), fit the base-10 logarithm of the estimate against G with a straight line. The crossing is the G where the line reaches log10 15. Repeat for G from 9 to 13 as a check. Bin the stars by magnitude and list the median estimate and the share at or above 15.
  3. For every spectrum the previous run saved on the same stack, find the star in the identification (by library id, else the nearest star within 3 arcseconds) and read its Gaia G.
  4. Take the limit as the crossing of the largest target (M 27) plus a margin, and keep it brighter than the faintest catalog-only limit of the identifications (`catalog_only_limit`) so that the catalog-only list is complete at the limit.
  5. Run spectroscopy with the new list on the copy and compare it with the run of the previous release, offline so that no catalog answer changes (`ASTROMETRICS_OFFLINE=1`): for each stack count the stars saved before and after, the stars saved under another id, the stars lost and added, and, for each star in both, whether the spectrum arrays (wavelength, flux, flux error, trail position and width) and the stored result are bit-identical; name the cause of each difference.
- **Acceptance criterion:** The same stars are saved on the same id or a merged id. Where a star's neighbors did not change, its values are identical. Every other difference is listed with its cause. A bright standard star (Vega) is in the set. Set 2026-12-06, before the runs, in issue 234. Revised by agreement on 2026-12-07, after the first runs showed that a longer star list must change the neighbor fields of nearly every star: no spectrum is lost without a stated reason, and a value changes only where the neighbors changed.
- **What to look at:** The G where the fitted estimate reaches 15 on each field, the faintest saved spectrum on each, how many stars the limit adds to the extraction (placed stars with an estimate of 15 or more), and, in the comparison with the previous release, which stars were saved before and are not now, with the reason for each.
- **Our result:** 2026-12-06, scratch copy of the library, code version 45c920a5 plus the issue 234 changes (uncommitted), ASI533MM Pro at 405 mm focal length with the Star Analyzer 200. Cut study: with no limit the identification stars listed were 6,400 (M 13), 37,883 (M 27) and 32,079 (M 57); the placement found a zero order for 1,323, 5,451 and 3,581 of them (917, 3,786 and 2,467 with a Gaia G and a positive estimate). For G from 8 to 13 the fit of log10 of the estimate against G gave, for M 27, 826 stars, a slope of -0.187 dex a magnitude, an intercept of 3.78, a scatter of 0.52 dex and a crossing of 15 at G 13.95 (G 9 to 13: 817 stars, G 14.11); for M 13, 226 stars, G 14.58 (G 14.87); for M 57, 595 stars, G 13.21 (G 13.28). Beyond G 13 the estimate stops falling: on M 27 the median is 28.6 to 33.2 in each magnitude bin from G 14 to 18, and 71 to 76 percent of the stars read 15 or more (M 13 60 to 67 percent from G 13, M 57 58 to 65 percent). The faintest spectrum saved by the previous release has G 14.80 on M 13 (the next two are 14.59 and 14.44, and one star of the cluster core, `Gaia DR3 1328058210674376704`, has G 16.72 and a SIMBAD magnitude of 14.11), 13.49 on M 27 and 14.23 on M 57. With the limit at 15.0 the placed stars with an estimate of 15 or more number 467 (M 13), 1,780 (M 27) and 984 (M 57); at G 16.8 they would number 600, 2,424 and 1,254. The reference list was 557, 1,361 and 1,753 stars before (the stack's 500 solved stars and the target's saved stars) and is 1,348, 6,340 and 3,790 now (1,897 on Vega, 1,148 before).

  Comparison with the previous release (the runs of 2026-12-06 on the same copy, with every star's spectrum arrays and stored result compared; the new run was offline, and the previous results had no reddening, so no catalog answer differs). Stars saved: M 13 124 before, 162 now; M 27 138 before, 176 now; M 57 122 before, 145 now; Vega 33 before, 47 now. Of the stars saved before, the same id again: M 13 114, M 27 69, M 57 108, Vega 28; under another id (a position-only `FIELD_J` row now named by its library id): M 13 3, M 27 9, M 57 11, Vega 1; not saved again: M 13 7, M 27 60, M 57 3, Vega 4. Added stars: 45, 98, 26 and 18 (Gaia G 10.7 to 15.0). Of the stars in both runs, the spectrum arrays are bit-identical for 99 of 117 on M 13 (29 with an identical result as well), 91 of 119 on M 57 (8 with an identical result), and for none on M 27 (78 stars) and none on Vega (29 stars). Causes of the differences. (1) Neighbors: a star added to the list near a saved star changes that star's neighbor fields (`neighborShareEstimate`, `neighborOverlapCount`, `possibleNeighborContamination`) and, when its trail crosses the star's sky bands or caps its extraction radius, the spectrum itself; the stored result differs from the previous one in 87 of the 117 common stars on M 13, 104 of 119 on M 57, 75 of 78 on M 27 and 18 of 29 on Vega, with the neighbor fields among the differences. (2) Global measurements: the dispersion angle is measured from the star with the clearest streak of the whole list, and the line spread from the list's bright stars, so a star added to the list can change every spectrum. On M 27 the clearest streak is now a star the previous list lacked (4,641σ at pixel (1488, 2012), against 2,660σ at (1433, 2005)), and the angle went from 4.97 to 5.12 degrees; the spectra of all 78 common stars changed (median change 42 percent of the star's peak flux). On Vega the blob of the star was split from a companion that the previous list lacked, the angle went from 2.1407 to 2.1455 degrees and the angle-detection half-width from 5.0 to 3.0 px; pinning the angle did not restore the spectra (median change 7.6 percent of the peak), so a second global measurement changed too, which was not isolated. (3) Catalog type and color: a listed star with no saved record has no SIMBAD spectral type or color, so it has no catalog comparison (the one thing the old solved-star list carried for its 500 stars); a star with a saved record takes the record's type and color. (4) Borderline spectra: stars saved before with a signal-to-noise of 7.0 to 7.8 (limit 7) fell under the limit after a small change, and stars of a crowded cluster core lost their zero order to a brighter star added within 8 px. Giving the new code the previous release's star list (545 of the 557 stars on M 13, 681 of the 1,148 on Vega, matched by id or Gaia number, with no limit) brings M 13 to 106 of 117 stars with bit-identical arrays (55 with an identical result as well, against 99 and 29 with the new list) and leaves Vega with none: the stars that are missing from the rebuilt list, and G for the previous release's SIMBAD magnitudes in the neighbor shares, account for the rest on M 13, and Vega's global measurement is not explained. The proper motion of the references is not an effect here: the identification places its stars, the catalog-only ones included, at the date of the imaging stack (the median move from Gaia's 2016.0 positions is 0.04 to 0.08 arcsec, and the largest is 3.8 arcsec for a detected star and 2.7 arcsec for a catalog-only star), and the spectral stack was taken 0.03 (M 13), 8.0 (M 27) and 12.0 (M 57) days after the imaging stack, so the fastest reference star (365 mas a year) moves at most 0.007 arcsec (0.004 px) between the two.
- **Verdict:** Inconclusive against the rule agreed on 2026-12-07 (no spectrum is lost without a stated reason, and a value changes only where the neighbors changed). The first clause is met for 73 of 74 lost spectra. Rerun of 2026-12-07 with the saved-star rule (branch code, offline, library copy, one target at a time, saved stars and results identical to the earlier branch run, so the rule changed the reference list but not the saved set): 74 stars saved before are not saved now (M 13 7, M 27 60, M 57 3, Vega 4). Reasons. M 13: 2 had their zero order taken by a brighter star (0.7 and 5.0 px), 2 had no usable zero order (centroid moved 10.6 px; aperture signal-to-noise 2.5), 1 has a trail estimate of 5.8 (below 15), 1 has a final signal-to-noise of 6.85 (below 7), and 1 is below the cut (Gaia DR3 1328058210674376704, G 16.72, accepted). M 57: 2 not placed (aperture signal-to-noise 3.2; centroid moved 9.5 px) and 1 final signal-to-noise of 6.39. Vega: 1 not placed (centroid moved 33 px; its baseline signal-to-noise of 176 is probably Vega's own streak, inferred), 1 final signal-to-noise of 6.19, 1 absent from the identification with no saved spectrum at the start, and 1 fainter than the cut (G 15.12). M 27: 52 with a final signal-to-noise below 7 (1.2 to 6.99; baseline 4.5 to 56), 5 with a trail estimate below 15, and 3 not placed (centroid shifts of 14.3, 3.3 and 3.2 px against the 3 px limit). The 11 saved stars of M 27 that the identification lacks are now in the list and were all placed, and all 11 were still lost (one at trail 9.6, ten at final signal-to-noise 1.2 to 6.99). The one gap: how the M 27 signal-to-noise losses split between the dispersion angle (4.967 degrees in the baseline, 5.12 now; the 69 stars common to both runs have a median signal-to-noise ratio of 0.80) and the neighbor lists; a run with the angle pinned was not made. Second clause: met in part. Neighbor fields differ where stars were added, and on M 27 and Vega a global measurement changed too (see above); issue 236 tracks the cause. The 7 M 57 stars with equal arrays and different results differ because the earlier run had Gaia reddening and the offline rerun has none (run-condition noise, not a code effect).
- **Limits:** The estimate is not a clean measure beyond G 13: it reads the trails of neighbors, so the fit uses the bright part of the range only, and its 0.52 dex scatter (a factor of 3.3) is as wide as 2.8 magnitudes of the fit, so the crossing says where a typical star reaches the limit, not where every star does. The margin of 1.0 magnitude was chosen to keep the faintest saved spectrum of the previous release, not fitted. The limit does not keep every spectrum the previous release saved: the M 13 star `Gaia DR3 1328058210674376704` (G 16.72, spectrum signal-to-noise 14.9) lies under it; a limit that kept it, G 16.8, would add 133 to 644 extractions on the three stacks. The limit is for the setup of the study, one telescope, camera and grating (the Star Analyzer 200); a stack with a longer exposure moves the crossing fainter. The comparison is one run of each release, offline; the previous run had no reddening either, so the comparison does not test the reddening step. The stars the previous release saved and this one did not are listed in the issue 234 record: a star under the limit, a star whose signal-to-noise of 7.0 to 7.8 fell under the feature limit of 7 (a borderline spectrum), a star the placement gave to a brighter star within 8 px, or a saved star that the identification does not list (the saved-star rule above keeps such a star from 2026-12-07).  The dispersion angle came from the one clearest trail of the list and so shifted when the list changed, and the trail fit's absolute stopping limits left many faint fits at the starting guess; both are changed in [SPE-43](#spe-43), which also gives the stored spectra of the four targets after the change. The strict criterion of the issue, identical values where a star's neighbors did not change, is not met on M 27 and Vega, because a global measurement changed; it is met in the sense of identical arrays for 99 of 117 stars on M 13 and 91 of 119 on M 57.
- **To tune for your setup:** Run steps 1 and 2 on a spectral stack of your own setup and set `REFERENCE_FAINT_LIMIT_G` to the crossing plus a margin that keeps your faintest saved spectrum. A longer exposure, a larger aperture or a lower grating dispersion moves the crossing fainter.
- **Regenerate with:** There is no script in the repository. The study was run with short scripts that wrap `place_zero_orders` and fit the saved estimates, kept in the scratch folder of issue 234 (`cut234.py` and `cut_fit.py`), and the comparison with `compare234.py` and `acc234.sh` in the same place.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_registration_reference_field.py` (the reference list takes the identification's detected and catalog-only stars, leaves out stars fainter than the limit, keeps the target's own star below it, adds the saved stars outside the footprint and the saved target star, keeps a star listed twice once, keeps two Gaia stars close together as two, carries the saved record's spectral type and color to the listed star, and warns when the catalog-only list ends brighter than the limit) and `astrometricslib/pipelines/shared/test/test_identified_reference_stars.py` (the shared converter and the repeat rule).
- **Raw record:** None kept.

### SPE-37

**Run time of a spectroscopy run and the worker pool: the profile, the speed-ups, and the check that the spectra are unchanged**

- **Claim:** Reading the trails of the stars in a pool of worker processes, finding the saturation level once per image, reusing the sky results of repeated measurements and reading the feature-test settings once cut the run time of a spectroscopy run to 37 to 44 percent of its earlier time on four targets, with the stored spectra identical to those of the earlier code. The pool keeps the results in star order, so a pooled run equals a run in one process. A second round on 2026-12-07 (batched continuum fits in feature detection, faster sky clipping, one cleaning of each sky band in the trail estimate, and a vectorized neighbor search) cut feature detection from 0.67 s to 0.13 s per spectrum, with the same verdicts.
- **Settings it supports:**
  - the setting `workers_per_job` in the `[Processing.Parallelism]` part of the configuration (`"auto"` by default; one process when 1) in `astrometricslib/foundation/config_schema.py`. Relation: sanity check only. <!-- impl: astrometricslib.foundation.config_schema.ParallelismConfig -->
- **Status:** Measured. The times and the identity of the spectra hold on the setup below only. The times depend on the machine and the number of workers.
- **Data you need:** A copy of the library with a spectral stack and its current identification for a target with many stars (a cluster is best), and the run of the earlier code to compare with.
- **Procedure:**
  1. On a copy of the library, run spectroscopy with the earlier code on each target and record the wall time of the run (offline, `ASTROMETRICS_OFFLINE=1`, nothing else heavy running).
  2. Run it again with the new code on the same copy and record the wall time.
  3. Compare every stored spectrum (wavelength, flux, flux error, trail position and width) of the two runs, star by star.
  4. Profile the earlier run to find where the time goes before any change (the profile of issue 234: the per-star loop took 94 percent on M 27, trail extraction 62 percent, the trail cross-section fit 35 percent, the sky measurement 24 percent, the saturation level 9 percent, the feature-significance controls 16 percent).
- **Acceptance criterion:** Each speed-up keeps the stored spectra identical to the earlier code. Set 2026-12-06, before the runs, in issue 234.
- **What to look at:** The wall time before and after, and the number of stored spectra that differ.
- **Our result:** 2026-12-06 and 2026-12-07, scratch copy of the library, code version 45c920a5 plus the issue 234 changes (uncommitted), on a computer with 12 logical cores; the number of workers used was not recorded. Wall time of the run in seconds, before then after: M 13 730 then 321; Vega 312 then 129; M 57 1,328 then 491; M 27 2,778 then 1,018 (44, 41, 37 and 37 percent of the earlier time). All 708 stored spectra of the four targets were identical before and after. The profile that picked the changes is in issue 234.

  2026-12-07, second round, same copy and code version plus the later uncommitted changes, wall-clock times with no profiler. Feature detection per spectrum (20 stored spectra): 0.667 s before, 0.127 s after. Clipped sky statistics per band of 10 pixels: about 117 µs before, 21 µs after; all 308,804 Vega bands 36.3 s before and 6.6 s after, all 497,600 M 13 bands 56.5 s before and 9.8 s after. The trail signal-to-noise estimate per call (30 Vega stars): 39.0 ms before, 7.8 ms after. The neighbor search for 700 neighbors: 3.28 ms before, 0.58 ms after (an earlier profile showed 37 s on Navi, which was mostly profiler cost; un-profiled it is about 4 µs per neighbor). Equality: sky statistics are bit-identical on all 806,404 captured bands; the 30 trail estimates equal the old values exactly; neighbor windows equal a check of every neighbor. Feature results are not bit-identical, because the batched fit uses a pseudo-inverse in place of a least-squares solve: of 13,633 floats on the 20 spectra, 12,854 are identical and the rest differ by at most 3.5e-12 relative, and every verdict, kind and label is identical. Not yet speeded up: the neighbor-wing subtraction (105 s on M 13).
- **Verdict:** Pass on the four targets for the first round (identical spectra). The second round passes with verdicts identical and floats within 3.5e-12 relative.
- **Limits:** One machine and one run of each code version, so the scatter of a time is unknown. The earlier and the new runs used different reference lists (the new list is larger, see SPE-36), and serial and pooled runs were not timed apart, so the table does not split the gain between the pool and the other speed-ups. The trail fit often stayed at its starting guess for faint stars; [SPE-43](#spe-43) changes that and gives the new times.
- **To tune for your setup:** Leave `workers_per_job` at `"auto"`. Set it to the number of processor cores you can spare, and lower it if memory runs short (each worker reads the image once).
- **Regenerate with:** There is no script in the repository. The runs were made with short scripts in the scratch folder of issue 234 (the logs `spd_<target>_base.log` and `spd_<target>_new.log`).
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_parallel_star_extraction.py` (the pool gives the same results as one process) and `astrometricslib/pipelines/spectroscopy/test/test_zero_order_saturation_check.py` (the saturation level). Times are not tested. The second round is pinned by `astrometricslib/pipelines/spectroscopy/test/test_speed_equivalence.py` (batched dips against `np.polyfit`, bit-equal median and sigma clipping, equal neighbor windows).
- **Raw record:** None kept.

### SPE-38

**The stored-unit scale of a stack: read from the header, not from the brightest pixel**

- **Claim:** A spectral stack is a float image (`BITPIX` -32, as Siril writes it), and its pixels are fractions of full scale. The noise model reads that from the header. The earlier rule, "the brightest pixel is at or below 1.0", read three stacks as raw ADU frames because they hold a pixel above 1.0 (Navi 1.22, Alnath 1.18, Alcor 3.47). Their stated errors came out 2e5 to 7e5 times the real point-to-point scatter, because the unit of 65,535 ADU and the number of stacked frames (`STACKCNT`) were not applied. After the change the stated error over the scatter on Navi is 0.86, in the range of the stacks that were never affected.
- **Settings it supports:** No tuned value. The test is a fact of the file format: a stack is a float image, a raw frame is an integer image. <!-- impl: astrometricslib.pipelines.shared.quality.saturation.is_normalised_stack_scale --> <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.build_pixel_noise_model -->
- **Status:** Measured. Navi was re-run; Alcor and Alnath were scanned but not re-run.
- **Data you need:** The spectral stacks of a library, with the saved spectra of their stars (the `FLUX_ERR` column), and the stack's peak pixel value.
- **Procedure:**
  1. Scan the stacks for a peak above 1.0.
  2. For every saved spectrum, divide the median stated `FLUX_ERR` by the robust point-to-point scatter of the flux. A value near 1 is right; 1e5 means a wrong unit.
  3. Re-run the stack with the new code and compare the ratio and the two quality metrics `snr_estimate_ratio` and `best_template_reduced_chi_square`.

  ```python
  from astropy.io import fits

  from astrometricslib.pipelines.shared.quality.saturation import is_normalised_stack_scale  # internal

  header = fits.getheader("spectral_stack.fits")
  print(header["BITPIX"], is_normalised_stack_scale(header))
  ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The stated error over the scatter, per stack (near 1 is right), and the two quality metrics.
- **Our result:** 2026-12-07, scratch copy of the library. Stated error over scatter, median over the saved spectra of each stack: Navi (peak 1.22) 2.3e5; Alcor (3.47) 2.1e5; Alnath (1.18) 7.3e5; Vega, Albireo, Mirfak, Schedar, Mirach and Deneb (peak at most 1.0) 0.55 to 1.1; Alhena 0.22 and Sirius 0.19 (one spectrum each); M 13, M 27 and M 57 0.87, 0.73 and 0.54. Arcturus and Aldebaran have no `FLUX_ERR` column and cannot be compared; their peaks are 1.0 and 0.9, so the old rule was right for them. Navi after the change (58 spectra against 10 before): stated error over scatter 0.86 (range 0.14 to 1.25); `snr_estimate_ratio` 2.25 (before 1.5e-5); `best_template_reduced_chi_square` 15.0 (before 3.6e-10). The wrong scale also made the equivalent-width error of gamma Cassiopeiae 20,479 Å.
- **Verdict:** Not judged.
- **Limits:** One telescope and camera. Alcor and Alnath need a re-run to refresh their saved spectra. A Siril stack is always float; a float image from another program would be read as a stack too. The test no longer depends on the data, so it cannot be fooled by a bright star, but it relies on the header being intact.
- **To tune for your setup:** Nothing to tune. If you stack with another program, check that it writes `BITPIX` -32 with pixels as fractions of full scale and a `STACKCNT` card.
- **Regenerate with:** No script in the repository. The scan and the ratios were made with short scripts in `~/.cache/astrometrics/realcheck230/up234`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_intensity_variance.py` (`test_a_stack_with_a_pixel_above_one_still_has_the_full_scale_unit`, `test_a_raw_frame_with_small_pixels_is_not_a_stack`) and `astrometricslib/pipelines/shared/quality/test/test_saturation.py` (`test_is_normalised_stack_scale_separates_stacks_from_raw_frames`).
- **Raw record:** None kept.

### SPE-39

**Second-order light from a bright star on the same dispersion line**

- **Claim:** A star that sits on the dispersion line of a much brighter star reads that star's second-order light, not its own. On Vega's stack the star GAT 1160 (magnitude 9.5; 558 px along Vega's line and 1.1 px across it) read 30 times the flux its magnitude predicts, with a signal-to-noise of 129. Its raw spectrum divided by Vega's raw spectrum at half the wavelength is constant to within 20% (16th to 84th percentile 0.8 to 1.23) over 480 samples while Vega's flux varies 100 times, and the constant is about 0.57% of Vega's. So its "K1III" spectrum, which looks like an M0 star 0.5 magnitude redder than the catalog color, is Vega's second order. The neighbor check now flags such a star with a contamination window over the part of its box that the second order reaches.
- **Settings it supports:**
  - code constant `SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION` = 0.02 in `astrometricslib/pipelines/spectroscopy/processing/second_order_risk.py` ([SPE-26](#spe-26)). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.second_order_risk.SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION -->
- **Status:** Partly measured. One star and one bright neighbor. The windows that the rule adds on a real stack were not counted.
- **Data you need:** A spectral stack with a very bright star and a faint star on the same dispersion line, and the extracted spectra of both.
- **Procedure:**
  1. For a faint star near a bright star's dispersion line, divide its raw spectrum by the bright star's raw spectrum at half the wavelength, over the samples where the bright star's trail lies on the faint star's box.
  2. A ratio that is constant while the bright star's flux varies by a large factor is second-order light. Compare the faint star's flux with what its catalog magnitude predicts (other well-extracted stars of the field give 0.5 to 1.1 times).
  3. Check that `find_neighbor_contamination_windows` (internal) returns a window for the pair, and none for a neighbor that is faint or across the line. <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.find_neighbor_contamination_windows -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The ratio of the two raw spectra against wavelength (flat means second order), the flux over the catalog prediction, and the windows returned.
- **Our result:** 2026-12-07, Vega stack (ZWO ASI 533MM Pro with the Star Analyzer 200). Numbers as in the claim. The rule: a neighbor on the same dispersion line (within the box half-width across it) gives a window when `SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION` times the flux ratio is at least `SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS` (a design estimate, SPE-D18), which means a neighbor at least 5 times as bright. A neighbor of unknown flux gives no window. The classifier and the feature detector already leave such windows out. No new tuned value.
- **Verdict:** Not judged.
- **Limits:** One pair. Vega was not re-run after the rule was added, so the number of windows it adds on real data is not measured. The first-order tail of a bright star over a fainter star's first 72 px (3800 to about 4600 Å for GAT 1160) is not flagged, because it would flag every faint star on a brighter star's line (a flux ratio of 25% already counts) and change results in crowded fields. The 2% fraction is the largest value seen in [SPE-26](#spe-26), not a measured one.
- **To tune for your setup:** Nothing to tune beyond [SPE-26](#spe-26) and SPE-D18. With a second-order blocking filter the rule has no cause to act.
- **Regenerate with:** No script in the repository. The ratio of the spectra was made with a short script in `~/.cache/astrometrics/realcheck230/up234`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_dispersion_angle_detection.py` (`test_find_neighbor_contamination_windows_flags_a_bright_stars_second_order_on_its_line`, `test_find_neighbor_contamination_windows_ignores_a_neighbours_spectra_when_it_is_not_bright_enough`, `test_find_neighbor_contamination_windows_ignores_a_bright_star_across_the_line`).
- **Raw record:** None kept.

### SPE-40

**Stars too red or too blue against their template: not the instrument response**

- **Claim:** The instrument response does not cause the color tilt that some K stars show against their template. The response is a multiplicative curve, and the same extraction gives flat ratios to the template for F, G and A stars and for K and M dwarfs. The K2 stars that looked too faint in the blue and too bright in the red agree with Gaia XP within 7% per band, and their catalog colors (B-V 1.5 to 1.6) are redder than a K2 star (about 1.15 to 1.2), so the K2 template was the wrong reference. The one extraction fault found, GAT 1160, is second-order light ([SPE-39](#spe-39)).
- **Settings it supports:** No tuned value.
- **Status:** Measured. Eight stars; the reason the catalog type disagrees with the color was not looked into.
- **Data you need:** Calibrated spectra of stars of several classes with a known template, and Gaia XP spectra for the same stars.
- **Procedure:**
  1. For each star, divide the response-corrected spectrum by its scaled template and average the ratio in the bands 4300 to 5000, 5000 to 6000, 6000 to 7000 and 7000 to 8000 Å. A multiplicative error in the response would tilt every star the same way.
  2. For the stars that are off, divide the observed spectrum by the Gaia XP spectrum in the same bands.
  3. Compare the catalog B-V with the color the catalog type should have.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The band ratios, the same bands against Gaia XP, and the catalog color against the type.
- **Our result:** 2026-12-07, branch-run spectra of the realcheck230 library. Ratio to template in the four bands: HD 176051A (F9V) 1.02, 0.97, 1.08, 0.89; HIP 92860 (G0V) 0.90, 0.97, 1.16, 1.07; HD 172023 (F5) 0.98, 0.96, 1.13, 0.95; Vega 1.03, 0.98, 0.97, 0.86; K0V, K5V and M0V stars match their templates in the blue (ratio 0.89 to 0.97). Observed over Gaia XP in 4200 to 5000, 5000 to 6000, 6000 to 7000 and 7000 to 8000 Å: HD 150998 1.05, 1.02, 1.07, 0.99 and HD 150392 1.02, 1.01, 1.07, 1.00. The catalog B-V of HD 150998, HD 150392 and HD 171619 is 1.545, 1.62 and 1.50. The spectrum of HD 171619 has a slope of -2% per 1000 Å (no band values). Sky subtraction was also checked and is not the cause: the empty-box sky bias is +0.08 to +0.16 of the robust sigma ([SPE-03](#spe-03)).
- **Verdict:** Not judged.
- **Limits:** A few stars, one telescope, camera and grating. The cause of the catalog's K2 type for the three stars (a wrong type or reddening) was not examined. The faint blue end of some faint spectra still holds negative samples (86 of 669 spectra have a mean at or below zero in 3800 to 4100 Å); the sky check found no over-subtraction, so they are noise on a faint blue end, not shown to be a bias.
- **To tune for your setup:** Nothing to tune. When a star looks too red, compare it with Gaia XP before changing the response.
- **Regenerate with:** No script in the repository. The band ratios were made with scripts in `~/.cache/astrometrics/realcheck230/up234` (`tilt.py`) and `~/.cache/astrometrics/realcheck230/giant234`.
- **Guarded by tests:** None; this entry records a negative result.
- **Raw record:** None kept.

### SPE-41

**The "e" mark: the feature test and the emission-line detector must agree**

- **Claim:** The "e" in a star's type needs two tests to agree: the feature test finds an emission bump at H-alpha or H-beta (detected, or possible with a depth of at least `INCONCLUSIVE_MINIMUM_DEPTH`), and the emission-line detector detects the same Balmer line (at least `DETECTED_SIGNIFICANCE`). On 719 stored spectra this took the marks from 38 to 3: gamma Cassiopeiae (Be) and two stars in nebular fields keep it. 35 stars lost it, 6 of them gained in the 2026-12-07 feature-test fix ([SPE-42](#spe-42)) and 29 present before. One of the 35, Gaia DR3 1328058661643694848 (SIMBAD type Pe*, in the M 13 cluster core), lost its "e" at a signal-to-noise of about 7, where the detector sees H-alpha at 0.3σ.
- **Settings it supports:** No tuned value. The rule reuses `DETECTED_SIGNIFICANCE` ([SPE-25](#spe-25)) and `INCONCLUSIVE_MINIMUM_DEPTH` ([SPE-24](#spe-24)). <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis.reported_spectral_type -->
- **Status:** Partly measured. The false-alarm count is measured on 719 spectra; the detector's sensitivity to H-beta emission is not measured on a real star.
- **Data you need:** The stored spectra of a library, with the feature-test results and the emission-line detector run on each.
- **Procedure:**
  1. Run the analysis on every stored spectrum with the old rule (feature test only) and the new rule (feature test and detector), and list every star that gains or loses an "e".
  2. Count the emission verdicts of the feature test (two bump tests per spectrum, H-alpha and H-beta) and compare them with what noise alone would give: the reported p-value is doubled for the two directions, so a "possible" or better needs a one-sided p of 0.025 or less and a "detected" 0.005.
  3. Look at each star that loses the mark: its catalog type, its signal-to-noise and the detector's sigma at that line.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The stars that gain or lose the mark, and the number of emission verdicts against the noise expectation.
- **Our result:** 2026-12-07, 719 stored spectra (M 13, M 27, M 57 and Vega, 708; the 11 of the gamma Cas field in Navi). The feature test made 1,304 measurable bump tests. Noise alone gives at most 33 verdicts of possible or better (2.5%) and 6.5 of detected (0.5%). Observed 42, of which 19 detected and 23 possible. The 23 possible match noise; the 19 detected are about three times the ceiling, and nearly all are K or M stars or sit in a nebula or a cluster, where bands of the star's own spectrum stand up against the local continuum. The control positions cannot model that, so it is a systematic effect. Six stars gained a mark in the depth fix ([SPE-42](#spe-42)): AP J16433690 (G6V, H-beta, signal-to-noise 7), HD 345450 (K2, H-beta, detected, the detector sees it at 1.1σ), Gaia DR3 1827307068916119040 (H-alpha, the detector 3.2σ, below 5), Gaia DR3 1328058661643694848, FIELD_J250.1829+36.9636 and FIELD_J299.5125+22.2273; they are all false alarms by the detector (0 to 3.2σ), none has a Gaia variable flag or a VSX entry. With the new rule the marks stay on gamma Cas, on Gaia DR3 1827254734700996352 (M 27, M3e) and on Gaia DR3 2091946117392390656 (M 57, Ke); the last two lie in nebular fields, so their H-alpha is probably nebular (not confirmed). No other spectral type changed and no mark was gained.
- **Verdict:** Not judged.
- **Limits:** The emission windows that the feature test leaves out of the other tests still use any detected or possible bump (the cautious side). The detector sees gamma Cas H-alpha at 8.6σ but H-beta only at 2.3σ ([SPE-25](#spe-25)), so a Be star whose H-alpha is weak may lose the mark. A star with a real, weak emission line at a signal-to-noise near 7 is not told apart from noise.
- **To tune for your setup:** The rule has no setting. If your stars show real emission that the detector misses, lower `DETECTED_SIGNIFICANCE` ([SPE-25](#spe-25)) and look at the false-alarm cost there.
- **Regenerate with:** No script in the repository. The before and after runs were made with scripts in `~/.cache/astrometrics/realcheck230/emark234`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_reported_spectral_type.py` (`test_the_e_needs_the_feature_test_and_the_emission_line_detector`, `test_a_detected_line_elsewhere_does_not_confirm_a_bump`).
- **Raw record:** None kept.

### SPE-42

**The depth of an absorption dip: the mean of the dip over the mean of the continuum**

- **Claim:** The depth of a dip is the mean of (continuum minus flux) over the dip's core, divided by the mean continuum, the same mean the depth's uncertainty uses. The earlier depth was the mean of the ratio at each sample. At the faint blue end the flux is as small as its noise and the fitted continuum comes close to zero at one core sample, which blew up the mean (depths up to 25,420). On 719 stored spectra the absorption depths above 1 went from 376 (in 186 spectra) to 0, and the expected lines were found in 41 of 200 cases against 33 of 199.
- **Settings it supports:** No tuned value. <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.detect_named_features -->
- **Status:** Measured. On one telescope, camera and grating; the unfound lines at the blue end are noise.
- **Data you need:** The stored spectra of a library with a catalog type for many stars.
- **Procedure:**
  1. Run `detect_named_features` (internal) on every stored spectrum with the old and the new code.
  2. Count the absorption features with a depth above 1 (physically impossible), the features of known-type stars with an expected depth of at least 6.5% that are reported detected or possible, and the verdicts that changed.
  3. For the controls that set the p-values, list the largest significance before and after.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The count of depths above 1, the share of expected lines found, and the largest control significance.
- **Our result:** 2026-12-07, 719 stored spectra (708 of M 13, M 27, M 57 and Vega, and the 11 of the gamma Cas field in Navi). Absorption depths above 1: 186 spectra (376 features) before, 0 after; spectra with any depth above 1 (the rest are emission bumps, which can exceed 1) 196 before, 24 after. The largest control significance on HD 345598 H-beta went from 151.6 to 7.7, and the fitted noise width of the Gumbel distribution fell 4 to 7 times. Features with a depth of 0.1 or more and a significance of 10 or more that were neither detected nor possible: 12 before, 5 after (honest results: a resolution element of 83 Å, three M 27 fields at about 57 Å, and the crowded M 13 cluster spectrum). Expected lines found (known-type stars): Ca H&K 3 of 88 before and 4 of 89 after; G band 6 of 45 and 7 of 45; H-beta 1 of 2 and 2 of 2; H-delta 12 of 35 and 13 of 35; H-gamma 11 of 28 and 15 of 28; Mg b 0 of 1 and 0 of 1; total 33 of 199 and 41 of 200. A feature whose continuum is not above zero (the mean continuum is not positive, or the core mean flux is below zero) is inconclusive, limited by noise, with a reason and no depth: 289 features in 131 spectra, 107 of which were "not covered" before. 538 verdicts changed in 283 stars: not detected to inconclusive 265, not covered to inconclusive 107, inconclusive to not detected 59 and inconclusive to possible 53. The feature test also made 6 stars gain an "e", which [SPE-41](#spe-41) removes again. Shared dips are in [SPE-31](#spe-31). The stored M 13 regression file of the detector test was regenerated (depths moved by at most 0.02, no verdict changed).
- **Verdict:** Not judged.
- **Limits:** Ca H&K is still found in only 4 of 89 expected cases: the misses are real noise at the blue end (depth uncertainty 0.05 to 0.4 against expected depths of 0.14 to 0.27; HIP 92849, G0, signal-to-noise 97: depth 0.33 ± 0.063, p 0.18). Five strong lines are still not detected or possible. The expected depth uses the reference spectrum of the catalog type, which is dwarf-only ([SPE-16](#spe-16)).
- **To tune for your setup:** Nothing to tune. Run the procedure on your spectra after any change of the dip or the continuum fit.
- **Regenerate with:** No script in the repository. The runs were made with scripts in `~/.cache/astrometrics/realcheck230/fix234` (`runall.py`, `report2.py`).
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/processing/test_feature_detector_measurable_continuum.py` (depth 0.13 against the old 1.43, a core with no light is not measurable, no absorption depth above 1, control significances below 6, the owner of a shared dip) and `astrometricslib/pipelines/spectroscopy/test/processing/test_spectral_feature_detector.py` (the stored M 13 regression data).
- **Raw record:** None kept.

### SPE-43

**The batch dispersion angle: the median of the 30 clearest trails; and the trail fit's stopping limits in units of the trail's own peak**

- **Claim:** One angle serves a whole stack. It is the median of the angles of the 30 clearest trails, not the angle of the single clearest one. Adding or removing one star moves the median by at most 0.015 degree on eight star lists (Navi, M 27, M 13 and Vega, two passes each), against 0.15 to 0.38 degree for the single clearest trail on Navi and M 27. The stated tolerance is 0.03 degree (0.3 px across a 630 px trail, a tenth of the 3 px aperture half-width). One star's angle scatters by about 0.1 degree around the field's angle, and the clearest "trail" can be two trails blended: on Navi it read 4.07 degrees where the target star's own trail reads 3.73. The trail fit's stopping limits (a change in squared error below 1e-7, a determinant below 1e-15) are now relative to the trail's own peak, because the fit divides each cross section by its peak before it starts. On 300,510 cross sections of M 13 the old limits returned the starting guess (the highest pixel and a width of one third of the search radius) for 86% of the accepted fits, and the new limits return it for none. The astropy fit that was tried after every rejection by the C fit found a fit in 0.8% of the rejections and is not tried any more.
- **Settings it supports:**
  - code constant `DISPERSION_ANGLE_TRAIL_COUNT` = 30 in `astrometricslib/pipelines/spectroscopy/pipeline.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_TRAIL_COUNT -->
  - code constant `DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES` = 0.03 in the same file. Relation: derived from this entry; the tests check it. <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_DROP_ONE_TOLERANCE_DEGREES -->
  - the limits `LM_EPS` = 1e-7 and `LM_MINIMUM_DETERMINANT` = 1e-15 in `astrometricslib/pipelines/spectroscopy/pre_processing/_extractor_c.c`, now in units of the trail's peak (changing them means rebuilding the extension, see `build/linux/setup_venv.sh`). Relation: sanity check only.
- **Status:** Partly measured. The count of 30 was chosen on four stacks of one telescope, camera and grating; the drift of the angle across the field was measured only as a fit to the 40 clearest trails; whether the new fit's wider apertures give better spectra was not judged.
- **Data you need:** A spectral stack and its stars (a plate-solved stack with its identification), from a field with at least 30 stars whose trails fit in the image. For the fit: the same run with the previous compiled extension kept aside.
- **Procedure:**
  1. For every star whose dispersion box fits in the image, call `SpectroscopyPipeline.measure_dispersion_trail` (internal) with the star's safe half-width, and keep the angle and contrast of every trail with a contrast of at least 5σ. The scan hooks `resolve_global_dispersion_angle`, which is called twice in a run (first on the detected stars, then on the reference list).
  2. For each count K from 10 to 100, take the median angle of the K clearest trails, and the largest change of that median when any one star is removed from the list.
  3. Pick the K whose largest change is smallest on every list and whose two passes agree. Fit the 40 clearest angles to the star's x and y to see any drift across the field.
  4. For the fit, run the spectroscopy of one target with the previous and the new compiled extension on the same cross sections, and count: calls, rejections, accepted fits equal to the starting guess (width exactly one third of the search radius), and rejections for which the astropy fit finds a fit.
  5. Run each target from the same restored copy, before and after, and compare the stored spectra by star.
- **Acceptance criterion:** The largest change of the angle when one star is added or removed is below 0.03 degree on every list. A faint synthetic trail leaves the starting guess. Both are tested.
- **What to look at:** The angle of each pass, the largest one-star change for each K, the spread of the clearest trails, the target star's own angle against the batch angle, the counts of starting-guess fits, and the spectra lost and gained with their reasons.
- **Our result:** 2026-12-08, copy of the library, one target at a time. The Gaia archive refused the Gaia XP download and the reddening query in all four runs (no reddening, no Gaia XP comparison), while the earlier branch runs had reddening; so the classification and the features of the two sides are not strictly comparable, and the numbers of spectra saved are (reddening does not enter the signal-to-noise limit). Scan of the angles, first and second pass. Single clearest trail (the old rule): Navi 3.64 and 4.07, M 27 4.79 and 5.12, M 13 2.25 and 2.23, M 57 3.13 and 3.13, Vega 2.15 and 2.15 degrees. Median of the 30 clearest: Navi 3.62 and 3.65, M 27 4.87 and 4.77, M 13 2.28 and 2.25, M 57 3.11 and 3.10, Vega 2.14 and 2.13 degrees. Largest change when one star is removed, for K = 10, 20, 30, 50: 0.033, 0.029, 0.015, 0.034 degree (worst list for each K); the second pass stays within 0.09 degree of the first at K = 30 (0.13 at K = 20 on M 27). The 20 clearest trails scatter by 0.07 to 0.11 degree (robust spread). A fit of the 40 clearest angles on position gives a drift of 0.06 to 0.4 degree per 1,000 px in x and up to 0.11 in y (second pass, outliers over 0.5 degree removed); the single angle does not follow it. Navi, the target star gamma Cas (G 2.06): the angle is 3.65, its own trail reads 3.73 to 3.75 (the main library used 3.746), so the 0.08 degree difference moves the end of its 630 px trail by 0.9 px, inside the 3 px aperture half-width. Before: type B, signal-to-noise 8.2, H-alpha 3.2σ, upper sky band contaminated for 51% of the steps. After: type Be, signal-to-noise 221 (the main library 250), H-alpha emission "possible" at 10.9σ (the main library "detected" at 18.8σ), sky bands both clean for 97% of the steps. Spectra saved, before this change (the branch with the single-trail angle) and after: Navi 118 and 98 (80 in both; 37 lost: 32 below signal-to-noise 7, 5 with no zero order; 17 gained), M 27 176 and 221 (115 in both; 61 lost, all below signal-to-noise 7; 106 gained), M 13 162 and 140 (135 in both; 27 lost: 24 below 7, 3 with no zero order; 5 gained), M 57 145 and 151 (136 in both; 9 lost: 8 below 7, 1 with a trail estimate below 15; 15 gained). Against the main release: Navi 11 (only the older rows), M 27 138 and 221 (29 lost: 21 below 7, 6 trail estimate, 2 no zero order), M 13 124 and 140 (24 lost), M 57 122 and 151 (7 lost: 4 below 7, 2 no zero order, 1 trail estimate); the previous branch run lost 60 on M 27 and 7 on M 13. Median signal-to-noise of the saved spectra, before and after: Navi 11.9 and 12.1, M 27 10.8 and 11.2, M 13 12.5 and 11.5, M 57 11.4 and 11.1; stars in both runs change by a median factor of 1.11, 1.18, 0.93 and 0.98. On M 13 the angle and the fit were separated: the new angle with the previous extension saves 162 spectra (4 swapped for 4 against the previous angle, 2.23 to 2.25 degrees); the new fit then loses 23 and gains 1, all lost stars sitting just above the limit before (signal-to-noise 7.0 to 15.2, median 7.9) and at 2.3 to 6.9 after. The fit: of 300,510 cross sections on M 13 (one worker), the previous extension rejected 17,311 (5.8%) and accepted 283,199, of which 244,055 (86%) were the starting guess; the new one rejects 162,782 (54%) and accepts 137,728, none the starting guess. The new fit rejected 146,654 columns that the old one had accepted (145,716 of them starting guesses: columns with no trail in them, whose "center" was the highest noise pixel) and accepted 1,183 that the old one rejected. The astropy fit found a fit in 1,180 of the old rejections (6.8%) and 1,323 of the new ones (0.8%). Aperture half-width of the stars saved on M 13: previous median 2.50 px with 118 of 139 at the 2.5 px floor, new median 2.93 px with 13 at the floor. Expected-feature check (the SPE-36 method, good-signal lines found): M 13 7 of 10 (7 of 11 before), M 57 4 of 6 (the same), M 27 5 of 34 (4 of 16 before), Navi 13 of 27 (6 of 21 before). Time of the run (the spectroscopy stage with the stack's astrometry done, four worker processes), before this change and after: Navi 231 and 334 s (one Gaia timeout of 60 s inside), M 27 747 and 428 s, M 13 149 and 143 s, M 57 295 and 212 s; the new fit with the astropy retry still in place took 220 s on M 13 and 493 s on Navi.
- **Verdict:** Not judged. The angle rule meets its criterion on eight lists. The new fit is correct on the question the issue raised (no fit stays at the starting guess), and it changes which faint stars pass the signal-to-noise limit; whether the new set is better was not decided.
- **Limits:** One telescope, camera and grating, four stacks. The median of 30 ranks the trails by contrast, and in a crowded cluster (M 27, second pass) the clearest trails are blends, so the median moves by 0.1 degree between K = 20 and K = 50 there. The angle is one number for the whole field: the drift of up to 0.4 degree per 1,000 px is not followed, and a per-star refinement was not tried. The first-pass and second-pass angles differ by up to 0.1 degree because the lists differ. The comparison of spectra is one run each. The counts of starting guesses come from M 13 only. The 54% of rejected columns are faint trails whose single cross section is mostly noise; the downstream steps treat them as missing, as they treat any rejected column.
- **To tune for your setup:** Run steps 1 to 3 on your stacks. If the 30 clearest trails are not all on stars (a sparse field), the median uses every usable star.
- **Regenerate with:** No script in the repository. The runs were made with scripts in `~/.cache/astrometrics/realcheck230/angle236` (`angle_scan.py`, `dropone.py`, `ksweep.py`, `run.sh`, `variant.sh`, `an.sh`).
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_dispersion_angle_detection.py` (`test_the_batch_angle_ignores_one_blended_clearest_trail`, `test_the_batch_angle_stays_within_the_tolerance_when_one_star_is_removed`, `test_the_batch_angle_stays_within_the_tolerance_when_one_star_is_added`, `test_the_batch_angle_keeps_the_configured_angle_when_no_trail_is_clear`) and `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_extractor_c_equivalence.py` (`test_extractor_c_fit_does_not_depend_on_the_data_scale`, `test_a_column_the_c_fit_rejects_stays_rejected`).
- **Raw record:** `~/.cache/astrometrics/realcheck230/angle236/` (`scan_*.json`, `diagstats_M_13.json`, the runs' logs and databases). Not in the repository.

### SPE-44

**Columns the trail fit rejects are read at the smoothed centerline with the median-width box**

- **Claim:** The trail fit ([SPE-43](#spe-43)) rejects a column when its Gaussian collapses to a spike (sigma under 0.5 px) or leaves the search window. On the faint trails of Vega that is 57% of the columns (99,828 of 175,140). The traced extraction used to read such a column in a box the full search radius wide on the nominal straight line, although the trail sits 0.5 px (up to 1.8 px) off that line and the smoothed centerline already holds its position. It now reads the column at the smoothed centerline. Its box half-width is 2.5 times the median fitted width of the columns that did fit, taken as that column's width before the running median smooths the widths (the same aperture rule as a fitted column). The width recorded for the column stays 0, so it still counts as not fitted. If no column fits at all, the old fixed box is read. This brings back 7 of the 9 Vega stars that the rebuilt fit pushed under the feature limit (signal-to-noise 7) and 20 of the 27 M 13 stars.
- **Settings it supports:** No tuned value. The box reuses `APERTURE_SIGMA_MULTIPLIER` (see SPE-01). <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.traced_aperture_half_widths_px -->
- **Status:** Measured. On one telescope, camera and grating, two targets.
- **Data you need:** The spectral stack of a target with faint trails and its stars (Vega and M 13 here), and the previous release's per-star signal-to-noise.
- **Procedure:**
  1. Restore the copy of the library to its state before the spectroscopy run, then run the spectroscopy of the target offline (no Gaia XP download) with the code before and after the change.
  2. For each star, take the signal-to-noise that the feature limit uses, and count the stars at or above 7.
  3. Compare with the run of the previous compiled fit and list the stars that were lost and that came back.
- **Acceptance criterion:** Not recorded (set after the result). The regression test needs a faint, tilted trail to give a smaller error in its rejected columns than the wide box does.
- **What to look at:** The stars kept, the stars that came back and the ones still lost with their signal-to-noise, and the share of rejected columns.
- **Our result:** 2026-12-08, copy of the library, offline. Vega, 264 stars: kept 40 with the old compiled fit, 32 with the rebuilt fit and the wide box, 39 after this change (reading the rejected columns at the centerline with the wide box kept 38, and with the fitted-width box and no smoothing change 37). Of the 9 stars the rebuilt fit lost, 7 came back over the limit (for example 5.4 to 17.4, 2.0 to 10.1, 5.6 to 15.8, 5.5 to 12.3, 6.6 to 7.0) and 2 stayed under it (3.6 to 5.5 and 3.3 to 6.7; the old fit gave 9.9 and 8.8, both from its starting guess); one star is new. M 13, 471 stars: kept 162 with the old fit, 140 with the rebuilt fit, 168 after this change. Of the 27 stars the rebuilt fit lost, 20 came back (for example 2.3 to 7.5, 4.1 to 23.6, 4.3 to 13.1) and 7 are still lost (signal-to-noise 5.4 to 6.9; one star with a signal-to-noise of 14.0 before has no measurement now). One star kept by the rebuilt fit fell from 7.4 to 6.3. Fourteen stars are kept that the old fit did not keep. Online, 2026-12-08 (run `final3`, copy of the library, Gaia XP downloads off, the other changes of the branch included): spectra kept against the offline run `final2`: Navi 115 against 98, M 27 287 against 221, M 13 168 against 140, M 57 176 against 151, Vega 46 against 39, Alnath 28 against 29. The dispersion angles did not change. Run time of the spectroscopy on one target: Vega 84 s (83 s before the change), M 13 176 s (208 s in the earlier run, which shared the machine).
- **Verdict:** Not judged.
- **Limits:** One telescope, camera and grating. The box of a rejected column uses the median of the columns that fit, and those are biased toward wider trails because the fit rejects the narrow collapsed ones, so a rejected column may be read slightly wide; a narrower choice was not tried. The loss of a few borderline stars is real, not a fault: the old fit returned its starting guess for most faint columns and so looked more certain than it was. The neighbor-wing correction rebuilds each box width from the stored widths, so for a rejected column (width 0) it takes the median of the stored widths, which are trimmed to the usable samples and so differ slightly from the median over all steps. One run of each version.
- **To tune for your setup:** Nothing to tune.
- **Regenerate with:** No script in the repository. The runs were made with `h.py`, `go.sh` and `gom.sh` in `~/.cache/astrometrics/realcheck230/vega236`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_traced_extraction.py` (`test_traced_extraction_reads_rejected_columns_on_the_centerline`) and `astrometricslib/pipelines/spectroscopy/test/pre_processing/test_neighbor_wing_correction.py` (`test_box_half_widths_follow_the_traced_extraction_rule`).
- **Raw record:** `~/.cache/astrometrics/realcheck230/vega236/` (`out_*.json`, `findings.md`, the runs' logs). Not in the repository.

## Design estimates

These tuned values have not been measured. Each is a reasoned choice.

| ID | Setting | Value | Where | Risk if wrong | How you could measure it on your data |
| --- | --- | --- | --- | --- | --- |
| SPE-D01 | Extraction box half-width | 2.5 × trail sigma (holds about 99% of a Gaussian's light) | `APERTURE_SIGMA_MULTIPLIER` in `pre_processing/spectrum_extractor.py` | Lost star light (too narrow) or extra noise (too wide). | Extract an isolated star at 2.0, 2.5 and 3.0σ (set the constant) and compare total flux and per-sample errors (SPE-07). |
| SPE-D02 | Width smoothing window | 61 steps | `APERTURE_SIGMA_SMOOTHING_STEPS` in `pre_processing/spectrum_extractor.py` | Jumps in extracted brightness, or a box that lags the real width. | Repeat the comparison of SPE-04 for several windows. |
| SPE-D03 | Sky clipping | 3σ, at most 5 passes | `SKY_CLIP_SIGMA`, `SKY_CLIP_MAX_PASSES` in `pre_processing/spectrum_extractor.py` | Cosmic rays bias the sky level. | Run `measure_sky` on real strips containing cosmic rays (SPE-03) and compare the level with a hand-cleaned median. |
| SPE-D04 | Fewest pixels in a sky strip | 4 | `SKY_BAND_MINIMUM_SAMPLE_COUNT` in `pre_processing/spectrum_extractor.py` | A noisy sky level near the image edge. | Extract stars near the image edge and check the scatter of their sky levels. |
| SPE-D05 | Refraction limit | 20 Å along the trail (half the trail-width resolution element at 5000 Å) | `DAR_ALONG_DISPERSION_LIMIT_ANGSTROM` in `pre_processing/assess_raw_frame_quality.py` | The wavelength zero point shifts at high airmass. | Observe one star at airmass 1.1 and 2.0 with the correction off and on, and compare the wavelength zero points (SPE-11). |
| SPE-D06 | Lowest altitude for the refraction model | 20° | `MINIMUM_ALTITUDE_DEGREES` in `pre_processing/atmospheric_refraction.py` | A refraction correction used where it is unreliable. | Compare the zero point of a star observed below 25° with and without the correction. |
| SPE-D07 | Wavelength zero-point limit | 20 Å | `ZERO_POINT_OFFSET_LIMIT_ANGSTROM` in `pre_processing/wavelength_zero_point.py` | Bad zero points accepted, or good ones refused. | Collect `wavelength_zero_point_offset_angstrom` over many runs (`python -m astrometricslib.scripts.report_gate_limits`) and compare with the line spread. The offset is searched within plus or minus one measured line spread, so an offset over about 27 Å is not found in a sharp run (SPE-11). |
| SPE-D08 | Lines needed, agreement p-value | 2 lines; p ≥ 0.01 | `MINIMUM_LINES_TO_APPLY`, `AGREEMENT_MINIMUM_P_VALUE` in `pre_processing/wavelength_zero_point.py` | Wrong zero-point corrections applied. | Inject known offsets into real spectra and count wrong corrections. 2026-11-29 (SPE-11): at plus and minus 15 Å on 40 real spectra, 0.8% were wrong by over 10 Å with the run's measured line spread as the dip width and 6.7% with the camera's stored one. The O2 A band is no longer one of the lines counted. |
| SPE-D09 | Chromatic defocus limit and the two windows compared | red/blue width ratio 1.3 (seeing alone, roughly wavelength to the power -0.2, gives about 0.92 from 4600 to 6600 Å); blue window 4200 to 5000 Å and red window 6200 to 7000 Å, each needing 20 width fits | `CHROMATIC_DEFOCUS_RATIO_LIMIT`, `BLUE_WINDOW_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.BLUE_WINDOW_ANGSTROM -->, `RED_WINDOW_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.RED_WINDOW_ANGSTROM -->, `MINIMUM_SAMPLES_PER_WINDOW` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.MINIMUM_SAMPLES_PER_WINDOW --> in `pre_processing/measured_line_spread.py` | Defocused spectra pass unflagged. | Take a focus sweep and run `python -m astrometricslib.scripts.spectral_focus_sweep frame_1.fits frame_2.fits ...`; read the ratio at the best mid-spectrum focus. Tuner `spectroscopy.line_spread_windows` places the windows inside the usable range and sets the count and limit from the stored spectra. |
| SPE-D10 | Blur with the measured line spread | off | `use_measured_line_spread` argument of `SpectroscopyPipeline` | Template blur that does not match the observed star. | Classify stars of known type with the option off and on and compare the steps from the catalog type. |
| SPE-D11 | Zero-order saturation limit | 0.1% of pixels | `DEFAULT_SATURATION_FLAG_THRESHOLD` in `pipelines/shared/quality/saturation.py` | Saturated zero orders pass unflagged. | Plot `wavelength_scale_summary.offset_saturation_correlation` against the saturated share over many runs. |
| SPE-D12 | Wavelength-scale gate | 11 Å RMS (one pixel of dispersion); only spectra whose offset was applied count; judged only when at least 3 remain; offsets over 3 robust standard deviations from the median are clipped (with at least 6 spectra) | `WAVELENGTH_SCALE_LIMIT_ANGSTROM`, `MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.wavelength_scale.MINIMUM_SPECTRA_FOR_WAVELENGTH_SCALE -->, `WAVELENGTH_SCALE_CLIP_SIGMAS` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.wavelength_scale.WAVELENGTH_SCALE_CLIP_SIGMAS --> in `post_processing/wavelength_scale.py` | A poor wavelength scale passes, or a good one fails; a real outlier is hidden. The gate detail names the spectra left out or clipped. | Collect `rms_after_correction_angstrom` over many runs with `report_gate_limits.py`. Alcor, 2026-11-29: the gate read 48.6 Å over 16 spectra when unapplied offsets counted in full, and 3.2 Å over 4 applied spectra once only applied offsets counted. The five unapplied spectra were named and none were clipped. Re-run with the dip fitted at each spectrum's measured line spread, 2026-11-29 (SPE-11): Alcor read 2.8 Å over 3 applied spectra (11.5 Å before correction), Navi 2.5 Å over 4 applied (24.1 Å before; 7 measured, 3 left out as not reliable enough to apply). Both pass. |
| SPE-D13 | Processing-quality gate | 50% of classified spectra | `PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION` in `post_processing/record_quality.py` | A run with many failed spectra passes. | Collect the failed share from `stage_quality_summary` over many runs with `report_gate_limits.py`. |
| SPE-D14 | Gaia XP residual limit | 0.05 RMS (above XP's own 1 to 2% calibration error) | `GAIA_XP_RESIDUAL_RMS_LIMIT` in `post_processing/compare_to_gaia_xp.py` | Calibration errors pass, or good runs fail. | Run `compare_spectra_with_gaia_xp.py` on targets of known good calibration and take the spread. The value is hardcoded, a design estimate; a tuner on stored comparisons would be circular, since those results would set the limit that judges them. |
| SPE-D15 | Gaia XP tilt limit | 3% per 1000 Å (11% across the range; about the extinction error at 0.3 airmass) | `GAIA_XP_SLOPE_LIMIT_PERCENT_PER_1000_ANGSTROM` in `post_processing/compare_to_gaia_xp.py` | Response tilt errors pass, or good runs fail. | As above, over several nights. The value is hardcoded, a design estimate. |
| SPE-D16 | Gaia XP shift limit | 11 Å (one pixel) | `GAIA_XP_WAVELENGTH_SHIFT_LIMIT_ANGSTROM` in `post_processing/compare_to_gaia_xp.py` | Wavelength shifts pass, or good runs fail. | As above; first measure the shift's noise floor on one star observed many times. |
| SPE-D17 | Gaia XP gate, fewest stars | 3 | `MINIMUM_STARS_FOR_GATE` in `post_processing/compare_to_gaia_xp.py` | The gate decided on too few stars. | Subsample a large target and see how often three stars give the same verdict as all. |
| SPE-D18 | Second-order risk share | 10% of the brightness | `SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS` in `processing/second_order_risk.py` | Second-order light contaminates the red end unnoticed. | Compare a hot star's red end with and without a second-order blocking filter. The value is hardcoded, a design estimate. |
| SPE-D19 | Reddest catalog color compared | B-V 1.7 (the references stop at M4V, B-V 1.64) | `MAXIMUM_CALIBRATED_B_MINUS_V` in `post_processing/compare_to_catalog.py` | Cool stars compared outside the calibrated references. | Compare `synthetic_b_minus_v` with catalog B-V for M stars. |
| SPE-D20 | Response agreement tolerance | 0.02 | `DEFAULT_TOLERANCE` in `scripts/compare_instrument_responses.py` | Different responses accepted as the same. | Derive responses from pairs of standard stars on the same night and take the spread. |
| SPE-D21 | Calibration fit rejection | 10 nm RMS | literal in `SpectroscopyCalibrationTuner._fit_grating_distance` | A bad grating-distance fit accepted. | Run the tuner on several standards (SPE-12); good fits land far below. |
| SPE-D22 | Calibration dip search | 12 candidates; depth 1% (down to 0.1%); 5 × local noise; 101-sample continuum; dips within 5 samples of either end ignored | `_MAX_DIP_CANDIDATES`, `_FIRST_FRACTIONAL_PROMINENCE`, `_LAST_FRACTIONAL_PROMINENCE`, `_NOISE_PROMINENCE_MULTIPLE`, `_CONTINUUM_WINDOW_SAMPLES`, `_DIP_EDGE_MARGIN_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._DIP_EDGE_MARGIN_SAMPLES --> in `utilities/calibration_tuner.py` | True lines missed among the dip candidates. | Run the tuner on faint standards and count how often the true lines are among the candidates. |
| SPE-D23 | Registration checks | 10 matched pairs; 3σ position jump; 2.5σ amplitude. 2026-10-23: the 2.5σ background-level ("RMSE") criterion was removed (user decision). It was a sky background check mislabeled as a registration error, so its limit no longer applies. | `MIN_MATCHED_STAR_PAIRS`, `ZERO_ORDER_POSITION_JUMP_OUTLIER_SIGMA`, `ZERO_ORDER_AMPLITUDE_OUTLIER_SIGMA` in `utilities/registration_quality.py` | Bad frames missed, or good frames flagged. | Run `spectral_registration_quality_analysis.py` on sessions with known bad frames (SPE-29). |
| SPE-D24 | Extinction curve | Kitt Peak mean curve | `data/atmospheric_extinction_kpno.txt` | A wrong airmass correction across wavelength. | Observe one standard at two airmasses and fit k(λ) from the ratio. |
| SPE-D25 | Class gap table: share of cases that counts as reached; signal-to-noise grid; noise draws; field resamples | 50 percent; 3 to 30; 5; 400; a degraded copy is accepted within 3% of the target signal-to-noise | `REACHED_SHARE`, `DEFAULT_SNR_GRID`, `_SNR_TOLERANCE` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.class_gap_calibration._SNR_TOLERANCE --> in `pipelines/spectroscopy/processing/class_gap_calibration.py`; `--draws` and `--bootstrap` of the script <!-- impl: astrometricslib.pipelines.spectroscopy.processing.class_gap_calibration.REACHED_SHARE --> | A level called reached or unreachable on a share chosen without evidence. | Repeat the table with shares of 30 and 70 percent and see whether the verdict moves ([SPE-30](#spe-30)). |
| SPE-D26 | Retired: the cap of 10 stars given a spectrum in one run was removed by the user on 2026-11-01, together with the cap of 8 individually fitted neighbors in the wing fit ([SPE-D27](#design-estimates)). Every usable identified star is processed unless a caller passes `limit`. Stars with no trail on the image and stars with no catalog identity are still set aside | None | None | None: no default cap remains. | The run time of a crowded field with every star should be timed once on a real run. |
| SPE-D27 | Neighbors fitted individually in the wing fit (the correction is turned off, so this applies only if it is switched back on; see [SPE-34](#spe-34)) | 8 brightest by median box flux; the wings of all neighbors are still subtracted | `MAXIMUM_FITTED_NEIGHBORS` in `pipelines/spectroscopy/pre_processing/neighbor_wing_correction.py` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.MAXIMUM_FITTED_NEIGHBORS --> | A faint neighbor's shift left unfitted lowers the fit quality for a star, or the cap hides a failure in a field with many bright neighbors. | Compare the fit and the corrected flux with and without the cap on the stars of a crowded field. 2026-11-01, cap of 8 against no cap, on M 13 and Albireo (two images only; replayed from captured inputs): reliability unchanged on both; M 13 49 of 50 reliable stars bit-identical, one differing by 0.002% in flux and 0.1% in signal-to-noise; Albireo all 39 identical; no feature verdict flipped. Not repeated on other targets. |
| SPE-D29 | Gaia XP comparison: fewest samples, normalization window and ratio error floor, and the fewest samples in a downloaded XP spectrum | At least 30 samples to compare and 3 in a band; both spectra scaled over 5400 to 5600 Å; 1% error floor on the ratio; at least 10 samples in a downloaded spectrum (a full one has 343) | `MINIMUM_COMPARED_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.MINIMUM_COMPARED_SAMPLES -->, `MINIMUM_BAND_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.MINIMUM_BAND_SAMPLES -->, `NORMALIZATION_WINDOW_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.NORMALIZATION_WINDOW_ANGSTROM -->, `RATIO_ERROR_FLOOR_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.RATIO_ERROR_FLOOR_FRACTION --> in `post_processing/compare_to_gaia_xp.py`; `MINIMUM_SAMPLE_COUNT` <!-- impl: astrometricslib._internal.drivers.gaia_xp_driver.MINIMUM_SAMPLE_COUNT --> in `astrometricslib/_internal/drivers/gaia_xp_driver.py` | A comparison made on too few samples gives a made-up verdict; a line in the window moves every ratio; a floor set too low lets a few small-error samples decide the tilt fit. | Repeat the comparison of SPE-D14 to SPE-D16 with the window moved and the floor at 0.5% and 2%, and see whether any verdict changes. |
| SPE-D30 | Gaia XP wavelength shift search | Searched within 60 Å either way (five pixels of dispersion); high-pass sigma 400 Å; smoothing sigma 25 Å before the log derivative | `MAXIMUM_SEARCH_SHIFT_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.MAXIMUM_SEARCH_SHIFT_ANGSTROM -->, `SHIFT_HIGH_PASS_SIGMA_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.SHIFT_HIGH_PASS_SIGMA_ANGSTROM -->, `SHIFT_SMOOTHING_SIGMA_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.SHIFT_SMOOTHING_SIGMA_ANGSTROM --> in `post_processing/compare_to_gaia_xp.py` | A real shift beyond the search range is missed, or a smooth tilt drives the correlation and gives a false shift. | Shift a spectrum by known amounts and check the recovered shift, with the filters at half and twice their sigma. |
| SPE-D31 | The 4200 to 8000 Å window that the comparisons and the reports each hold a copy of (the response range itself is the setting of SPE-14) | 4200 to 8000 Å in every copy; the Gaia XP residual bands 4200 to 5000, 5000 to 6000, 6000 to 7000 and 7000 to 8000 Å; the emission-line fit stops at 8000 Å | `COMPARISON_RANGE_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.COMPARISON_RANGE_ANGSTROM -->, `COMPARISON_BANDS_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.COMPARISON_BANDS_ANGSTROM --> in `post_processing/compare_to_gaia_xp.py`; `GAIA_XP_BAND_EDGES_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.metrics.GAIA_XP_BAND_EDGES_ANGSTROM --> in `metrics.py`; `BLUE_REPORT_WAVELENGTH_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.differential_refraction.BLUE_REPORT_WAVELENGTH_ANGSTROM -->, `RED_REPORT_WAVELENGTH_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.differential_refraction.RED_REPORT_WAVELENGTH_ANGSTROM --> in `pre_processing/differential_refraction.py`; `SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.SIGNAL_TO_NOISE_MINIMUM_WAVELENGTH_ANGSTROM -->, `SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.SIGNAL_TO_NOISE_MAXIMUM_WAVELENGTH_ANGSTROM --> in `pre_processing/intensity_variance.py`; `PROFILE_START_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.PROFILE_START_ANGSTROM -->, `PROFILE_END_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.PROFILE_END_ANGSTROM --> in `pre_processing/measured_line_spread.py`; `MAXIMUM_FITTED_WAVELENGTH_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.MAXIMUM_FITTED_WAVELENGTH_ANGSTROM --> in `processing/emission_line_detector.py` | After a change of camera or grating the copies drift apart: a comparison uses samples the response marks as unusable, or leaves out good ones. | Change the response range in a copy of the code and list which copies still say 4200 to 8000 Å; the fix is one shared source for all of them. Tuner `spectroscopy.usable_range` sets every range here from the stored spectra's signal-to-noise (half its peak). |
| SPE-D32 | Zero-point dip fit: side bands, fewest samples and noise limits | Side bands start 1.5 line widths beyond the search range and are 1.5 widths wide (at least 10 noise samples a side); at least 6 samples in each side band and 6 in the line; side-band samples beyond 4 scatters dropped once; noise enlarged at most threefold (lag-1 correlation 0.8); samples no more than 1.5σ apart | `SIDE_BAND_GAP_WIDTHS` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.SIDE_BAND_GAP_WIDTHS -->, `SIDE_BAND_WIDTH_WIDTHS` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.SIDE_BAND_WIDTH_WIDTHS -->, `MINIMUM_NOISE_SAMPLES_PER_SIDE` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MINIMUM_NOISE_SAMPLES_PER_SIDE -->, `MINIMUM_SIDE_BAND_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MINIMUM_SIDE_BAND_SAMPLES -->, `MINIMUM_CORE_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MINIMUM_CORE_SAMPLES -->, `SIDE_BAND_CLIP_SIGMAS` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.SIDE_BAND_CLIP_SIGMAS -->, `MAXIMUM_NOISE_CORRELATION` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MAXIMUM_NOISE_CORRELATION -->, `MAXIMUM_SAMPLE_SPACING_SIGMAS` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MAXIMUM_SAMPLE_SPACING_SIGMAS --> in `pre_processing/wavelength_zero_point.py` | The noise is badly estimated, so a wrong zero point is applied or a good one is refused. | Inject known offsets into real spectra and count wrong or refused corrections as each value changes (as for SPE-D08). The side bands are measured in line widths, so they follow the run's measured line spread (26 to 70 Å) and no longer the stored profile (42 to 148 Å); see SPE-11. |
| SPE-D33 | Dispersion angle fit: strip, bands, tilt limit and trail checks | Strip 20 px either side of the star (at least 3 px); bands 40 px long, at least 4 bands, each peak 3 noise sigmas; 41 seed tilts up to 10 degrees; trail contrast at least 5σ; the batch angle is the median of the 30 clearest trails ([SPE-43](#spe-43)); a detection with sharpness above 0.5 is a star, not trail | `DISPERSION_ANGLE_ROI_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_ROI_HALF_WIDTH_PX -->, `DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_ROI_MINIMUM_HALF_WIDTH_PX -->, `DISPERSION_ANGLE_BAND_LENGTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_BAND_LENGTH_PX -->, `DISPERSION_ANGLE_MINIMUM_BAND_COUNT` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_MINIMUM_BAND_COUNT -->, `DISPERSION_ANGLE_MINIMUM_BAND_SIGMA` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_MINIMUM_BAND_SIGMA -->, `DISPERSION_ANGLE_SEED_SLOPE_COUNT` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_SEED_SLOPE_COUNT -->, `DISPERSION_ANGLE_MAXIMUM_TILT_DEGREES` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_MAXIMUM_TILT_DEGREES -->, `DISPERSION_ANGLE_MINIMUM_TRAIL_CONTRAST_SIGMA` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.DISPERSION_ANGLE_MINIMUM_TRAIL_CONTRAST_SIGMA -->, `TRAIL_CONTAMINATION_MAXIMUM_SHARPNESS` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.TRAIL_CONTAMINATION_MAXIMUM_SHARPNESS --> in `pipeline.py` | A real tilt beyond the limit is refused, a noise band is taken for the trail, or a neighbor's trail sets the angle. | Fit the angle on stacks of other cameras and gratings and compare it with a direct centroid fit of the trail; the checks so far used the Albireo, Vega and M 57 stacks. |
| SPE-D34 | Spike replacement in the extraction box | Baseline median 31 px wide; a pixel more than 4 noise widths above it is a spike; 2 px either side replaced too | `CONTAMINANT_BASELINE_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.CONTAMINANT_BASELINE_WIDTH_PX -->, `CONTAMINANT_THRESHOLD_SIGMA` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.CONTAMINANT_THRESHOLD_SIGMA -->, `CONTAMINANT_DILATION_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.CONTAMINANT_DILATION_PX --> in `pre_processing/spectrum_extractor.py` | A neighbor's trail stays in the spectrum, or part of the real trail is replaced. | Extract a star next to a known neighbor with the values changed and compare the fraction of the box replaced and the neighbor's leaked light. |
| SPE-D35 | Smallest extraction box, fewest cross-section pixels and narrowest accepted line width | Radius at least 3 px when a neighbor is near; box half-width at least 1 px; center found from at least 5 pixels; line width at least 0.5 px | `EXTRACTION_RADIUS_MINIMUM_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pipeline.EXTRACTION_RADIUS_MINIMUM_PX --> in `pipeline.py`; `_MINIMUM_APERTURE_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor._MINIMUM_APERTURE_HALF_WIDTH_PX -->, `_MINIMUM_CROSS_SECTION_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor._MINIMUM_CROSS_SECTION_SAMPLES -->, `_MINIMUM_FIT_SIGMA_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor._MINIMUM_FIT_SIGMA_PX --> in `pre_processing/spectrum_extractor.py` | A narrow box cuts the trail, or a fit that collapsed to a tiny width is believed. | Extract stars with close neighbors and thin trails and see where a floor changes the flux or the accepted fits. |
| SPE-D36 | Raw frame check: windows and limits for reading the zero order and following the streak | Peak read in a 6 px half-window; bands 10 px long; streak searched 80 px either side; a band counts at 5 noise units; center smoothing 1.5 px; a saturated patch within 12 px is the zero order | `ZERO_ORDER_PEAK_HALF_WINDOW_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.ZERO_ORDER_PEAK_HALF_WINDOW_PX -->, `BAND_ALONG_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.BAND_ALONG_PX -->, `TRACE_SEARCH_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.TRACE_SEARCH_HALF_WIDTH_PX -->, `MINIMUM_BAND_PEAK_SIGMA` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.MINIMUM_BAND_PEAK_SIGMA -->, `CENTRE_SMOOTHING_SIGMA_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.CENTRE_SMOOTHING_SIGMA_PX -->, `ZERO_ORDER_SATURATION_RADIUS_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.ZERO_ORDER_SATURATION_RADIUS_PX --> in `pre_processing/spectral_frame_check.py` | The streak is lost in a tilted or noisy frame, or a saturated patch in the spectrum is taken for the zero order. | Run the check on frames of known tilt, width and saturation and compare the reported numbers with direct measurements. |
| SPE-D37 | Line-spread profile: band widths and fewest width fits per band | Resolution profile in 700 Å bands needing 20 fits each, and at least 50 trail-width fits before their median is used; measured line-spread profile in 400 Å bands needing 10 fits | `RESOLUTION_PROFILE_BAND_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.RESOLUTION_PROFILE_BAND_ANGSTROM -->, `MINIMUM_FITTED_SAMPLES_PER_BAND` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.MINIMUM_FITTED_SAMPLES_PER_BAND -->, `MINIMUM_FITTED_TRAIL_WIDTH_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution.MINIMUM_FITTED_TRAIL_WIDTH_SAMPLES --> in `pre_processing/spectral_resolution.py`; `PROFILE_BAND_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.PROFILE_BAND_ANGSTROM -->, `MINIMUM_SAMPLES_PER_BAND` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.MINIMUM_SAMPLES_PER_BAND --> in `pre_processing/measured_line_spread.py` | A few noisy fits set a band's width, or a band that changes quickly is averaged too wide. | Build the profile for faint stars and for several band widths and see where the medians settle. |
| SPE-D38 | Signal-to-noise estimate: fewest elements, valid share of a window and the low-sample limit | At least 8 resolution elements in both estimators; a window is used if 80% of its samples are valid; a sample under signal-to-noise 5 counts as low | `_MINIMUM_ELEMENTS` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance._MINIMUM_ELEMENTS -->, `_MINIMUM_WINDOW_VALID_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance._MINIMUM_WINDOW_VALID_FRACTION -->, `LOW_SAMPLE_SIGNAL_TO_NOISE` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance.LOW_SAMPLE_SIGNAL_TO_NOISE --> in `pre_processing/intensity_variance.py`; `_MINIMUM_ELEMENTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_signal._MINIMUM_ELEMENTS --> in `processing/spectrum_signal.py` | A signal-to-noise number is given from too few elements, or a half-empty window sets a verdict. | Cut a good spectrum short and see at what length the estimate starts to scatter. |
| SPE-D39 | Equivalent width: fewest points, window coverage and excess-scatter test | At least 8 points in the continuum bands and 3 in the window; window covered to 90% of its width; the continuum error grows when the reduced chi-square is more than 3σ above 1 | `_MINIMUM_BAND_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.equivalent_width._MINIMUM_BAND_POINTS -->, `_MINIMUM_WINDOW_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.equivalent_width._MINIMUM_WINDOW_POINTS -->, `_MINIMUM_WINDOW_COVERAGE` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.equivalent_width._MINIMUM_WINDOW_COVERAGE -->, `_EXCESS_SCATTER_SIGMA` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.equivalent_width._EXCESS_SCATTER_SIGMA --> in `processing/equivalent_width.py` | A line at the spectrum's edge reports only the part it can see, or an unstable continuum fit sets the width. | Measure the same line at the spectrum's edge and in the middle, and with noise added, and see how the width and its error move. |
| SPE-D40 | Emission-line detector: blend limit, covered share, line count and spectrum limits | Lines whose boxes correlate at 0.6 or more are one blend; a line is covered if half its box was fitted; two lines make an emission source; continuum of degree 2; at least 30 points; noise enlarged at most to a quarter of the sample count | `BLEND_CORRELATION_THRESHOLD` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.BLEND_CORRELATION_THRESHOLD -->, `MINIMUM_COVERED_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.MINIMUM_COVERED_FRACTION -->, `MINIMUM_DETECTED_FOR_EMISSION_SOURCE` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.MINIMUM_DETECTED_FOR_EMISSION_SOURCE -->, `CONTINUUM_POLYNOMIAL_DEGREE` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector.CONTINUUM_POLYNOMIAL_DEGREE -->, `_MINIMUM_SPECTRUM_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector._MINIMUM_SPECTRUM_POINTS -->, `_MAXIMUM_INFLATION_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.emission_line_detector._MAXIMUM_INFLATION_FRACTION --> in `processing/emission_line_detector.py` | A nebula is missed or two lines of one blend are counted twice; a noisy bump is called an emission source. | Inject lines into spectra of more nebulae than M 57 and count recovered, merged and false lines. The values are hardcoded design estimates, checked on M 57 only. |
| SPE-D41 | Absorption-feature detector: continuum bands and fewest points | Continuum a degree-2 curve fitted to bands starting 1.5 resolution elements out and 3 half-windows wide; at least 8 points in the bands, 2 in the core and 30 in the spectrum | `CONTINUUM_POLYNOMIAL_DEGREE` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.CONTINUUM_POLYNOMIAL_DEGREE -->, `SHOULDER_INNER_RESOLUTION_ELEMENTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.SHOULDER_INNER_RESOLUTION_ELEMENTS -->, `SHOULDER_BAND_HALF_WINDOWS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.SHOULDER_BAND_HALF_WINDOWS -->, `_MINIMUM_SHOULDER_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._MINIMUM_SHOULDER_POINTS -->, `_MINIMUM_CORE_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._MINIMUM_CORE_POINTS -->, `_MINIMUM_SPECTRUM_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._MINIMUM_SPECTRUM_POINTS --> in `processing/spectral_feature_detector.py` | Line wings leak into the continuum and a dip reads shallow, or too few points make the depth unsteady. | Measure Balmer dips of stars with the bands moved and the degree at 1 and 3, as was done on Vega and two other stars. Tuner `spectroscopy.feature_continuum_bands` sets these from the scatter and coverage of the stored spectra. |
| SPE-D42 | Absorption-feature detector: search window and control positions for the noise test | A dip may sit within 30 Å of its rest wavelength; control positions every half of that tolerance; the fitted noise width is at least a quarter of one significance unit | `CENTER_SEARCH_TOLERANCE_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.CENTER_SEARCH_TOLERANCE_ANGSTROM -->, `_CONTROL_SPACING_TOLERANCES` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._CONTROL_SPACING_TOLERANCES -->, `_GUMBEL_WIDTH_FLOOR_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._GUMBEL_WIDTH_FLOOR_FRACTION --> in `processing/spectral_feature_detector.py` | The true dip lies outside the window, or the noise test is too confident when the controls look alike. | Run the detector on spectra with known wavelength offsets and see how the p-values and the dip positions move. |
| SPE-D43 | Absorption-feature detector: what limits a verdict | No verdict above a depth uncertainty of 0.11; no dip under 1% depth is reported; the expected depth is uncertain by 50%; the prior that a line is present is 0.5 when the type expects it and 0.1 when not. Since 2026-12-07 a feature whose continuum is not measurable, or that has fewer than 20 control positions, gets no verdict (inconclusive with a reason; SPE-24, SPE-42), so the cap acts on honest uncertainties | `MAXIMUM_UNCERTAINTY_FOR_A_VERDICT` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.MAXIMUM_UNCERTAINTY_FOR_A_VERDICT -->, `MINIMUM_REPORTED_DEPTH` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector.MINIMUM_REPORTED_DEPTH -->, `_EXPECTED_DEPTH_FRACTIONAL_UNCERTAINTY` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._EXPECTED_DEPTH_FRACTIONAL_UNCERTAINTY -->, `_PRIOR_PRESENT_WHEN_EXPECTED` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._PRIOR_PRESENT_WHEN_EXPECTED -->, `_PRIOR_PRESENT_WHEN_NOT_EXPECTED` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector._PRIOR_PRESENT_WHEN_NOT_EXPECTED --> in `processing/spectral_feature_detector.py` | A noisy dip gets a verdict, a real shallow dip is dropped, or a line the type does not expect is called present. | Test on the stored typed spectra beyond the 160 features used for the uncertainty limit, and compare verdicts with the catalog type. |
| SPE-D44 | Line indices: fewest indices and the stretch used for local noise | At least 3 indices to name a type; the noise of a line is read within 6 resolution elements either side | `MINIMUM_INDEX_COUNT` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices.MINIMUM_INDEX_COUNT -->, `LOCAL_HALF_WIDTH_ELEMENTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_line_indices.LOCAL_HALF_WIDTH_ELEMENTS --> in `processing/spectral_line_indices.py` | A type is named from a Balmer pair alone, or the noise stretch reaches other lines. | Name the types of stars of known type with the count at 2, 3 and 4 and compare with the catalog. |
| SPE-D45 | Parts of a spectrum left out of the comparison with references | Two resolution elements either side of an emission line; a neighbor with under 5% of the target's flux is not counted as contamination | `EMISSION_EXCLUSION_HALF_WIDTH_RESOLUTION_ELEMENTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis.EMISSION_EXCLUSION_HALF_WIDTH_RESOLUTION_ELEMENTS -->, `NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectrum_analysis.NEIGHBOR_CONTAMINATION_MINIMUM_FLUX_RATIO --> in `processing/spectrum_analysis.py` | Emission light stays in the comparison and shifts the type, or a faint neighbor is ignored when it matters. | Classify gamma Cas and a close pair with the values changed, and compare the types. |
| SPE-D46 | Synthetic B and V color windows and their fewest samples | B window 4350 to 4800 Å and V window 5250 to 5800 Å; at least 10 samples in each | `B_WINDOW_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.synthetic_colour.B_WINDOW_ANGSTROM -->, `V_WINDOW_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.synthetic_colour.V_WINDOW_ANGSTROM -->, `MINIMUM_SAMPLES_PER_WINDOW` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.synthetic_colour.MINIMUM_SAMPLES_PER_WINDOW --> in `processing/synthetic_colour.py` | A strong line moves the color and the catalog check fails for a good spectrum. | Compute B-V for library stars with the windows shifted and compare with the catalog values. |
| SPE-D47 | Classifier: widest range, least coverage and fewest overlapping points | Reference range 3000 to 10000 Å; at least 2500 Å of the spectrum must be covered; at least 20 overlapping points per reference | `CLASSIFICATION_WAVELENGTH_RANGE_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier.CLASSIFICATION_WAVELENGTH_RANGE_ANGSTROM -->, `MINIMUM_CLASSIFICATION_COVERAGE_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier.MINIMUM_CLASSIFICATION_COVERAGE_ANGSTROM -->, `_MINIMUM_OVERLAP_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.processing.spectral_classifier._MINIMUM_OVERLAP_POINTS --> in `processing/spectral_classifier.py` | A short piece of a trail near the image edge is classified wrongly, or a good spectrum is refused. | Cut a good spectrum to shorter ranges and see at what coverage the type starts to change. Tuner `spectroscopy.classification_limits` shortens well-matched stored spectra until 10% lose their class letter. |
| SPE-D48 | Wing fit: which neighbors count (the correction is turned off; see [SPE-34](#spe-34)) | A neighbor within 60 px across the streak is fitted, and one under 3 px away is the same star; its streak must run along half the star's samples; sky scatter read within 100 px along and 75 px across | `MAXIMUM_NEIGHBOR_DISTANCE_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.MAXIMUM_NEIGHBOR_DISTANCE_PX -->, `MINIMUM_NEIGHBOR_DISTANCE_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.MINIMUM_NEIGHBOR_DISTANCE_PX -->, `MINIMUM_OVERLAP_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction.MINIMUM_OVERLAP_FRACTION -->, `_SKY_SCATTER_HALF_LENGTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction._SKY_SCATTER_HALF_LENGTH_PX -->, `_SKY_SCATTER_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction._SKY_SCATTER_HALF_WIDTH_PX --> in `pre_processing/neighbor_wing_correction.py` | A far neighbor is fitted at the edge of the stored blur, or a duplicate listing is counted as a neighbor. | Fit stars with neighbors at known distances and compare the fitted and true neighbor light. |
| SPE-D49 | Neighbor trail fit: window, sky samples, stretch limits and center shift (the correction is turned off; see [SPE-34](#spe-34)) | Window 75 px either side; sky from the outer 8 samples; blur stretch between 0.6 and 2.0; center found in a 4 px half-window and moved at most 2 px | `DEFAULT_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending.DEFAULT_HALF_WIDTH_PX -->, `SKY_EDGE_SAMPLES` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending.SKY_EDGE_SAMPLES -->, `MINIMUM_DILATION` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending.MINIMUM_DILATION -->, `MAXIMUM_DILATION` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending.MAXIMUM_DILATION -->, `_CENTROID_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending._CENTROID_HALF_WIDTH_PX -->, `_MAXIMUM_CENTRE_SHIFT_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending._MAXIMUM_CENTRE_SHIFT_PX --> in `pre_processing/neighbor_trail_deblending.py` | The sky is read where the wings hold light (neighbor light is 10 to 15% too low), or a fit at a limit is trusted. | Fit crowded fields at several window widths and focus temperatures and compare predicted with measured neighbor light. |
| SPE-D50 | Star registration: offset search, vote winner, match distance and fewest pairs | At least 4 control points and 4 star pairs; match within 15 px; offset searched within 300 px (1000 px against a plate solution) in 6 px bins; the winning bin must hold 3 times the tallest bin outside it and its 8 neighbors | `_MIN_CONTROL_POINTS` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._MIN_CONTROL_POINTS -->, `_DEFAULT_MAX_MATCH_DISTANCE_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._DEFAULT_MAX_MATCH_DISTANCE_PX -->, `_DEFAULT_MAX_TRANSLATION_OFFSET_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._DEFAULT_MAX_TRANSLATION_OFFSET_PX -->, `_SOLUTION_MAX_TRANSLATION_OFFSET_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._SOLUTION_MAX_TRANSLATION_OFFSET_PX -->, `_TRANSLATION_BIN_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._TRANSLATION_BIN_PX -->, `_MINIMUM_PEAK_TO_RUNNER_UP_RATIO` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._MINIMUM_PEAK_TO_RUNNER_UP_RATIO -->, `_MINIMUM_OFFSET_PAIR_COUNT` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._MINIMUM_OFFSET_PAIR_COUNT --> in `pre_processing/spectral_star_registration.py` | The true shift is outside the window, two unrelated stars are paired, or one bad match moves the median. On a crowded field with no true shift, chance pairs fill many bins with several votes each, so the tallest bin passes the vote count and names stars at random; this happens when the borrowed solution of an imaging stack turned north-up is used without the turn undone, or when two bins tie or nearly tie. A ratio set too high rejects a real shift and leaves the rotation fit to line the stacks up. | Register stacks with known shifts and see how often the shift is found as the window, the bin and the counts change. Tuner `spectroscopy.registration_search` sets these from stored zero orders against the plate solution; it does not set the ratio. The ratio was checked on 2026-12-05 on M 13 only (sample data, ZWO ASI533MM Pro at 405 mm, imaging stack turned 180 degrees, 273 zero orders against 500 solved-stack stars, or 567 with saved stars): with the turn undone the true shift (0.7, 8.4) px won 181 votes against 8 to 10 outside its neighbors (18 to 23 times; 211 of 273 zero orders fall within 2 px of a Gaia DR3 star), and with the turned solution the chance peaks were 9 against 9 and 22 against 10 (1.0 and 2.2 times); the rotation fit then also gave 211 of 273. To repeat: `find_zero_order_seeds` on the spectral stack, `resolve_spectral_stack_solution`, the runner's `_registration_reference_candidates`, then build the vote histogram as `_estimate_translation_offset` does and compare the winner with the tallest bin outside its 3 by 3 block; turn the solution with `turn_wcs` in `shared/quarter_turn_wcs.py` for the turned case. |
| SPE-D51 | Star registration: when a catalog pair is split into two stars | Two stars at least 8 px apart are resolved; a companion within 25 px and at most 4 magnitudes fainter is split from the blob | `_RESOLVED_PAIR_MINIMUM_SEPARATION_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._RESOLVED_PAIR_MINIMUM_SEPARATION_PX -->, `_BLENDED_PAIR_SEARCH_RADIUS_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._BLENDED_PAIR_SEARCH_RADIUS_PX -->, `_BLENDED_PAIR_MAXIMUM_MAGNITUDE_DIFFERENCE` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration._BLENDED_PAIR_MAXIMUM_MAGNITUDE_DIFFERENCE --> in `pre_processing/spectral_star_registration.py` | A close pair keeps one name for both zero orders, or a faint star with no spectrum is given an extraction. | Register fields with pairs at known separations (Albireo at 17 px, Navi at 4 px) and count the right splits. |
| SPE-D52 | Standard star: how far from the frame center it may sit | 25 px | `MAXIMUM_STAR_OFFSET_FROM_CENTER_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.standard_star_selection.MAXIMUM_STAR_OFFSET_FROM_CENTER_PX --> in `pre_processing/standard_star_selection.py` | The wrong source is taken for the standard star, or the right star is refused after a pointing error. | Compare the offset of the standard star in many stacks with the nearest wrong source. Tuner `spectroscopy.standard_star_offset` sets the limit midway between real offsets and the nearest wrong source. |
| SPE-D53 | Radius of the reference field used to name registered stars | 1.5 degrees from the field center | `REGISTRATION_REFERENCE_FIELD_RADIUS_DEG` <!-- impl: astrometricslib.pipelines.spectroscopy.runner.REGISTRATION_REFERENCE_FIELD_RADIUS_DEG --> in `runner.py` | Stars of a far-off field name the stars of the image, or a real star near the corner is left out. | Register a target with no stars of its own and count names that belong to stars farther than the field. |
| SPE-D54 | Calibration tuner: when a star's flare is judged to bleed into the spectrum | More than 10% of the pixels at the expected spectrum start still saturated | `_FLARE_CONTAMINATION_FRACTION_THRESHOLD` <!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._FLARE_CONTAMINATION_FRACTION_THRESHOLD --> in `utilities/calibration_tuner.py` | Flare-masked extraction is switched on for a clean star, or left off for a flaring one. | Run the tuner on bright standards with and without flare and compare the fitted grating distance. No tuner: no stored data says when a flare spoiled a spectrum. |
| SPE-D55 | Instrument response fit: polynomial degree and the band skipped around each line | Degree 4 polynomial in the logarithm of observed over reference; each line skipped 1.5 line spreads either side, and at least 60 Å | `_RESPONSE_POLYNOMIAL_DEGREE` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response._RESPONSE_POLYNOMIAL_DEGREE -->, `_LINE_SKIP_HALF_WIDTH_PER_FWHM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response._LINE_SKIP_HALF_WIDTH_PER_FWHM -->, `_MINIMUM_LINE_SKIP_HALF_WIDTH_ANGSTROM` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.instrument_response._MINIMUM_LINE_SKIP_HALF_WIDTH_ANGSTROM --> in `pre_processing/instrument_response.py` | Line wings stay in the fit and the response divides them out of every target, or the blue end swings to a wrong value. | Derive the response from several standards with degrees 3, 4 and 5 and other skip widths and compare the shape and the classifier results. Tuner `spectroscopy.response_fit` picks the degree by cross-validation and the skip widths where line wings fall to 1% of the baseline. |
| SPE-D56 | Stand-in camera and grating values used when the configuration lacks them, and the default start of the extracted spectrum | Pixel size 3.76 µm; sensor 3000 by 2000 px; sensor range 350 to 900 nm; 100 grating lines per mm; grating distance 0 (reported as missing); extraction starts at 380 nm | `FALLBACK_PIXEL_SIZE_UM` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_PIXEL_SIZE_UM -->, `FALLBACK_SENSOR_WIDTH_PX` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_SENSOR_WIDTH_PX -->, `FALLBACK_SENSOR_HEIGHT_PX` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_SENSOR_HEIGHT_PX -->, `FALLBACK_SENSOR_MIN_WAVELENGTH_NM` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_SENSOR_MIN_WAVELENGTH_NM -->, `FALLBACK_SENSOR_MAX_WAVELENGTH_NM` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_SENSOR_MAX_WAVELENGTH_NM -->, `FALLBACK_GRATING_LINES_PER_MM` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_GRATING_LINES_PER_MM -->, `FALLBACK_GRATING_DISTANCE_MM` <!-- impl: astrometricslib.utilities.spectroscopy_models.FALLBACK_GRATING_DISTANCE_MM -->, `DEFAULT_EXTRACTION_START_WAVELENGTH_NM` <!-- impl: astrometricslib.utilities.spectroscopy_models.DEFAULT_EXTRACTION_START_WAVELENGTH_NM --> in `astrometricslib/utilities/spectroscopy_models.py` | Results built from the stand-ins describe a made-up camera (the loader logs a warning that names each missing setting). | Configure each camera fully and confirm that no stand-in is used; none is meant to be measured. |
| SPE-D57 | Zero-order centroid refinement: the box searched and the window the centroid is taken in | Box ±10 px and window ±8 px on the reference setup (4.3 and 3.4 star widths), scaling with the star width | `CENTROID_BOX_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.CENTROID_BOX_HALF_WIDTH_PX -->, `CENTROID_WINDOW_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.CENTROID_WINDOW_HALF_WIDTH_PX --> in `pre_processing/spectrum_extractor.py` | A biased zero-order position, which shifts the wavelength scale. | Compare the refined centroid with a two-dimensional fit on isolated zero orders. |
| SPE-D58 | Traced-trail centerline: polynomial degree | 2 (a processing setting, `[Processing.Spectroscopy] centerline_polynomial_degree`) | `CENTERLINE_POLYNOMIAL_DEGREE` <!-- impl: astrometricslib.utilities.spectroscopy_models.CENTERLINE_POLYNOMIAL_DEGREE --> in `utilities/spectroscopy_models.py` | A trace too stiff to follow a bent trail, or one that follows noise. | Fit degrees 1 to 4 on traced trails and compare the residuals about the centerline. |
| SPE-D59 | Quantum-efficiency floor | 0.01: below it the curve is clamped, so the correction is at most 100 times (a divide-by-zero guard) | `MINIMUM_QUANTUM_EFFICIENCY_FRACTION` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.quantum_efficiency_correction.MINIMUM_QUANTUM_EFFICIENCY_FRACTION --> in `pre_processing/quantum_efficiency_correction.py` | Only reached where a stored curve nears zero, at the ends of the sensor range. | Check that the stored curves stay above the floor over the extracted range. |
| SPE-D60 | Zero-order placement: faintest zero order kept, faintest quick trail estimate passed on for extraction, farthest the centroid may move a star from its mapped position, and the radius of the circle that measures its light | Net light at least 5 times the noise of the circle (the scatter of the sky ring times the square root of the pixels in the circle); a placed or seed star is passed on for extraction only when its quick trail estimate is at least 15 (the sky-subtracted light of reading boxes 8 px apart along the expected trail, over the noise of their sky bands; the central target of a stack with no sky map is exempt); centroid move at most 1.3 star widths (3 px on the reference setup); circle radius 1.5 star widths (3.5 px); sky ring from the centroid window's edge outward | `PLACEMENT_MINIMUM_SIGNAL_TO_NOISE` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement.PLACEMENT_MINIMUM_SIGNAL_TO_NOISE -->, `PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement.PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE -->, `PLACEMENT_MAXIMUM_SHIFT_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement.PLACEMENT_MAXIMUM_SHIFT_PX -->, `PLACEMENT_APERTURE_RADIUS_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement.PLACEMENT_APERTURE_RADIUS_PX --> in `pre_processing/zero_order_placement.py` | A real zero order is left out (the limits are too tight), or a catalog star with no zero order is extracted (too loose, or the centroid has locked onto a neighbor or a trail knot). Status: Partly measured for the extraction limit; a design estimate for the other limits. The extraction limit is too high and a usable spectrum is lost, or too low and a placed star with a spectrum too noisy to use is extracted (on 2026-11-29 the unlimited placement extracted 321 Alcor spectra where the star finder had given 9, and only 45 had a spectrum signal-to-noise ratio of 7, the feature limit, or more). The first limit, on the zero order's own signal-to-noise ratio, was replaced because it tracks the trail loosely (a spectrum ratio of 7 or more was found at zero-order ratios of 6 to 27) and lost 11 of the 45 usable spectra. The quick trail estimate reads the trail itself: reading boxes 8 px apart along the expected first-order trail, each the box total minus the sky level of its two bands (`measure_sky`), over the scatter of the cleaner band times the root of the box's squared weights, summed over the boxes. It takes about 0.04 s a star, and needs no camera noise model. Relation, from the 320 Alcor spectra of the 2026-11-29 re-run on a library copy that stored a spectrum ratio (`inputQuality.signalToNoise`) and a position: a least-squares fit of log10 of the spectrum ratio against log10 of the estimate over the 242 spectra with both above 0 gave a slope of 0.61 and an intercept of -0.57, with a scatter of 0.52 dex and a correlation of 0.72. The relation is loose, so the limit is not read from the fit. Of the 45 usable spectra (ratio 7 or more), 44 have an estimate of 23.3 or more (the weakest is AP J13225967+5415551, at 23.3, with a spectrum ratio of 7.7); the 45th, Gaia DR3 1565094230217108352, lies on the trail of Alcor itself and has an estimate of -190, so its spectrum is the neighbor's light. HD 238226 has an estimate of 115. The limit is 15, with a margin below 23.3: it keeps 44 of the 45 and skips 181 of the 275 unusable spectra (94 still pass). One stack, one camera and grating; the margin is chosen, not fitted. Not yet checked: the wavelength zero point, the star names and the extracted spectra must match or beat those of the star finder it replaces. | On a copy of the library, run `run_spectroscopy_analysis` on each spectral stack with the finder-based result of the previous release saved first. Compare, star by star: the names, the wavelength zero point of each spectrum (`wavelength_zero_point`), and the extracted flux. List every star placed that the finder missed, and every star the finder found that is not placed. For the extraction limit, call `estimate_trail_signal_to_noise` at the stored position of every spectrum of one stack and compare it with the spectrum ratio (`inputQuality.signalToNoise`); take a limit below the weakest estimate of a spectrum with a ratio of 7 or more that has a trail of its own, and list every star the finder found that falls below it. For the other limits, call `place_zero_orders` on one stack with the signal-to-noise limit at 3, 5 and 8 and the shift limit at 2, 3 and 5 px, and count placed stars that sit more than 8 px from any visible zero order (false placements) against catalog stars with a visible zero order that are left out. Choose the limits where both counts are near zero. |
| SPE-D61 | Saved stars that count as inside the identification's footprint | A saved star at least 20 px from every edge of the identification's stack is covered by the identification; nearer the edge, or outside, it is added from the saved stars. Whatever its place, a saved star with a spectrum that the identification does not list (no identification star at all, with no brightness cut, shares its library id, Gaia number or position) is kept too, so a star whose spectrum was saved is not dropped from the list (2026-12-07). The reference list itself is the identification's detected and catalog-only stars down to Gaia G 15.0 (SPE-36) | `REFERENCE_FOOTPRINT_MARGIN_PX` <!-- impl: astrometricslib.pipelines.spectroscopy.runner.REFERENCE_FOOTPRINT_MARGIN_PX --> in `runner.py` | Too small: a star the star finder missed near the edge has no reference. Too large: more saved stars are listed twice (a repeat is removed by id, Gaia number or position, so the cost is time only). | List the saved stars of a target that lie within 10, 20 and 40 px of the stack edge and count how many the identification lacks. |

<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_CLIP_SIGMA -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_CLIP_MAX_PASSES -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor.SKY_BAND_MINIMUM_SAMPLE_COUNT -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.assess_raw_frame_quality.DAR_ALONG_DISPERSION_LIMIT_ANGSTROM -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_refraction.MINIMUM_ALTITUDE_DEGREES -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.ZERO_POINT_OFFSET_LIMIT_ANGSTROM -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.MINIMUM_LINES_TO_APPLY -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point.AGREEMENT_MINIMUM_P_VALUE -->
<!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.measured_line_spread.CHROMATIC_DEFOCUS_RATIO_LIMIT -->
<!-- impl: astrometricslib.pipelines.shared.quality.saturation.DEFAULT_SATURATION_FLAG_THRESHOLD -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.wavelength_scale.WAVELENGTH_SCALE_LIMIT_ANGSTROM -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.record_quality.PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.GAIA_XP_RESIDUAL_RMS_LIMIT -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.GAIA_XP_SLOPE_LIMIT_PERCENT_PER_1000_ANGSTROM -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.GAIA_XP_WAVELENGTH_SHIFT_LIMIT_ANGSTROM -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_gaia_xp.MINIMUM_STARS_FOR_GATE -->
<!-- impl: astrometricslib.pipelines.spectroscopy.processing.second_order_risk.SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS -->
<!-- impl: astrometricslib.pipelines.spectroscopy.post_processing.compare_to_catalog.MAXIMUM_CALIBRATED_B_MINUS_V -->
<!-- impl: astrometricslib.scripts.compare_instrument_responses.DEFAULT_TOLERANCE -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._FIRST_FRACTIONAL_PROMINENCE -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._LAST_FRACTIONAL_PROMINENCE -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._NOISE_PROMINENCE_MULTIPLE -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner._CONTINUUM_WINDOW_SAMPLES -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.registration_quality.MIN_MATCHED_STAR_PAIRS -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.registration_quality.ZERO_ORDER_POSITION_JUMP_OUTLIER_SIGMA -->
<!-- impl: astrometricslib.pipelines.spectroscopy.utilities.registration_quality.ZERO_ORDER_AMPLITUDE_OUTLIER_SIGMA -->
