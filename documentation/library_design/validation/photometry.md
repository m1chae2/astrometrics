# Photometry Validation and Tuning

*Version 1.0 · 2026-10-15 · Status: current*

This file holds the evidence behind the photometry pipeline's tuned values: what was measured, on what data, with which library calls, and what came out. It is written for a reviewer who wants to repeat a measurement on their own camera and sky and tune the pipeline to match. The method itself (what each step does and why) is in the photometry READMEs under `astrometricslib/pipelines/photometry/`. Terms such as light curve, comparison ensemble, CV, MAD and AUC are defined in the [glossary](../../Glossary.md). The status labels (Measured, Partly measured, Design estimate) are defined in [index.md](index.md).

Every procedure below reads a target that the library already holds. A run of the photometry stage goes through the public entry point `Astrometrics().processing.photometry.run` <!-- impl: astrometricslib.pipelines.pipeline_runs.run_photometry -->, and its run-level checks (gates) are read back with `PhotometryQualitySummary.gate` <!-- impl: astrometricslib.models.quality.quality_summary.PipelineQualitySummaryBase.gate -->. Steps that need a lower-level function say so.

## Measured and partly measured values

### PHO-01

**The comparison ensemble keeps injected signals and removes shared changes (synthetic sessions)**

- **Claim:** Dividing by a fixed, vetted, inverse-variance weighted comparison ensemble keeps a 1% dip at its full depth through a steady rise in airmass, turns away a varying comparison candidate, and removes a frame-to-frame transparency change. Its scatter agrees with the propagated error.
- **Settings it supports:**
  - The method as a whole, run at its defaults. Code constants `BRIGHTEST_SKIPPED_FRACTION` = 0.02 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.BRIGHTEST_SKIPPED_FRACTION -->, `FAINTEST_BAND_FRACTION` = 0.30 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.FAINTEST_BAND_FRACTION -->, `EXCESS_SCATTER_SIGMA` = 3.0 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.EXCESS_SCATTER_SIGMA -->, `MINIMUM_COMPARISON_STARS` = 5 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.MINIMUM_COMPARISON_STARS --> and `DEFAULT_MAXIMUM_COMPARISON_STARS` = 20 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.DEFAULT_MAXIMUM_COMPARISON_STARS -->, all in `astrometricslib/pipelines/photometry/processing/comparison_ensemble.py` (changing them means editing the code; the cap is also the `maximum_comparison_stars` argument of `VariabilityAnalyzer` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer -->). The test does not tune the individual values. Relation: sanity check only.
  - The choice to leave the ensemble airmass correction off (`ensemble_airmass_correction=False` on `VariabilityAnalyzer`) and never to fit a star's own flux against airmass. Relation: derived from this entry.
- **Status:** Partly measured. Synthetic sessions only; no real field has checked the current selection.
- **Data you need:** None from the sky. To repeat it on real data, you need one session of 30 or more frames of a field with at least 20 unsaturated stars, taken while the airmass changes by 0.5 or more, ideally with a star of known transit or eclipse depth.
- **Procedure:**
  1. Build a session of light curves with known fluxes, a common airmass extinction, and a box dip in one star. The test's generator does this (internal test helper, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.photometry.test.test_comparison_ensemble_injection.simulate_session -->
  2. Normalize and detrend with the analyzer (internal class, not part of the public API; may change), then measure the dip depth as one minus the mean flux inside the dip over the mean flux outside it.

```python
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.photometry.test.test_comparison_ensemble_injection import (
    DIP_DEPTH,
    DIP_STAR,
    recovered_dip_depth,
    simulate_session,
)

session = simulate_session(dips={DIP_STAR: DIP_DEPTH}, seed=0)
analyzer = VariabilityAnalyzer()
analyzer.stellar_objects = session.stars
analyzer.timestamp_to_path = {stamp: f"frame_{i:03d}.fits" for i, stamp in enumerate(session.timestamps)}
analyzer.normalize_light_curves()
analyzer.detrend_light_curves_airmass()
print(recovered_dip_depth(session.stars[DIP_STAR]), DIP_DEPTH)
print(analyzer.comparison_set.scatter_mag, analyzer.comparison_set.expected_error_mag)
```
<!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.normalize_light_curves --> <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.detrend_light_curves_airmass --> <!-- impl: astrometricslib.pipelines.photometry.test.test_comparison_ensemble_injection.recovered_dip_depth -->
  1. For the end-to-end version, the test renders drifting FITS frames, runs `VariabilityAnalyzer.process` on them, and measures the dip the same way. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.process -->
  2. On real data, run the photometry stage and read the comparison set's record from the `comparison_ensemble` gate and from each star's `sessionSummaries` (`comparisonScatterMag`, `comparisonRejectedCount`).

- **Acceptance criterion:** The recovered depth is near 1.0 of the injected depth, and the ensemble scatter over the propagated error is near 1.
- **What to look at:** The recovered depth over the injected depth (1.0 is perfect; a value near 0.5 means the trend removal ate half the dip). Whether the varying candidate appears in `comparison_set.rejected_ids`. The ensemble scatter over the propagated error, in magnitudes (near 1 is good).
- **Our result:** Synthetic sessions, 36 frames at a 10 minute cadence (6 hours), airmass rising from 1 to 2, 25% extinction over the run.

  | Check | Result |
  | --- | --- |
  | 1%, 2 hour dip, from light curves (seeds 0 to 2) | recovered at 1.01 to 1.02% |
  | Same dip, from rendered pixel frames | recovered at 1.00% |
  | Earlier method on the same data: median of raw fluxes, quadratic airmass fit to each star's own flux | 0.51 to 0.53% from light curves, 0.30% from frames |
  | Comparison candidate carrying a 5% sinusoid | rejected from the set |
  | Comparison scatter against propagated error | equal within 20% |
  | 3% frame-to-frame transparency change | removed from every curve |

  In plain terms, the dip comes back to within 3% of its depth.
- **Verdict:** Not judged.
- **Limits:** Synthetic noise is white and Gaussian, and the recorded error equals the true noise; real fields have flat-field and centroid errors that the errors leave out (see [PHO-02](#pho-02)). The test asserts a tolerance of 10%; the exact recovered depths above were read from a run of the test, not asserted by it. The earlier-method figures come from code that no longer exists, so they cannot be re-run.
- **To tune for your setup:** If your fields have few stars, lower `MINIMUM_COMPARISON_STARS` only with care: the `comparison_ensemble` gate fails below it. If your brightest stars saturate often, raise `BRIGHTEST_SKIPPED_FRACTION`. Re-run the test file after any change.
- **Regenerate with:** `.venv/bin/pytest astrometricslib/pipelines/photometry/test/test_comparison_ensemble_injection.py` runs the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/test_comparison_ensemble_injection.py`.
- **Raw record:** None kept.

### PHO-02

**Comparison-star scatter against the predicted error on three real fields**

- **Claim:** On a clear night the comparison stars scatter only a little more than the CCD equation predicts, while a night with patchy cloud or tracking loss gives a ratio about ten times larger. A limit of 5 separates the two. The predicted per-point errors run about one fifth smaller than the real scatter. That was before the errors carried a scintillation term; the M 57 night gave a ratio of 1.5 to 1.8 before it and 1.0 after it (see [PHO-17](#pho-17)), and the limit of 5 has not been checked again on the three fields with the term.
- **Settings it supports:**
  - Code constant `MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED` = 5.0 in `astrometricslib/pipelines/photometry/post_processing/record_quality.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED -->
- **Status:** Partly measured. Three fields; the limit sits between them, but no false-positive rate was measured.
- **Data you need:** At least three single-night photometry sessions of fields with 20 or more unsaturated stars, from one camera with a known gain, including at least one night you know was clear and, if possible, one you know had passing cloud.
- **Procedure:**
  1. Run the photometry stage on each target through the public API and read two gates.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
for target_id in ("M 13", "M 81", "NGC 2403"):
    result = astrometrics.processing.photometry.run(astrometrics.targets.get(target_id))
    summary = result.quality.photometry
    ensemble = summary.gate("comparison_ensemble")
    errors = summary.gate("flux_uncertainty")
    print(target_id, ensemble.status, ensemble.measured_value, ensemble.detail)
    print(target_id, errors.status, errors.measured_value, errors.detail)
```
<!-- impl: astrometricslib.Astrometrics --> <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.photometry_run_gates -->
  1. The `comparison_ensemble` detail quotes the ensemble scatter in magnitudes next to the scatter the errors predict. Their ratio is the number the limit judges.
  2. For a night with a large ratio, look at each session's `ensembleMedianFlux` over the pictures and at the faint stars' normalized scatter, to tell cloud or tracking loss from a bad comparison set.

- **Acceptance criterion:** The ratio of ensemble scatter to predicted error stays below the gate limit of 5. Near 1 means the errors describe the noise.
- **What to look at:** The ratio of measured to predicted ensemble scatter (no unit). Near 1 means the errors describe the noise; 1.2 to 2 is normal for real data with flat-field and centroid errors; much larger means something the ensemble cannot divide out. The `flux_uncertainty` gate's median per-point error, in magnitudes.
- **Our result:** ASI 533MM Pro data, 2026-10-11, with the measured gain of [PHO-03](#pho-03).

  | Field | Ratio of ensemble scatter to predicted | Notes |
  | --- | --- | --- |
  | M 13 (41 frames) | 1.27 (1.3) | ensemble scatter 0.0142 mag against 0.0112 mag predicted, so the predicted errors are about 21% too small; `flux_uncertainty` passed with a median per-point error of 0.0205 mag |
  | M 81 | 1.66 (1.7) | |
  | NGC 2403 | 18 | 0.0655 mag against 0.0036 mag; the comparison stars' brightness fell by 30% over 16 minutes and recovered (922, 636 and 946 ADU/s); faint stars' normalized fluxes scattered 0.08 to 0.09 mag at every brightness, and the brightest 50 stars were anti-correlated with the ensemble |

  The NGC 2403 pattern is patchy cloud or tracking loss, which dividing by the ensemble cannot remove. The gate had passed that run before the limit existed; the limit was then set between these three fields.
- **Verdict:** Not judged.
- **Limits:** Three fields from one camera. The gap between 1.3 and 1.7 on clear nights is explained by noise sources the CCD equation leaves out (flat-field residuals and centroid error), but nothing here shows how it splits between them. With the gain assumed to be 1 e-/ADU, `flux_uncertainty` is `not_checked` and quotes its error as a guide only.
- **To tune for your setup:** Collect the ratio on several nights you know were clear. Set `MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED` a comfortable margin above the clear-night values and below any known cloudy night. A camera without a measured gain gives ratios of the wrong size; measure the gain first ([PHO-03](#pho-03)).
- **Regenerate with:** No script; read from the run gates by hand on 2026-10-11. `astrometricslib/scripts/report_gate_limits.py` reports the spread of saved photometry values across all targets (`python -m astrometricslib.scripts.report_gate_limits`). Each run now also stores the ratio as the metric `photometry.comparison_scatter_over_predicted_worst` (worst session; <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.worst_comparison_scatter_ratio -->) and the median per-point error as the value of `photometry.gate_flux_uncertainty`. Read them with `QualityStore.query(metric=...)` instead of `summary.gate(...)`.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### PHO-03

**Gain and read noise of the ASI 533MM Pro**

- **Claim:** In the stored 16-bit files the camera's gain at gain setting 0 is 0.783 electrons per ADU and its read noise is 3.8 electrons. A datasheet gain quoted for the sensor's own 14-bit ADU (3.6 e-/ADU) is wrong for these files.
- **Settings it supports:**
  - Config key `[Observatory.Camera.ZWO ASI533MM Pro] sensor_noise` in the configuration file: an entry for gain setting 0, offset 10, binning 1x1 holding `gain_e_per_adu` (0.783, kind `measured`) and `read_noise_e` (3.8, kind `measured`) (`astrometricslib/astrometrics.config.example.toml` ships it). The values are now keyed by camera setting: a frame at another gain, offset or binning does not use them. The pipeline reads them through the camera profile. Relation: derived from this entry. <!-- impl: astrometricslib.models.camera_profile.CameraProfile --> <!-- impl: astrometricslib.pipelines.photometry.pre_processing.detector_noise.resolve_detector_noise -->
- **Status:** Partly measured. One signal level; no full photon-transfer curve.
- **Data you need:** For your camera, at one gain setting, offset and sensor temperature: 15 or more pairs of flat frames taken back to back at one exposure (a signal near half of full scale), and 5 or more pairs of bias frames (zero-length exposures).
- **Procedure:** `astrometrics.calibration.measure_sensor_noise(camera, CaptureSetting(camera=camera.name, gain=gain, offset=offset, binning=binning))` runs these steps on the flats and bias frames in the calibration library (see [STK-35](stacking.md#stk-35); it reproduced these values on 2026-10-22). The steps, and the code that does them by hand with NumPy and Astropy, are:
  1. For each flat pair, take the central region of both frames, subtract the bias level, and form their difference. Half the variance of the difference is the random noise of one frame, because the difference cancels the fixed pixel-to-pixel pattern.
  2. For each bias pair, half the variance of the difference is the read variance in ADU squared.
  3. The gain is the mean signal divided by (the single-frame variance minus the read variance), all in ADU. The read noise in electrons is the read noise in ADU times the gain.

```python
import numpy as np
from astropy.io import fits


def single_frame_variance(path_a, path_b, box=500):
    """Half the variance of the difference of two frames, in their central box."""
    a = fits.getdata(path_a, memmap=False).astype(float)
    b = fits.getdata(path_b, memmap=False).astype(float)
    cy, cx = a.shape[0] // 2, a.shape[1] // 2
    window = (slice(cy - box, cy + box), slice(cx - box, cx + box))
    return 0.5 * np.var(a[window] - b[window]), 0.5 * (a[window].mean() + b[window].mean())


flat_pairs, bias_pairs = [], []  # lists of (path, path) for your own frames
read_variance = np.mean([single_frame_variance(a, b)[0] for a, b in bias_pairs]) if bias_pairs else 0.0
bias_level = np.mean([single_frame_variance(a, b)[1] for a, b in bias_pairs]) if bias_pairs else 0.0
gains = []
for a, b in flat_pairs:
    variance, mean = single_frame_variance(a, b)
    gains.append((mean - bias_level) / (variance - read_variance))
```

  1. Write the results into the camera's section of the configuration file with `kind = "measured"` and a `source` sentence.

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The gain in electrons per stored ADU and its pair-to-pair spread. The read noise in electrons, compared with the datasheet value at the same gain setting.
- **Our result:** ASI 533MM Pro, 2026-10-11, gain setting 0, offset 10, 0.55 s flats, -10 C, central 1000 by 1000 pixels, two sets of 15 flat pairs at about 28,000 ADU: gain 0.783 and 0.782 e-/ADU, pair-to-pair spread 0.0004. Five bias pairs: read noise 4.88 ADU, which is 3.8 e-, the same as the ZWO datasheet at gain setting 0; a median-based estimate gives 3.3 e-. The sensor is 14-bit and the files are 16-bit in steps of 4, so the gain in stored ADU is a quarter of the value in sensor ADU. With the datasheet's 3.6 e-/ADU the error bars come out about 2 times too small.
- **Verdict:** Not judged.
- **Limits:** One signal level, so no photon-transfer curve was fitted. A flat panel that flickers between frames adds variance and lowers the gain, so 0.783 is more likely too low than too high. The values hold only at gain setting 0.
- **To tune for your setup:** Measure your own camera at the gain setting you observe with. If your files store sensor ADU scaled up (as here), use the gain in stored ADU. Then re-run [PHO-02](#pho-02): the ensemble ratio should move toward 1.
- **Regenerate with:** `astrometrics.calibration.measure_sensor_noise(camera, CaptureSetting(camera=camera.name, gain=gain, offset=offset, binning=binning))` (`record_sensor_noise` with the same arguments writes the camera profile). The 2026-10-11 values were measured by hand with the code above.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### PHO-04

**Frame alignment on real fields: rotation, corner displacement and centroid offsets**

- **Claim:** A field can turn enough during a night that a shift alone leaves far stars outside the centroid box's reach. Following the turn brings them back. The corner displacement is small on steady nights and near 2 pixels on a field that turned; the per-star offsets left are centroid noise and do not track the rotation. The numbers in the first table were measured with the drift tracking that fitted a shift, rotation and scale change to anchor stars; since 2026-11-28 each frame's own Siril plate solution gave the same quantity (see [PHO-25](#pho-25)). Since issue 230 (2026-12-06) each frame's sky map comes from the stack's registration record, or from a star-match fit for a frame the record lacks ([PHO-28](#pho-28), [PHO-31](#pho-31)), and the corner displacement is read from those maps; the limits below were set on the earlier maps and have not been rechecked on the new ones.
- **Settings it supports:**
  - Code constants `MAXIMUM_CORNER_DISPLACEMENT_PX` = 1.0 <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.MAXIMUM_CORNER_DISPLACEMENT_PX --> and `MAXIMUM_CENTROID_FALLBACK_FRACTION` = 0.20 <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.MAXIMUM_CENTROID_FALLBACK_FRACTION --> in `astrometricslib/pipelines/photometry/post_processing/record_quality.py` (changing them means editing the code). Relation: sanity check only.
  - `MAX_CENTROID_SHIFT_PX` = 1.5 <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.MAX_CENTROID_SHIFT_PX --> in `astrometricslib/pipelines/photometry/pre_processing/frame_photometry.py` (changing it means editing the code). Relation: sanity check only.
  - The gate's choice to judge the corner displacement and not the per-star offset. Relation: derived from this entry.
- **Status:** Partly measured. Three fields, measured with the earlier drift tracking; the limits are not set from a measured false-positive rate.
- **Data you need:** Single-night sessions of 30 or more frames from fields of different density (a globular cluster, a galaxy field, a sparse field), including a night long enough for field rotation to show (several hours, or a mount with a known polar-alignment error).
- **Procedure:**
  1. Run the photometry stage and read the `registration_corner_displacement` gate. Its detail reports the offset of the field from the first frame, the corner displacement (95th percentile and worst picture), the median and 95th-percentile per-star offset, and the fallback share.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
result = astrometrics.processing.photometry.run(astrometrics.targets.get("NGC 2403"))
drift = result.quality.photometry.gate("registration_corner_displacement")
print(drift.status, drift.measured_value, drift.limit, drift.detail)
```

  1. For one session in detail, run the analyzer on the session's frames and read its summary (internal functions, not part of the public API; may change). `frame_paths` is the list of one session's FITS files.

```python
from astropy.io import fits

from astrometricslib._internal.drivers.interfaces.plate_solve_driver import FrameSolve
from astrometricslib.pipelines.astrometry.processing.stack_identification import read_stack_identification
from astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps import build_frame_maps
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import read_run_star_list
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.pipelines.shared.frame_orientation import read_stack_orientation

stack_path = ""  # the target's imaging stack, whose astrometry is current
frame_paths = []  # one session's FITS files, first picture first
identification = read_stack_identification(stack_path)
orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
frame_maps = build_frame_maps(frame_paths, orientation, read_run_star_list(identification))
solves = {
    path: FrameSolve(frame_map.wcs.to_header(relax=True)) for path, frame_map in frame_maps.maps.items()
}
analyzer = VariabilityAnalyzer()
analyzer.process(frame_paths, solves)
summary = analyzer.centroid_shift_summary()
if summary is not None:
    print(summary.worst_corner_displacement_px, summary)
```
<!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.centroid_shift_summary --> <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.CentroidShiftSummary --> <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_mapping.FrameMapping --> <!-- impl: astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps.build_frame_maps -->
  1. An independent check fits a rotation and scale to several hundred bright stars matched by hand.

- **Acceptance criterion:** A corner displacement under 1 pixel means a star stays on nearly the same pixels.
- **What to look at:** Corner displacement, in pixels (95th percentile over the pictures): under 1 pixel means a star stays on nearly the same pixels. Fallback share (0 to 1): the share of measurements whose own centroid was refused. Median and 95th-percentile per-star offset, in pixels: reported only, because centroid noise dominates it.
- **Our result:** ASI 533MM Pro, 2026-10-11.

  | Field | Corner displacement, 95th percentile | Notes |
  | --- | --- | --- |
  | M 13 | 0.2 px | turned 0.05 px at the corner over its night |
  | M 81 | 0.9 px | mostly the same small scale change in every picture (the star finder's centroids on the first picture against the re-centering box on later ones) |
  | NGC 2403 | 1.8 px (1.9 px worst picture) | the field turned 0.05° over the night |

  - Per-star offsets after the fit: 95th percentile 1.0 to 1.3 px and median 0.3 to 0.5 px on all three fields, unchanged by the rotation fit.
  - On NGC 2403 a shift alone left 12% of the measurements falling back to an off-star position; with the rotation fitted, 4%.
  - On M 81 the corner displacement was 0.9 px with the usual 1.5 px reach and 1.3 to 1.6 px with a reach of 3 to 4 px; an independent fit on 800 bright stars gave about 0.6 px. The wide first-pass box was pulled off by neighbors or the galaxy by several pixels on some M 81 stars; the median shift ignored them.
  - Before the gate judged the corner displacement, `registration_drift` failed M 13 on a 95th-percentile per-star offset of 1.13 px (limit 1). A replay on the frames showed centroid noise on faint and crowded stars, not rotation. M 13 now passes.
- **Verdict:** Not judged.
- **Limits:** Three fields and one camera. The first table was measured with the earlier drift tracking, and the maps are now the stack's ([PHO-31](#pho-31) measures them against stars' own centroids; the corner displacement itself has not been remeasured). The 1 pixel and 20% limits are design estimates set with these values in view, not from a false-positive rate. The 0.6 px independent fit was done by hand. The share of fallbacks counts every refusal alike, including a star whose centroid box holds a saturated pixel. On M 52 (2026-10-03, replayed on 5 frames and 2,000 stars) 4.8 percent of the star measurements fell back for a saturated pixel, 1.9 percent for a move over 1.5 px and 0.3 percent at the frame edge. A fallback for a saturated pixel left the aperture within 0.1 px of the star's own centroid, so the gate's fallback share overstates the stars that were truly mis-centered ([PHO-20](#pho-20)).
- **To tune for your setup:** If your steady nights show a corner displacement near 1 pixel, the scale term between the two centroid methods may dominate; check it on a night with no rotation before raising `MAXIMUM_CORNER_DISPLACEMENT_PX`. For larger star images (FWHM above about 4 px), the 11 px re-centering box is too small; widen `CENTROID_BOX_HALF_WIDTH_PX` and re-run this procedure.
- **Regenerate with:** No script; measured by hand on 2026-10-11. Each run now also stores the 95th-percentile corner displacement and the fallback share (worst session) as `photometry.corner_displacement_p95_worst_px` and `photometry.centroid_fallback_worst_fraction`.
- **Guarded by tests:** The gate logic is pinned by `astrometricslib/pipelines/photometry/test/post_processing/test_record_quality.py` and `astrometricslib/pipelines/photometry/test/pre_processing/test_centroid_shift_summary.py`.
- **Raw record:** None kept.

### PHO-05

**Alignment anchors chosen by signal-to-noise on a sparse field (synthetic)**

- **Claim:** In a sparse field whose detections are mostly noise peaks, choosing anchors by peak signal-to-noise recovered the frame's shift to 0.05 px, while the older rule (detections ranked 50 to 100) did not. Both rules belonged to the frame-to-frame drift tracking, which was removed on 2026-11-28 when each frame's own Siril plate solution began to place the stars.
- **Status:** Retired. Superseded by [PHO-24](#pho-24).
- **Our result:** Synthetic sparse field, 12 real stars, more than 50 detections. Injected shift (2.70, -1.30) px. The signal-to-noise rule kept the 12 stars and measured (2.70, -1.30) px; the older rule measured (-4.7, 2.1) px.
- **Limits:** One synthetic field. The code, its constants and its test were removed with the drift tracking.

### PHO-06

**Variability indices and the candidate rule on synthetic fields with known variables**

- **Claim:** Measuring each star against the field's noise model separates injected variables from constant stars far better than the raw CV (AUC 0.84). The chosen score (chi-square and excess scatter, with Stetson J as a veto) reaches an AUC of 0.94, flags no constant star, and finds 64% of injected variables of 0.01 to 0.3 mag. Using J as a veto keeps its protection against isolated bad points without lowering the ranking.
- **Settings it supports:**
  - Code constants in `astrometricslib/pipelines/photometry/processing/variability_indices.py` (changing them means editing the code): `EXCESS_SCATTER_THRESHOLD` = 1.5 <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.EXCESS_SCATTER_THRESHOLD -->, `CALIBRATION_SIGMAS` = 2.326 <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.CALIBRATION_SIGMAS -->, `MINIMUM_STARS_PER_NOISE_BIN` = 10 <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.MINIMUM_STARS_PER_NOISE_BIN -->, `NOISE_BIN_WIDTH_MAG` = 0.5 mag <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.NOISE_BIN_WIDTH_MAG --> and `MINIMUM_STARS_FOR_NOISE_MODEL` = 20. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.MINIMUM_STARS_FOR_NOISE_MODEL -->
  - The form of the score itself. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.variability_score -->
- **Status:** Partly measured. Synthetic fields, and one injection check on the whole measured star lists of M 27 and M 13 (2026-12-05; the bin width and the noise model of a field of tens of thousands of stars).
- **Data you need:** None from the sky for the synthetic fields. The real-sky counterpart is [PHO-08](#pho-08) and [PHO-09](#pho-09). The whole-field check needs the per-frame fluxes of every star of a stack's star list (see the last procedure step).
- **Procedure:**
  1. Build a field with `make_variability_field` (internal test helper, not part of the public API; may change). The field has 400 constant stars spread evenly over 6 magnitudes and 48 frames. 5% of the stars (20) carry a sinusoid (two thirds) or an eclipsing dip (one third) with an amplitude drawn log-uniformly from 0.01 to 0.3 mag. <!-- impl: astrometricslib.test.synthetic.variability_field.make_variability_field -->
  2. Run the real normalization, detrending and flagging, then score each index with the AUC.

```python
from astrometricslib.pipelines.photometry.post_processing.variability_skill import area_under_curve
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer
from astrometricslib.test.synthetic.variability_field import make_variability_field

field = make_variability_field(seed=100)
analyzer = VariabilityAnalyzer()
analyzer.stellar_objects = field.stars
analyzer.timestamp_to_path = {stamp: f"frame_{i:03d}.fits" for i, stamp in enumerate(field.timestamps)}
analyzer.normalize_light_curves()
analyzer.detrend_light_curves_airmass()
candidates = {star.id for star in analyzer.identify_variable_stars()}
scores = [
    (star.photometry.variability_score, truth)
    for star, truth in zip(field.stars, field.is_variable)
    if star.photometry.variability_score is not None
]
print(area_under_curve([s for s, t in scores if t], [s for s, t in scores if not t]))
```
<!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.identify_variable_stars --> <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill.area_under_curve -->
  1. Repeat over seeds 100 to 123 and average. The test module's `measure_auc_table` and `measure_flag_rates` do this. <!-- impl: astrometricslib.pipelines.photometry.test.test_variability_injection.measure_auc_table --> <!-- impl: astrometricslib.pipelines.photometry.test.test_variability_injection.measure_flag_rates -->
  2. Whole-field check of the noise model (2026-12-05, a library copy only). Measure every star of the stack's star list in every frame (M 27: 57,776 stars, three exposure groups of 19, 20 and 9 frames; M 13: 6,130 stars, 39 frames). In each exposure group, divide each frame by the group's comparison ensemble and build each star's light curve. Run the noise model and the candidate rule on the whole list, all stars at once: `assess_series` reads the series that `extract_series` made. Then plant a sinusoid of 0.05 or 0.10 mag peak to peak (1.5 to 4 cycles over the group, random phase) in a few stars at a time (4 per light-curve signal-to-noise bin per pass, 100 passes), re-judge the whole field, and count a star as recovered when `is_flagged` says so. The signal-to-noise bins are 1.5 times wide. Report the recovery with exact binomial (Clopper-Pearson) intervals. Tune on M 27 and hold out M 13. For the false alarms, replace every star by a constant with Gaussian scatter equal to the median scatter of the 21 or more stars nearest in brightness, and count the stars flagged.

- **Acceptance criterion:** The share of constant stars flagged is near 0.
- **What to look at:** The AUC of each index (the chance a random injected variable outranks a random constant star; 0.5 is chance, 1 is perfect). The share of constant stars flagged (should be near 0) and of injected variables flagged, by amplitude.
- **Our result:** 24 synthetic fields (seeds 100 to 123), each 400 stars over 6 magnitudes with scatter from 0.0035 mag at the bright end (set by an unrecorded 0.3% systematic term) to 0.06 mag at the faint end (photon and background noise), 48 frames. Re-run on 2026-10-15 with identical results.

  | Index | AUC (mean, sd between fields) |
  | --- | --- |
  | Coefficient of variation | 0.835, 0.039 |
  | Reduced chi-square against the propagated errors | 0.809, 0.066 |
  | Reduced chi-square against the scaled errors | 0.940, 0.044 |
  | Stetson J (scaled errors) | 0.879, 0.042 |
  | Excess scatter | 0.942, 0.042 |
  | Smallest ratio of the three indices to their thresholds | 0.880, 0.043 |
  | Chosen score (chi-square and excess scatter, J as a veto) | 0.940, 0.044 |

  - Dividing by the noise model matters more than the choice of index: chi-square against the propagated errors ranks below the CV, because those errors are too small for the bright stars; against the scaled errors it ranks with excess scatter.
  - At the thresholds, the rule flagged none of the 9,120 constant stars and 64% of the injected variables: 90% of those of 0.1 to 0.3 mag, 63% of 0.03 to 0.1 mag, 40% of 0.01 to 0.03 mag. It flagged 76% of sinusoids and 38% of eclipsing dips (a narrow eclipse puts few points in the dip).
  - In 8 fields where 5% of the points scatter five times more than the others, the rule with J flagged none of 3,040 constant stars, and the rule without J flagged 24 (0.8%).
  - **Whole real fields (2026-12-05, ASI 533MM Pro on the 405 mm optic).** The first noise model cut the stars into bins of equal star count. On a list of 47,000 stars, mostly faint, even the brightest tenth of the stars is dominated by faint ones, and the model sat far above the scatter of the bright stars. A 0.10 mag sinusoid was then recovered in 6% or fewer of the stars on M 27 at every signal-to-noise (and in 62% on M 13 at a signal-to-noise of 280 to 420). The model now uses bins of equal width, 0.5 mag. Planted sinusoids of 0.10 mag at a light-curve signal-to-noise of 280 to 420 are recovered on the whole list in 83.1% of stars on M 27 (95% interval 79.3 to 86.5, two groups of 19 and 20 frames) and 87.9% on the held-out M 13 (84.2 to 90.9). The earlier rule cut at a signal-to-noise of 130 recovers 78.6% (76.5 to 80.5) and 91.5% (89.8 to 93.0). Widths of 0.25 and 0.75 mag recover the same on M 27 (83.8% and 83.4%), so 0.5 stays; on M 13 0.25 mag gave 93.0% (90.0 to 95.4) and 0.75 mag 87.6%. Bins of at least 30 or 60 stars changed nothing. The 9-frame group of M 27 (2026-10-02, 120 s) recovers 2% (1 to 6) at 0.10 mag with the new rule and 0% with the old rule cut at 130: nine points are too few. Recovery of 0.10 mag by light-curve signal-to-noise (planted sinusoids; the two M 27 groups of 19 and 20 frames, and M 13; before is the earlier rule on the whole list; percent, with the 95% interval in brackets):

    | Signal-to-noise | M 27 before | M 27 after | M 13 before | M 13 after |
    | --- | --- | --- | --- | --- |
    | 110 to 166 | 1% (0 to 5) | 5% (3 to 8) | 2% (0 to 7) | 3% (1 to 5) |
    | 166 to 251 | 6% (2 to 12) | 30% (26 to 35) | 10% (4 to 17) | 19% (15 to 23) |
    | 251 to 379 | 0% (0 to 4) | 76% (71 to 80) | 49% (39 to 60) | 77% (73 to 81) |
    | 379 to 573 | 2% (0 to 8) | 94% (91 to 96) | 58% (48 to 68) | 98% (96 to 99) |
    | 573 to 867 | 0% (0 to 4) | 98% (96 to 99) | 13% (7 to 22) | 100% (99 to 100) |
    | 867 to 3000 | 0% (0 to 1) | 88% (86 to 89) | 7% (4 to 11) | 100% (100 to 100) |

    Each cell holds 90 to 310 plants before and 380 to 1,200 after. At 0.05 mag the recovery after is 8% (5 to 11) at 251 to 379, 34% (30 to 39) at 379 to 573 and 53% (50 to 56) above 867 on M 27, against 0 to 2% before; on M 13 it is 6%, 25% and 78% in the same bins. Above 867 on M 27 the recovery fell from 99% to 88% (0.10 mag) when the curve was made to follow the brightest stars (see the false alarms below).
  - The result hardly depends on which stars the caller keeps, because the whole list is judged. With the field cut at a signal-to-noise of 250 before judging, 0.10 mag at 280 to 420 is recovered in 75.9% (74.1 to 77.5) on M 27 and 90.7% (88.9 to 92.4) on M 13, against 83.1% and 87.9% on the whole list. Cut at 130 it is 78.6% and 86.1%.
  - False alarms. No planted signal: the rule flags no more than 3 untouched stars of 2.6 million on M 27 and 0 of 197,000 on M 13 (the earlier rule on the whole list: 0 and 0). With every star replaced by a constant of Gaussian scatter, the first version of the bin fit flagged up to 14 of 46,000 stars per draw, almost all of them the brightest stars (magnitude -7 to -4). The cause: in the brightest bins the stars scatter more (0.04 mag against 0.005 a magnitude fainter; saturation), and the rising fit pooled those bins down to the fainter level, so every star of them looked variable. Bins of at least 30 or 60 stars did not help, because the fainter pool, not the bin's own noise, set the level. The curve now takes the larger of each bin's own median and the rising fit: a dip in a bin of few stars is lifted, a bump keeps its level, and the bright stars are judged against each other. Flagged stars of the same control, three draws per group: 0, 3 and 2 of 46,857 (M 27, 2026-09-23); 0, 0 and 0 of 48,026 (2026-09-24); 0, 0 and 0 of 46,161 (2026-10-02); 0, 0 and 0 of 5,493 (M 13). The earlier rule on the whole list flags 0, 1, 2; 0, 0, 0; 1, 1, 3; and 0, 0, 0. The cost is on the brightest stars of M 27 (signal-to-noise above 867), which are now judged against stars that scatter as much.
  - Run time of `assess_series` and `extract_series` on 60,000 stars of 19 points: 6.7 s on one core (4.3 s to read the series, 2.4 s to judge them). The earlier code needed 9.5 s for the same 60,000 stars.
- **Verdict:** Not judged.
- **Limits:** Synthetic data, not the sky. The systematic term and the outlier share are the generator's choices; a real field has other error sources, so these AUCs describe the method on a field whose noise is understood. `measure_flag_rates` counts a star as flagged when its score is above 1 and does not apply the q-value test. The per-amplitude and per-shape shares and the 8-field outlier comparison are not printed by the module; they were computed by hand from the same runs. The generator's sinusoid amplitude is a semi-amplitude (peak to peak twice that), unlike [PHO-09](#pho-09), whose depths are peak to peak. The whole-field check (2026-12-05) covers two targets, one camera and optic, sinusoids planted in the measured light curves and not in frames, and a group of 9 frames that no rule recovers. The false-alarm control uses Gaussian noise at the local median scatter, not the noise of real frames.
- **To tune for your setup:** Change the generator's `systematic_fraction`, `frame_count` and `outlier_fraction` to match your own light curves (compare its scatter curve with your run's `noiseModelCurve`), then re-run the table. Raise `EXCESS_SCATTER_THRESHOLD` or `CALIBRATION_SIGMAS` if constant stars start to pass.
- **Regenerate with:** `.venv/bin/python -m astrometricslib.pipelines.photometry.test.test_variability_injection` prints the table. The whole-field check has no script in the repository yet; its scripts (`inj.py`, `ctrl2.py`, `an.py`) are in the working folder `noise_model/` of the 2026-12-05 session, outside the repository, and read the per-frame fluxes of the photometry study.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/test_variability_injection.py` and `astrometricslib/pipelines/photometry/test/processing/test_variability_indices.py` (the noise model follows the bright stars of a field made mostly of faint ones).
- **Raw record:** None kept for the synthetic fields. The whole-field check keeps its planted-signal records (`rec_sparse_*.json`) and control counts in the working folder `noise_model/`, outside the repository.

### PHO-07

**False-alarm probabilities are uniform for constant stars (synthetic)**

- **Claim:** For constant stars with correct, independent Gaussian errors, the chi-square false-alarm probability is uniform: 1% of stars fall below 0.01. The Benjamini and Hochberg q-value then keeps a field of 300 constant stars to at most 3 candidates.
- **Settings it supports:**
  - Code constant `FALSE_DISCOVERY_LEVEL` = 0.01 in `astrometricslib/pipelines/photometry/processing/variability_indices.py` (changing it means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.FALSE_DISCOVERY_LEVEL -->
  - The functions behind it. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.false_alarm_probability --> <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.benjamini_hochberg --> <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.field_error_scale -->
- **Status:** Partly measured. Synthetic white noise only; the effect of red noise is not measured.
- **Data you need:** None from the sky. On real data, a field of 200 or more stars whose catalogs list few variables.
- **Procedure:**
  1. Draw 4,000 light curves of 40 points with 1% Gaussian noise and errors equal to that noise. Compute each one's probability (internal functions, not part of the public API; may change).

```python
import numpy as np
from astrometricslib.pipelines.photometry.processing import variability_indices as vi

generator = np.random.default_rng(41)
probabilities = [
    vi.false_alarm_probability(
        vi.reduced_chi_square(1.0 + generator.normal(0.0, 0.01, 40), np.full(40, 0.01)), points=40
    )
    for _ in range(4000)
]
print(np.mean(np.asarray(probabilities) < 0.01))
```
<!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.reduced_chi_square -->
  1. For the field test, build 300 such stars and run `assess_variability` on them; count `candidates`. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.assess_variability -->
  2. On real data, take the run's `falseAlarmProbability` values for stars no catalog lists and plot their histogram; it should be flat if the errors are right and the noise is white.

- **Acceptance criterion:** The share of probabilities below 0.01 is near 0.01, and the share below 0.5 is near 0.5.
- **What to look at:** The share of probabilities below 0.01 (should be near 0.01) and below 0.5 (near 0.5). The candidate count in a constant field.
- **Our result:** 4,000 synthetic light curves: 1.0% below 0.01. Field of 300 constant stars: measured value not recorded.
- **Verdict:** Not judged.
- **Limits:** Both numbers assume noise independent from point to point. Slow systematics (red noise) make the probabilities too small, and no test measures how much. The 0.01 level is a design estimate, not tuned.
- **To tune for your setup:** If your unlisted stars' probabilities pile up near 0, your errors are too small or your noise is red; fix the gain ([PHO-03](#pho-03)) before loosening anything. Lower `FALSE_DISCOVERY_LEVEL` for fewer false alarms per field at the cost of missed variables.
- **Regenerate with:** No script; the tests run the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_variability_indices.py` (`test_constant_stars_with_correct_errors_give_uniform_probabilities`, `test_a_field_of_constant_stars_flags_nobody_at_the_false_discovery_level`). The tests assert at most 3 candidates in a field of 300 constant stars.
- **Raw record:** None kept.

### PHO-08

**The candidate rule on a real field (M 13)**

- **Claim:** On a real globular-cluster field the variability score ranks cataloged variables above other stars only weakly (AUC against catalog labels 0.61, against 0.94 on synthetic fields), and the rule accepts 5 of 37 listed variables and 11 of 403 unlisted stars. The limit is the detection threshold, not the statistic ([PHO-09](#pho-09)).
- **Settings it supports:**
  - Code constant `MINIMUM_DISCRIMINATION_AUC` = 0.7 in `astrometricslib/pipelines/photometry/post_processing/variability_skill.py` (changing it means editing the code). Relation: challenged by this entry. <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill.MINIMUM_DISCRIMINATION_AUC -->
  - The candidate rule's `FALSE_DISCOVERY_LEVEL` = 0.01 (see [PHO-07](#pho-07); changing it means editing the code). Relation: sanity check only.
- **Status:** Partly measured. One field.
- **Data you need:** One session of 30 or more frames of a field. The field needs at least 10 stars that SIMBAD, Gaia DR3 or VSX list as variable and 30 or more that they do not, with the catalog answers stored on the stars (`backfill_variable_star_flags.py` fills in Gaia DR3 and VSX).
- **Procedure:**
  1. Store the catalogs' variability answers on the stars, then run the photometry stage.

```shell
python -m astrometricslib.scripts.backfill_variable_star_flags --target "M 13" --apply
```

  1. Read the `variability_discrimination` gate, then compute the AUC of each index by hand from the saved stars.

```python
from astrometricslib import Astrometrics
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.pipelines.photometry.post_processing.variability_skill import (
    area_under_curve,
    required_auc,
)

astrometrics = Astrometrics()
result = astrometrics.processing.photometry.run(astrometrics.targets.get("M 13"))
astrometrics.targets.update(astrometrics.targets.get("M 13", required=True))
print(result.quality.photometry.gate("variability_discrimination"))
stars = astrometrics.stars.query(target=astrometrics.targets.get("M 13"), has_photometry=True)
scored = [s for s in stars if s.photometry and s.photometry.variability_score is not None]
listed = [s for s in scored if s.known_variability == KnownVariability.KNOWN_VARIABLE]
unlisted = [s for s in scored if s.known_variability == KnownVariability.NOT_LISTED]
for name in ("variability_score", "reduced_chi_square", "stetson_j", "coefficient_of_variation"):
    auc = area_under_curve(
        [getattr(s.photometry, name) for s in listed], [getattr(s.photometry, name) for s in unlisted]
    )
    print(name, auc)
print("beats chance above", required_auc(len(listed), len(unlisted)))
```
<!-- impl: astrometricslib.api.stars.StellarCatalog.query --> <!-- impl: astrometricslib.models.known_variability.KnownVariability --> <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill.required_auc -->
  1. Count the candidates in the photometry result's `variableCandidates` and split them by catalog status.

- **Acceptance criterion:** An AUC against catalog labels of at least 0.7 (the `variability_discrimination` gate limit, `MINIMUM_DISCRIMINATION_AUC`).
- **What to look at:** The AUC of the score and of each index (0.5 is chance); the AUC that beats chance at the 5% level for your group sizes; the share of listed and unlisted stars the rule accepts.
- **Our result:** M 13, ASI 533MM, 41 frames, 2026-10-11. 458 stars with indices; 37 listed as variable by SIMBAD, Gaia DR3 or VSX; 403 not listed.

  | Statistic | AUC against catalog labels, listed against unlisted |
  | --- | --- |
  | Variability score | 0.61 |
  | False-alarm probability | 0.61 |
  | Reduced chi-square | 0.61 |
  | Stetson J | 0.57 |
  | CV (earlier flag) | 0.41 |
  | Least AUC that beats chance at 5% | 0.58 |

  The rule accepted 16 stars: 5 listed variables and 11 not listed. Listed variables are 8% of the field and 31% of the accepted stars; the rule found 5 of 37 listed variables (14%) and 11 of 403 unlisted stars (2.7%). The `variability_discrimination` gate failed (0.61 is below 0.7).
- **Verdict:** Fail. The AUC against catalog labels was 0.61, below the limit of 0.7, and the `variability_discrimination` gate failed.
- **Limits:** One field, crowded at its core, where the photometry is poor. Most listed variables in M 13 are small-amplitude. A catalog listing is not proof of variability at this camera's precision, and some unlisted stars that the rule accepts may be real variables.
- **To tune for your setup:** Run this on two or three of your own fields. If the AUC stays near 0.6 with a good noise model, the detection threshold limits you ([PHO-09](#pho-09)); improving the photometry helps more than moving the thresholds. Whether to loosen the rule is a choice between missed signals and false alarms per field.
- **Regenerate with:** No script for the per-index AUCs; computed by hand on 2026-10-11. The gate itself runs in every photometry run (`photometry_run_gates`). `astrometricslib/scripts/backfill_variable_star_flags.py` stores the catalog answers (`python -m astrometricslib.scripts.backfill_variable_star_flags --limit 2000`, then `--apply`).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### PHO-09

**Smallest signal the candidate rule finds on real light curves (injection on M 13)**

- **Claim:** On M 13 the rule flags half of the injected signals at about 0.04 mag peak to peak on the brightest quarter of stars, and only at 0.16 mag on the faintest quarter. It finds nothing below 0.02 mag and flags none of the untouched stars.
- **Settings it supports:**
  - The candidate rule as a whole: `FALSE_DISCOVERY_LEVEL` = 0.01, `EXCESS_SCATTER_THRESHOLD` = 1.5 and `CALIBRATION_SIGMAS` = 2.326 (see [PHO-06](#pho-06)). It gives the measured counterpart of the `detectable_amplitude` gate's estimate, whose limit is code constant `MAXIMUM_DETECTABLE_AMPLITUDE_MAG` = 0.3 in `astrometricslib/pipelines/photometry/post_processing/record_quality.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.MAXIMUM_DETECTABLE_AMPLITUDE_MAG -->
- **Status:** Partly measured. One field; the signals are added to light curves, not pixels.
- **Data you need:** A target already run through the photometry stage, with at least 60 stars whose light curves have 25 or more points and stored catalog answers ([PHO-08](#pho-08), step 1).
- **Procedure:**
  1. Run the script on your target. It reads the stars read-only and leaves out stars the rule already flags and stars the catalogs list as variable. In each of many draws it multiplies about 8% of the field's light curves (and their errors) by a sinusoid or a box transit of one depth from 0.005 to 0.16 mag. It then runs the candidate rule on the whole field.

```shell
python -m astrometricslib.scripts.validate_photometry_injection --target "M 13" --realizations 80 --seed 1 --json m13_injection.json
```

  1. The same steps from Python:

```python
from astrometricslib.scripts.validate_photometry_injection import format_report, load_field, run_injection

stars, known_variable_ids = load_field("M 13", minimum_points=25)
result = run_injection(stars, known_variable_ids, realizations=80, seed=1)
print(format_report(result, "M 13"))
```
<!-- impl: astrometricslib.scripts.validate_photometry_injection.run_injection --> <!-- impl: astrometricslib.scripts.validate_photometry_injection.load_field --> <!-- impl: astrometricslib.scripts.validate_photometry_injection.inject_signal -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The completeness (share of injected stars flagged) by depth and brightness quarter; the depth at which it reaches 50%; the false-positive rate (the share of untouched stars flagged), with its 68% interval.
- **Our result:** M 13, 2026-10-11, 80 draws, seed 1, 408 stars able to host a signal. Brightest quarter: flagged half the time at about 0.04 mag (85% of sinusoids and 84% of transits at 0.04 mag). Faintest quarter: flagged that often only at 0.16 mag (82% of sinusoids, 69% of transits). Nothing found below 0.02 mag at any brightness. 0 of 29,760 untouched stars flagged. Most cataloged variables in a field like this vary by less than 0.04 mag, which accounts for finding 5 of 37 in [PHO-08](#pho-08). The counts were saved outside the repository (`~/astrometrics_db_backups/20261010_validation_step0/photometry_injection_m13.json`).
- **Verdict:** Not judged.
- **Limits:** The injection is made on the light curves, so it tests the candidate rule and the noise of the photometry, not the aperture photometry or the comparison-star normalization. The ensemble does not respond to an injected signal, as it would to a real variable among the comparison stars. Hosts are the field's unflagged stars, and the injected stars shift the field's noise model and thresholds slightly. Depths are peak to peak for the sinusoid and the drop for the transit. One field. The injection leaves out what an instrument does to a real light curve. On M 52 the rule flagged 12 unlisted stars out of 19; five were stars that were saturated in many frames or whose brightness changed across the field's registration steps, and the checks of [PHO-20](#pho-20) now mark them not judged.
- **To tune for your setup:** Run the script on your own targets. If the 50% depth is well above the variables you care about, improve the photometry (gain, flats, aperture) before moving the thresholds; then re-run. If untouched stars start to be flagged after a change, it went too far.
- **Regenerate with:** `astrometricslib/scripts/validate_photometry_injection.py` (`python -m astrometricslib.scripts.validate_photometry_injection --target "M 13"`; options `--realizations`, `--seed`, `--minimum-points`, `--json`).
- **Guarded by tests:** `astrometricslib/scripts/test/test_validate_photometry_injection.py`.
- **Raw record:** Saved outside the repository: `~/astrometrics_db_backups/20261010_validation_step0/photometry_injection_m13.json`.

### PHO-10

**The CV-only cutoff against the catalogs, over the whole library**

- **Claim:** The fallback rule (flag a star whose CV is above the field's median plus 7.4 MAD) flags about as large a share of unlisted stars as of cataloged variables, and the CV separates the two no better than chance. The multiplier is not what limits the search; the photometry's own scatter is.
- **Settings it supports:**
  - Code constant `DEFAULT_VARIABILITY_SIGMA_THRESHOLD` = 7.4 in `astrometricslib/pipelines/photometry/processing/variability_analyzer.py` (changing it means editing the code). <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.DEFAULT_VARIABILITY_SIGMA_THRESHOLD --> It also bears on the low-confidence margin and the `detectable_amplitude` fallback, which use the same cutoff. Relation: challenged by this entry.
- **Status:** Measured. 46,259 stars with light curves in 32 targets of the library.
- **Data you need:** A library of many targets with light curves (100 or more stars per target with 8 or more points) and stored catalog answers ([PHO-08](#pho-08), step 1).
- **Procedure:**
  1. Run the script. It reads every star's stored CV, builds the cutoff per target for each multiplier from 3 to 16 (including 7.4), and counts the stars of each catalog status above it. It also gives the AUC of CV between listed and unlisted stars, overall and between stars of similar brightness in the same target.

```shell
python -m astrometricslib.scripts.measure_variability_cutoff --output cutoff.json
```

  1. The cutoff for one field, from Python (internal function, not part of the public API; may change):

```python
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    DEFAULT_VARIABILITY_SIGMA_THRESHOLD,
    adaptive_cv_cutoff,
)

cvs = [0.01, 0.012, 0.015, 0.02, 0.05]  # the field's CVs
print(adaptive_cv_cutoff(cvs, DEFAULT_VARIABILITY_SIGMA_THRESHOLD).cutoff)
```
<!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.adaptive_cv_cutoff --> <!-- impl: astrometricslib.scripts.measure_variability_cutoff.evaluate --> <!-- impl: astrometricslib.scripts.measure_variability_cutoff.measure_separation -->
  1. For the scatter per target, run `report_gate_limits.py`, which reports the spread of each target's `lightCurveScatterRmsMag`.

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** For each multiplier, the share of cataloged variables flagged (the cutoff's completeness, or recall) against the share of unlisted stars flagged (an upper bound on its false-positive rate). The brightness-matched AUC against catalog labels (0.5 is chance).
- **Our result:** The library on 2026-10-09: 46,259 stars with light curves in 32 targets, 2,374 listed as variable by SIMBAD, Gaia DR3 or VSX. At 7.4 the cutoff flagged 5.2% of all stars, 3.8% of the cataloged variables, and 5.2% of unlisted stars. The brightness-matched AUC was 0.46, including for strong-amplitude types. The median CV of a light curve was 8% (about 0.08 mag) even among the brightest fifth of stars. Per target, the recorded median scatter ranged from 0.009 to 0.9 mag, with a median over targets of 0.29 mag. The multiplier was chosen to flag about the top 3% of stars; it flags 5.2%.
- **Verdict:** Not judged.
- **Limits:** The stored CV is a within-session scatter while the script builds the cutoff per target. Most light curves in the library predate the current comparison ensemble. The median CV among the brightest fifth and the per-target scatter range are not printed by the script; they were read from the same database by hand.
- **To tune for your setup:** Run the script on your library. If the AUC is near 0.5, changing the multiplier will not help; improve the photometry. If it is well above 0.5, pick the multiplier from the table at the completeness (recall) and false-positive rate you want.
- **Regenerate with:** `astrometricslib/scripts/measure_variability_cutoff.py` (`python -m astrometricslib.scripts.measure_variability_cutoff`; options `--minimum-stars`, `--minimum-points`, `--output`); `astrometricslib/scripts/report_gate_limits.py` for the per-target scatter.
- **Guarded by tests:** `astrometricslib/scripts/test/test_measure_variability_cutoff.py`.
- **Raw record:** None kept.

### PHO-11

**Block shuffling keeps period-search false alarms honest under red noise (synthetic)**

- **Claim:** Shuffling single points destroys slow correlated noise, so pure red noise looks significant almost every time. Shuffling blocks of three correlation lengths keeps the false-positive rate at or below its stated level.
- **Settings it supports:**
  - Code constant `_BLOCK_LENGTH_IN_CORRELATION_LENGTHS` = 3 in `astrometricslib/pipelines/photometry/processing/periodicity_search.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._BLOCK_LENGTH_IN_CORRELATION_LENGTHS -->
  - Code constants `_CORRELATION_GONE_BELOW` = 0.2 <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._CORRELATION_GONE_BELOW --> and `_LONGEST_BLOCK_FRACTION` = 0.25 <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._LONGEST_BLOCK_FRACTION --> in the same file (changing them means editing the code). Relation: sanity check only.
- **Status:** Partly measured. Simulated red noise only.
- **Data you need:** None from the sky. On real data, light curves of stars you believe constant, observed on three or more nights.
- **Procedure:**
  1. Simulate AR(1) noise (each point keeps a share `phi` of the one before) on three nights of 25 points, 10 minutes apart. Search each curve and count how often the false-alarm probability is at or below 0.05 (internal functions, not part of the public API; may change).

```python
import numpy as np
from astrometricslib.pipelines.photometry.processing import periodicity_search as search

times = np.concatenate([night + np.arange(25) * (10 / 1440) for night in range(3)])
generator = np.random.default_rng(0)
calls = 0
for _ in range(60):
    steps = generator.standard_normal(times.size)
    values = np.zeros(times.size)
    for i in range(1, times.size):
        values[i] = 0.95 * values[i - 1] + steps[i]
    flux = 1.0 + 0.01 * values
    result = search.lomb_scargle_search(times, flux, shuffle_count=99)
    calls += result.false_alarm_probability <= 0.05
print(calls / 60, search.correlation_block_length(flux))
```
<!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search.lomb_scargle_search --> <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search.correlation_block_length --> <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search.null_flux -->
  1. Pass `block_length=1` to get the plain point shuffle, and compare.

- **Acceptance criterion:** The share of pure-noise curves called significant at the 5% level is near 5%. At or below it is the safe side.
- **What to look at:** The share of pure-noise curves called significant at the 5% level; it should be near 5%, and at or below it is the safe side.
- **Our result:** 60 simulated AR(1) light curves per case, 99 noise-only versions each, share called significant at 5%:

  | Block length | 1 lag | 2 lags | 3 lags | 4 lags |
  | --- | --- | --- | --- | --- |
  | `phi` = 0.70 | 28% | 7% | 2% | 2% |
  | `phi` = 0.95 | 37% | 10% | 3% | 2% |

  A plain point shuffle called 97% (`phi` = 0.70) and 100% (`phi` = 0.95) significant. Three lags is slightly conservative, which is the safe side; one or two lags is too permissive.
- **Verdict:** Pass. At three correlation lengths the share called significant was 2% to 3%, at or below 5%.
- **Limits:** Simulated AR(1) noise only. The table was recorded in the code comment of `periodicity_search.py`; the tests check only bounds (point shuffle at least 70% at `phi` = 0.95; block shuffle at most 20 and 30% with 30 simulations). The photometry README quotes "about 5% to 10%" for the block shuffle, which matches the 2-lag column, not the 3 lags the code uses.
- **To tune for your setup:** If constant stars in your data get "possible" verdicts more often than 5% of the time, raise `_BLOCK_LENGTH_IN_CORRELATION_LENGTHS` and re-run the test.
- **Regenerate with:** No script reproduces the table.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_periodicity_null.py` (bounds only).
- **Raw record:** None kept.

### PHO-12

**Period and dip searches on pure noise and on injected signals (synthetic)**

- **Claim:** On white noise, neither search calls a light curve "detected" more often than its 1% cutoff allows. A 0.4 day cycle of 1% amplitude in 1% noise, and repeating dips of a few percent, are found.
- **Settings it supports:**
  - code constant `_FALSE_ALARM_FOR_DETECTION` = 0.01 <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._FALSE_ALARM_FOR_DETECTION --> in `astrometricslib/pipelines/photometry/processing/periodicity_search.py` (changing it means editing the code). Relation: confirmed by this entry.
  - code constant `_FALSE_ALARM_FOR_POSSIBLE` = 0.05 <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._FALSE_ALARM_FOR_POSSIBLE --> in `astrometricslib/pipelines/photometry/processing/periodicity_search.py` (changing it means editing the code). Relation: sanity check only.
  - code constant `_SHUFFLE_COUNT` = 300 <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._SHUFFLE_COUNT --> in `astrometricslib/pipelines/photometry/processing/periodicity_search.py` (changing it means editing the code). Relation: sanity check only.
  - code constant `_CYCLES_FOR_DETECTION` = 3.0 <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._CYCLES_FOR_DETECTION --> in `astrometricslib/pipelines/photometry/processing/periodicity_search.py` (changing it means editing the code). Relation: sanity check only.
- **Status:** Partly measured. Synthetic white noise only.
- **Data you need:** None from the sky. On real data, a star with a known period and amplitude observed on three or more nights (an eclipsing binary or a short-period pulsator).
- **Procedure:**
  1. Run the script's period checks (it also runs the spectral checks; `--skip-standards` leaves out the real-star part). The noise check uses 200 points over 2.5 days with 1% Gaussian noise.

```shell
python -m astrometricslib.scripts.validate_spectral_and_period_analysis --trials 100 --skip-standards
```

  1. The period part alone, from Python:

```python
from astrometricslib.scripts.validate_spectral_and_period_analysis import validate_period_searches

passed = validate_period_searches(25)
```
<!-- impl: astrometricslib.scripts.validate_spectral_and_period_analysis.validate_period_searches --> <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search.box_search -->
  1. On a real star, use the public `Astrometrics().stars.record_periodicity(star)` and compare the saved period and verdict with the known ones. <!-- impl: astrometricslib.api.stars.StellarCatalog.record_periodicity -->

- **Acceptance criterion:** The share of pure-noise curves called "detected" stays near 1%. The script fails above 3%.
- **What to look at:** The share of pure-noise curves called "detected" (should stay near 1%; the script fails above 3%). The share of injected signals detected at each amplitude or depth.
- **Our result:** Run for this register on 2026-10-15, `validate_period_searches(25)` (25 light curves per case, 200 points over 2.5 days, 1% Gaussian noise, 300 shuffles per search; about 6 minutes).

  | Case | Share called "detected" |
  | --- | --- |
  | Cycle search, pure noise | 0 of 25 |
  | Dip search, pure noise | 0 of 25 |
  | 0.4 day sinusoid, semi-amplitude 1, 2 and 4% | 100% each |
  | 0.04 day dips every 0.5 day, depth 2, 4 and 8% | 100% each |

  The script's noise checks passed. Before this run, no result of the period part had been recorded.
- **Search speed (2026-11-23).** The false-alarm probability is (1 + m) / (1 + n) for m of n shuffles at least as strong as the data, and a verdict is "not detected" whenever it is above 0.05. A search therefore stops once (1 + m) / (1 + planned shuffles) is above 0.05, and reports n, the shuffles it ran. The repeat for the family-wise correction stops against the matching one-search limit. The shuffles also run on threads (PHO-D39). Checked on the stored light curves of M 27, M 81, NGC 7331, M 106, M 57 and M 52 (the Bubble Nebula field), each search run with the code before the change and after it:

  | Check | Result |
  | --- | --- |
  | Searches compared | 122 (cycle and dip) |
  | Verdict the same | 121 of 122 |
  | Period the same (the 121 with the same verdict) | 121 of 121 |
  | Searches that ran every planned shuffle (all "detected" and "possible" results) | 12; false-alarm probability identical in all 12 |
  | Searches that stopped early | 98; probability above 0.05 both before and after in all 98; median 21 shuffles, range 7 to 253 |
  | The one different verdict | A star with zero flux in all 52 measurements. Before: "possible", probability 1/301, from a periodogram that was not a number. After: "insufficient data" with a note. |

  Time of the whole period-search step (`search_periods_and_save`) on one 12-core computer, with the 5 brightest stars that have at least 5 days (M 27) or 1 day (M 81) of data, and no other load:

  | Target | Before | After | Where the time went before (cycle first pass, dip first pass, cycle repeat) |
  | --- | --- | --- | --- |
  | M 27 (5 stars, spans of 8 to 9 days) | 192 s | 39 s | 24.5 s, 127.5 s, 40.3 s |
  | M 81 (5 stars, spans of 2 to 3 days) | 186 s | 28 s | 21.4 s, 164.8 s, 0 s |

  The verdicts, periods and family-wise probabilities of all 20 searches in the two steps were the same, except that the searches that stopped early report a probability from fewer shuffles (7 to 74 instead of 150 or 300), all above 0.05. A job that searches the target's own star and 10 others scales these times by about 2.
- **Verdict:** Pass. 0 of 25 pure-noise curves were called detected in each search, and the script's noise checks passed.
- **Limits:** White noise and a regular cadence only; real light curves have red noise ([PHO-11](#pho-11)) and gaps between nights. With 25 trials per case a rate of 0 means fewer than about 4% at 68% confidence. The hold-out and alias checks and the family-wise correction are not part of this script. The speed check used light curves already in the library, not new signals, so it shows that the early stop and the threads leave results unchanged, not that more signals are found. The times use the light curves stored in the library on that date, not the light curves of the slow jobs themselves, which later runs replaced.
- **To tune for your setup:** Change the cadence, span and noise in `validate_period_searches` to match your own light curves and re-run. If noise is called detected too often, raise the shuffle count or tighten `_FALSE_ALARM_FOR_DETECTION`.
- **Regenerate with:** `astrometricslib/scripts/validate_spectral_and_period_analysis.py` (`python -m astrometricslib.scripts.validate_spectral_and_period_analysis`; options `--trials`, `--skip-standards`).
- **Guarded by tests:** Fixed cases in `astrometricslib/pipelines/photometry/test/processing/test_periodicity_search.py`; the early stop, the thread count and the family limit in `test_periodicity_early_stop.py`; the light curves that once stopped a search in `test_periodicity_robustness.py` (same folder).
- **Raw record:** None kept.

### PHO-13

**Scatter of constant stars with an earlier median ensemble (NGC 2244)**

- **Claim:** With an earlier ensemble (the median of 200 stars ranked 100th to 300th by brightness), constant stars on a 3-hour NGC 2244 sequence scattered by less than 0.012 mag. The current comparison set has not been measured on this field.
- **Settings it supports:** None of the current values; it is kept as the only real-field scatter figure for a differential ensemble on this camera. The current selection is `select_comparison_set`. <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.select_comparison_set -->
- **Status:** Partly measured. Earlier method; not repeated with the current comparison set.
- **Data you need:** One session of 25 or more frames over 2 or more hours of an open cluster with many stars of similar brightness.
- **Procedure:**
  1. Run the photometry stage on the target with the current code.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
target = astrometrics.targets.get("NGC 2244")
frames = astrometrics.targets.frames.query(target, filter_name="Luminance")
result = astrometrics.processing.photometry.run(target, frames=frames)
print(result.quality.photometry.gate("comparison_ensemble").detail)
```

  1. Read the comparison scatter in magnitudes from the gate detail, and the scatter of the field's constant stars from the run's `noiseModelCurve` (`result.quality.photometry.photometry_metrics.noise_model_curve`). <!-- impl: astrometricslib.models.quality.quality_summary.PhotometryQualitySummary -->

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The scatter of non-variable stars, in magnitudes, at each brightness.
- **Our result:** NGC 2244 (DS-NGC2244), 29 frames, 10,800 s total exposure: non-variable stars scattered by less than 0.012 mag (about 1.1%) with the earlier median ensemble. Date of measurement not recorded.
- **Verdict:** Not judged.
- **Limits:** The method that produced it no longer exists. The figure is evidence about the data and the shape of the method, not about current performance.
- **To tune for your setup:** Use [PHO-02](#pho-02) for the current set.
- **Regenerate with:** `astrometricslib/scripts/run_empirical_validation.py` runs the photometry stage on NGC 2244, M 81 and NGC 2903 (`python -m astrometricslib.scripts.run_empirical_validation --camera "ZWO ASI 533MM Pro"`); it does not print the scatter, which was read by hand.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### PHO-14

**Cross-session star matching on an 8-session target (M 81)**

- **Claim:** Tracking each session on its own and then matching stars across sessions by sky position gives correct per-session measurements and one light curve per star. A repeat run gives the same result. Since issue 230 every session measures the one star list of the stack, so the sessions of a target share almost all their stars (about 50,000 on M 27, where the per-session route shared 428, 0 and 0; [PHO-28](#pho-28)), and a rerun replaces the target's light curves instead of adding to them. Before the light curves are joined, each later session is multiplied by one tie factor found from the stars it shares with a reference session, so a constant star has the same normalized level in every session (see the session tie result under Our result).
- **Settings it supports:**
  - code constant `CROSS_SESSION_MATCH_RADIUS_ARCSEC` (5 arcsec on the reference setup, 2.61 pixels of the camera, so it follows the plate scale), used as the `tolerance_arcsec` of `_match_and_merge_across_sessions` in `astrometricslib/pipelines/photometry/batch.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.photometry.batch.CROSS_SESSION_MATCH_RADIUS_ARCSEC --> <!-- impl: astrometricslib.pipelines.photometry.batch._match_and_merge_across_sessions --> <!-- impl: astrometricslib.pipelines.photometry.batch._merge_light_curves -->
  - code constants `MINIMUM_TIE_STARS` = 20 and `TIE_CLIP_SIGMA` = 3 in `astrometricslib/pipelines/photometry/session_tie.py`, used by `measure_session_tie` and `_tie_sessions_to_the_field`. Relation: sanity check only ([PHO-D37](#design-estimates)). <!-- impl: astrometricslib.pipelines.photometry.session_tie.MINIMUM_TIE_STARS --> <!-- impl: astrometricslib.pipelines.photometry.session_tie.TIE_CLIP_SIGMA --> <!-- impl: astrometricslib.pipelines.photometry.batch._tie_sessions_to_the_field -->
- **Status:** Partly measured. One target for the matching, measured on the per-session route that issue 230 replaced; the match radius was not varied, and the new route has not run on M 81. The session tie was checked on stored M 57 results only (see the session tie result under Our result); no run with the tie has been made on the library.
- **Data you need:** One target observed on several nights (5 or more sessions over weeks or months), each session plate-solved.
- **Procedure:**
  1. Run the photometry stage on the target twice and compare the stored stars.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
counts = []
for _ in range(2):
    result = astrometrics.processing.photometry.run(astrometrics.targets.get("M 81"))
    astrometrics.targets.update(astrometrics.targets.get("M 81", required=True))
    counts.append(result.quality.photometry.photometry_metrics.cross_session_match_count)
print(counts, result.results["photometry"]["crossSessionMatchCount"])
```

  1. Count the distinct stars before and after matching, and check that a second run adds, removes or changes no rows.
  2. Check the `session_plate_solve` gate: a session whose reference frame has no sky map from the stack is left out of matching.

- **Acceptance criterion:** The share of frames with a zero flux for a star is near 0.
- **What to look at:** The number of merges; whether a repeat run is identical; the share of frames with a zero flux for a star (should be near 0); whether false alarms fall on the faintest stars, as noise predicts.
- **Our result:** M 81 (DS-M81), 258 frames in 8 sessions (2023-05 to 2026-05). 11,392 session-scoped stars matched down to 8,422 (2,970 merges); a repeat run added, removed or changed 0 rows. One session was left out because one of its frames referenced another target's stack. Before per-session tracking, 85 to 94% of frames read zero flux for a star, and 75% of the brightest fifth of stars were flagged variable by the earlier CV flag. After per-session tracking, 223 of 258 frames were processed. The brightest fifth's flag rate fell to 14%, and the faintest fifth's was 46%, close to the single-session NGC 2903 (DS-NGC2903) baseline of 47%. Distinct stars rose from 1,353 to 11,392 before matching. Session tie, read from stored results on 2026-11-22: M 57 (2 sessions, 2026-09-21 and 2026-10-03). Before the tie, the two sessions' comparison ensembles shared no star (ensemble median flux 6,320 and 2,511 ADU per second), and every star's normalized level differed by a factor of about 1.965 between the sessions while its raw flux agreed within 2.4%. The stored pooled `coefficientOfVariation` had a median of 0.198 over 480 matched stars, and star 0 showed a between-session amplitude of 0.97 mag. All of that came from the ensembles. Applying `measure_session_tie` to the stored per-session medians (read-only; 409 tie stars after clipping, the stored data do not say which stars a session flagged) gave a factor of 0.509 (1/1.965) with a spread of 0.53% and an uncertainty of 0.03%. With the factor applied, the median pooled CV of the same 480 stars is 0.0077, and the tie stars' own amplitude between the sessions has a median of 0.004 mag (90th percentile 0.02 mag). Star 0 keeps 0.24 mag of change that the ensembles do not explain. A run of the photometry stage on the library with the tie has not been made.
- **Verdict:** Not judged.
- **Limits:** One target, and the per-session route; since issue 230 the stars are not found or named per session, so the star counts and merge counts above will differ from a new run's (the stack's list is far longer, and only the stars above the floor of [PHO-27](#pho-27) are saved). The flag rates use the earlier CV-only flag, not the current candidate rule. Dates of the runs were not recorded. The session tie assumes the two ensembles differ by one common factor, which holds when both are made of steady stars. A comparison star that itself changed between nights moves the factor by at most its share of the field (the tie uses hundreds of stars, 20 at the fewest). The check above uses two sessions of one target and one camera; a target with sessions at different exposure times, filters or sky brightness is not covered.
- **To tune for your setup:** If your plate solutions are poorer than about 1 arcsec, or your fields are crowded, change `tolerance_arcsec` and repeat; too large a radius merges neighbors, too small leaves the same star split.
- **Regenerate with:** `astrometricslib/scripts/run_empirical_validation.py` (photometry part); the repeat-run comparison was done by hand.
- **Guarded by tests:** Matching is pinned by `astrometricslib/pipelines/photometry/test/test_merge_errors_and_times.py`.
- **Raw record:** None kept.

### PHO-15

**Differential catalog zero point of one frame (M 57, one night)**

- **Claim:** The zero point of a frame, found from one fixed set of catalog stars, is steady from frame to frame to within about 0.0013 mag from the star counts alone, and it falls by the same amount for every star when cloud passes. It is exploratory: the observatory has no night labeled photometric, so no truth exists to check its absolute level. The level carries a star-sample error of 0.04 mag and systematic effects that are not removed (color, the L filter against the catalog band, aperture loss as the stars widen, an unflattened frame, mixed SIMBAD sources).
- **Settings it supports:**
  - code constant `CENTRAL_RADIUS_HALF_DIAGONAL_FRACTION` = 0.5 in `astrometricslib/pipelines/photometry/processing/catalog_zero_point.py`. Relation: sanity check only. The region keeps about 39 percent of a square frame's area. The corner region was never measured. <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.CENTRAL_RADIUS_HALF_DIAGONAL_FRACTION -->
  - code constant `MINIMUM_STARS_FOR_ZERO_POINT` = 10, which also decides the band: Gaia G is used when its fixed set has at least this many stars. Relation: sanity check only. The M 57 night had 59 Gaia G and 89 SIMBAD V stars in the central region; Gaia G wins. <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.MINIMUM_STARS_FOR_ZERO_POINT -->
  - code constant `SESSION_STAR_FRAME_SHARE` = 0.8. Relation: sanity check only. All 59 Gaia G stars passed the cuts in all 61 frames, cloud frames included, so the share did not bind on this night. <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.SESSION_STAR_FRAME_SHARE -->
  - code constant `MINIMUM_SIGNAL_TO_NOISE` = 20. Relation: sanity check only. The flux errors come from the CCD equation with the camera profile's gain (0.783 e-/ADU for this camera), so they are not the unit-gain guess; a session whose gain is unknown stores its zero points as assumed. <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.MINIMUM_SIGNAL_TO_NOISE -->
  - the camera profile's photometric linearity limit (60,000 ADU for the ASI 533MM Pro) as the cut on a star's peak pixel, not the 65,000 ADU saturation threshold. Relation: sanity check only. With no limit in the profile nothing is measured.
  - the choice not to apply a color term to the stored value. Relation: derived from this entry (the first version of it measured the SIMBAD V stars of the same night): a color slope of -0.18 mag per mag of B-V did not shrink the star-to-star scatter (0.189 mag before, 0.191 after) and did not steady the frames. The slope is stored only for SIMBAD V sessions. The Gaia G session of this entry stores none, because Gaia G stars carry no B-V color in this library.
- **Status:** Partly measured. One target, one camera, one night of 61 frames, 59 Gaia G stars. Repeatability was measured in-sample, and the absolute level has no truth to check against.
- **Data you need:** One night of 30 or more light frames of a field with at least 30 catalog stars of one band in the central region, with a plate solution or a catalog identification for the reference frame, from one camera and filter, and a camera profile with a photometric linearity limit.
- **Procedure:**
  1. Run the photometry stage on one night of frames. The record step stores a zero point for every measured frame (before any frame is dropped as an outlier) and the star-sample error of its level, and for a SIMBAD V session the color slope.

```python
from datetime import datetime

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.quality_store import QualityStore

astrometrics = Astrometrics()
target = astrometrics.targets.get("M 57")
night = "2026-10-03"
frames = [
    frame
    for frame in target.frames
    if frame.role == "LIGHT"
    and "533" in frame.camera
    and datetime.fromtimestamp(frame.timestamp - 43200).strftime("%Y-%m-%d") == night
]
astrometrics.processing.photometry.run(astrometrics.targets.get("M 57"), frames=frames)
rows = QualityStore.from_configuration(astrometrics.config).query(
    metric="photometry.catalog_zero_point_gaia_g_mag", target_id="M 57"
)
print([(row.value, row.uncertainty, row.sample_count) for row in rows])
```
<!-- impl: astrometricslib.Astrometrics --> <!-- impl: astrometricslib._internal.drivers.quality_store.QualityStore -->

  1. For repeatability, split the fixed star set into two random halves, find each half's zero point in every frame with `differential_frame_estimates` <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.differential_frame_estimates -->, and take the robust spread of the differences. Repeat for 50 random splits. For the error, compare `standard_error_of_median` <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.standard_error_of_median --> with `bootstrap_median_error` <!-- impl: astrometricslib.pipelines.shared.quality.frame_statistics.bootstrap_median_error --> on the same differences. For the dependence on seeing, regress the steady frames' zero points on `frame.star_width_moffat_px`. The scripts are in the session's scratch folder (`science/s2/`): `run_s2.py` and `evidence_s2b.py`.

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The frame zero points in magnitudes (higher is more sensitive; a drop is cloud, haze or dew, or a sharp loss of focus). Their standard error (the frame-to-frame precision, small because the same stars are used each time), against the star-sample error of the level (large, because the stars differ from each other). The slope against star width.
- **Our result:** 2026-10-23, M 57, night of 2026-10-03, 61 luminance frames (all 60 s, read from EXPTIME; the first version of this entry said 30 s) of the ASI 533MM Pro on the Apertura 75Q, run on a scratch copy of the library with the frames read only. SIMBAD is matched before Gaia, so the ambiguity filter removes only SIMBAD stars; of the 355 stars with a catalog magnitude, 59 Gaia G and 89 SIMBAD V stars lay in the central region and the session used Gaia G. All 59 passed the cuts in every frame. Code version: the working tree of this change.
  - Level and cloud. The 53 steady frames have a median zero point of 19.37 mag in Gaia G. Eight frames fell as low as 18.52 mag, 0.85 mag below the steady median, and all 61 frames still have a value (59 stars each).
  - Frame-to-frame precision. Two independent halves of the stars differ by a robust sigma of 0.0025 mag, which makes each half good to 0.0018 mag and the full set to about 0.0012 mag. The stored analytic error has a median of 0.0013 mag (0.0009 to 0.015 over the frames; the largest are cloud frames). Against a bootstrap on three steady frames the analytic error was 0.0023, 0.0043 and 0.0013 mag against 0.0026, 0.0031 and 0.0008 mag, so it is the right size but not exact. The steady frames still wander by a robust sigma of 0.013 mag, ten times the noise, so something other than counting noise moves them.
  - Absolute level. The star-sample error of the level is 0.039 mag (analytic); a bootstrap gives 0.057 mag, so the analytic value is about 30 percent low where the stars have heavy tails.
  - Seeing. Over the 53 steady frames the star width (Moffat FWHM) ran from 1.6 to 2.9 px. The zero point changes by -0.010 +/- 0.009 mag per pixel of width (r = -0.15), so no dependence is resolved over that range. The expected loss of a tenth to two tenths of a magnitude at 3.3 px is therefore not seen here; no aperture correction is added.
  - Color slope. None: a Gaia G session stores no slope.
  - Cost. The copy's NGC 2244 night of 2026-01-17 tracks only 492 stars (the stage caps the tracked stars), and the zero point step took 0.001 to 0.002 s there for 17 and 1 frames (two sessions); the whole stage took 37 s. At the full scale of about 11,700 stars, 60 frames and one band (synthetic stars through `session_zero_points`, nothing else), the step took 0.23 s. The extra memory is four arrays of stars times frames (11,700 by 60, about 5.6 MB each). The cost is negligible next to the aperture photometry.
  - Uncertainty and sample size: 61 frames, one night. Data split: in-sample.
- **Verdict:** Not judged.
- **Limits:** A run whose reference stack lies turned 180 degrees from the frames (a meridian flip) put its apertures on other stars until 2026-11-28, when photometry began to place stars through each frame's own plate solution; the M 31 rows of 2026-11-05 (25.25) and one NGC 2244 session (24.1) are wrong for that reason, and the current code gives 19.5 on the M 31 frames (see [WAY-77](wayfinding.md#way-77)). One night, one camera. The night was not labeled photometric. Photometry measures raw frames with no flat field, so the level carries whatever vignetting is left in the central region. The L filter and the sensor are not a catalog band, so the level depends on star color. The aperture is fixed at 4 px with no aperture correction. The flux errors assume a gain taken from the profile. The stored standard error is the frame-to-frame precision, not the error of the absolute level. Very cloudy frames of other nights may leave fewer than 10 stars and then have no value. The SIMBAD V band was not exercised on this run (the first version of this entry measured it on the same frames).
- **To tune for your setup:** Change `CENTRAL_RADIUS_HALF_DIAGONAL_FRACTION` after measuring the offset of the inner and outer stars on frames flat-fielded with your own master flat. Change `MINIMUM_SIGNAL_TO_NOISE` if your faint stars bias the median. Then repeat the procedure above.
- **Regenerate with:** The procedure above; no script in `astrometricslib/scripts/`.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_catalog_zero_point.py` (an injected zero point and an injected cloud are recovered with star offsets in place; the band rule, fixed set, region and cuts; the linearity limit; the color slope; paths and ordering) and `astrometricslib/pipelines/photometry/test/post_processing/test_record_zero_point.py` (including `validate_output` with two sessions).
- **Raw record:** None kept.

### PHO-16

**Spread of a night's frame zero points, as evidence for the night-summary helper**

- **Claim:** One number (the robust spread of a session's frame zero points) can summarize how much the transparency wandered on a night: 0.0139 mag over the 61 frames of one night of M 57, and 0.0129 mag over its 53 steady frames. The helper `zero_point_scatter` computes it; the pipeline does not store it. A night summary is made when it is read, on the observatory side. The use case that asked for it ("Is tonight photometric?") was removed on 2026-10-24. It is exploratory: no night here is labeled photometric, so no spread separates a steady night from a cloudy one.
- **Settings it supports:**
  - code constant `MINIMUM_FRAMES_FOR_SCATTER` = 10 in `astrometricslib/pipelines/photometry/processing/catalog_zero_point.py`. Relation: sanity check only. With 61 frames the bootstrap error of the spread is 0.0030 mag (22 percent); with 53 it is 0.0018 mag (14 percent). <!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.MINIMUM_FRAMES_FOR_SCATTER -->
- **Status:** Partly measured. One night of 61 frames; the spread has no truth to check against.
- **Data you need:** One night of 10 or more frames with frame zero points ([PHO-15](#pho-15)).
- **Procedure:**
  1. Read the stored zero points of a run and pass them to the helper.

```python
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import zero_point_scatter

rows = QualityStore.from_configuration(astrometrics.config).query(
    metric="photometry.catalog_zero_point_gaia_g_mag", target_id="M 57"
)
print(zero_point_scatter([row.value for row in rows if row.value is not None]))
```
<!-- impl: astrometricslib.pipelines.photometry.processing.catalog_zero_point.zero_point_scatter --> <!-- impl: astrometricslib._internal.drivers.quality_store.QualityStore -->

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The spread in magnitudes, with its frame count and bootstrap error. Compare it with the frame-to-frame precision of [PHO-15](#pho-15) (0.0013 mag): the difference is real wander.
- **Our result:** 2026-10-23, the same 61 frames of M 57 as [PHO-15](#pho-15), differential Gaia G zero points. Spread of all 61 frame zero points: 0.0139 +/- 0.0030 mag; of the 53 steady frames: 0.0129 +/- 0.0018 mag. The eight cloud frames (down to 0.85 mag below the steady median) raise the spread by only 8 percent because the spread is robust. The precision from the star counts alone is 0.0013 mag, so the steady frames wander by about 0.013 mag beyond measurement noise. Airmass is no longer stored by this stage, so no extinction slope is attempted; the airmass range of the night (1.08 to 1.19) was too small to see one in the first version of this entry. Sample size: 61 frames, one night. Data split: in-sample.
- **Verdict:** Not judged.
- **Limits:** The spread leaves out frames with no zero point (heavy cloud), so it flatters a night with solid cloud. It treats the frames as independent, which neighboring frames in slow cloud are not, so its error is too small. One night. The metric that would use it has a review date of 2027-04-30.
- **To tune for your setup:** Raise `MINIMUM_FRAMES_FOR_SCATTER` if you want a tighter error on the spread; its error falls about as one over the square root of the frame count.
- **Regenerate with:** The procedure above; no script in `astrometricslib/scripts/`.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_catalog_zero_point.py` (the spread is the robust sigma and ignores a cloudy outlier; too few frames give no spread).
- **Raw record:** None kept.

### PHO-17

**Noise model by source: photon, sky, read and scintillation, for stars of stated magnitudes**

- **Claim:** The noise of one measurement can be written as four separate parts for a star of any catalog magnitude. Photon, sky and read noise come from the saved flux errors: the photometry made each error with the CCD equation, so the squared error in electrons minus the star's own electrons is exactly the background term (a unit test recovers it to 1e-9), and the read part is the camera's read noise squared times the geometry of the circle and the sky ring. Scintillation is Young's formula and is model-derived. On the M 57 night the model reproduces the scatter of the stars of magnitude 11 to 13 to within 8 percent and falls below the scatter of the brightest stars (9 to 11) by a third or more. The brightest stars' excess is mostly saturation: of the 67 stars of magnitude 9 to 11, the 9 whose peak pixel reaches the clip (about 65,500 ADU) scatter a median 31 mmag, while the 58 below 55,000 ADU scatter 4.7 to 5.1 mmag, still 1.3 to 1.4 times the model with scintillation. The rest of that gap is scintillation that the CCD errors do not carry. On 2026-11-22 the excess in quadrature over the errors of the 58 unsaturated stars was 4.6 to 5.4 mmag for the 30 s session and 3.1 to 3.7 mmag for the 60 s session, flat in magnitude and falling as 1 / sqrt(exposure). Young's formula for the 75 mm aperture at 1460 m with the factor of 1.5 of Osborn and others (2015) gives 4.8 and 3.6 mmag. The photometry therefore adds a scintillation term to every point's error, with a coefficient measured from each session's comparison stars (see the 2026-11-22 result below and [PHO-D38](#design-estimates)).
- **Settings it supports:**
  - code constants `YOUNG_COEFFICIENT` = 0.09, `YOUNG_AIRMASS_POWER` = 1.75 and `SCINTILLATION_SCALE_HEIGHT_M` = 8000 in `astrometricslib/pipelines/photometry/processing/noise_budget.py`. Relation: sanity check only. They are literature values; the M 57 night is consistent with them within the limits of the check below ([PHO-D27](#design-estimates)). <!-- impl: astrometricslib.pipelines.photometry.processing.noise_budget.YOUNG_COEFFICIENT -->
  - code constant `NOISE_MODEL_MAGNITUDES` = (10, 12, 14) in `astrometricslib/pipelines/photometry/metrics.py`. Relation: sanity check only. They span the stars of the M 57 field that have 40 or more points. <!-- impl: astrometricslib.pipelines.photometry.metrics.NOISE_MODEL_MAGNITUDES -->
- **Status:** Partly measured. One night of one target, 366 stars; the photon, sky and read parts are checked against the scatter of those stars, scintillation is a model whose site height is unknown.
- **Data you need:** One photometry run with a camera gain and read noise known for its setting, a catalog zero point, an optic with a focal length and ratio in the configuration and frames whose headers give an airmass.
- **Procedure:**
  1. Run the photometry stage on one night. The record step stores the rows in a step of their own.
  2. Compare the model's total noise at a stated magnitude with the robust scatter (1.4826 times the median absolute deviation, times 1.0857) of the normalized light curves of the stars of that magnitude.

```python
from datetime import datetime

from astrometricslib import Astrometrics

astrometrics = Astrometrics()
target = astrometrics.targets.get("M 57")
frames = [
    frame
    for frame in target.frames
    if frame.role == "LIGHT"
    and "533" in frame.camera
    and datetime.fromtimestamp(frame.timestamp - 43200).strftime("%Y-%m-%d") == "2026-10-03"
]
astrometrics.processing.photometry.run(astrometrics.targets.get("M 57"), frames=frames)
for part in ("photon", "sky", "read"):
    for row in astrometrics.quality.records.query(
        metric=f"photometry.model_noise_{part}_at_mag12_mag", target=astrometrics.targets.get("M 57")
    ):
        print(part, row.status, row.value)
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** At each stated magnitude, the three electron parts and scintillation, in magnitudes, against the measured scatter of stars of that magnitude. The sum in quadrature is the model's floor: the measured scatter should lie at or above it.
- **Our result:** 2026-10-23, M 57, night of 2026-10-03, 61 frames of 60 s (ASI 533MM Pro, Apertura 75Q, gain 0.783 e-/ADU, read noise 3.8 e-), run on a scratch copy; Gaia G zero point; the frame headers gave airmasses 1.07 to 1.08. Model rows (mmag), photon / sky / read at G 10: 2.10, 0.78, 0.12; at G 12: 5.27, 4.94, 0.75; at G 14: 13.2, 31.2, 4.7. Scintillation (75 mm, airmass about 1.07, 60 s, sea level assumed): 2.83 mmag, against 2.24 mmag from the electrons at G 10. The measured scatter of the normalized light curves (`science/s5/check_noise_model.py`): G 9 to 11, 62 stars, median 5.1 mmag (16 to 84 percent: 4.2 to 31.5), model 2.2 mmag from electrons alone and 3.6 with scintillation; G 11 to 13, 271 stars, median 7.2 mmag (5.6 to 9.6), model 7.3 and 7.8; G 13 to 15, one star with 40 points. Split of the G 9 to 11 bin by each star's median peak pixel in the 61 frames (`science/s5/bright_split.py`, which captures the peaks the photometry measures in memory): peak under 40,000 ADU, 46 stars, median scatter 5.05 mmag (16 to 84 percent: 4.19 to 6.13), median G 10.75; peak 40,000 to 55,000 ADU, 12 stars, 4.71 mmag (4.04 to 5.13), median G 9.94; peak above 55,000 ADU, 9 stars, 30.98 mmag (7.24 to 39.17), all at or near the 65,532 ADU clip. The 266 stars of G 11 to 13 that have peaks scatter 7.27 mmag with peaks no higher than 24,160 ADU. Sample: 24,291 light-curve points behind the background term. Data split: in-sample (no value is fitted). With the scintillation term: 2026-11-22, M 57, both sessions, from the stored per-frame fluxes and CCD errors (read-only), normalized again with and without the term; site height 0 as in the configuration. The 60 s session (51 frames, 20 comparison stars) was measured: coefficient 1.23 (1.47 with the site height set to 1460 m), a term of 3.5 mmag. The 30 s session has only 10 frames in the stored data, below the minimum of 20, so it used the fallback factor 1.5: 5.7 mmag with the site at 0 and 4.8 mmag at 1460 m. Measured scatter over the median error, by Gaia G bin (before the term, then after it, site at 0). 60 s session: G 7 to 10, 1.86 then 1.02; G 10 to 11, 1.52 then 1.01; G 11 to 12, 1.15 then 0.95; G 12 to 13, 0.97 then 0.88. 30 s session: G 7 to 10, 2.01 then 0.81 (0.93 with the site at 1460 m); G 10 to 11, 1.63 then 0.85; G 11 to 12, 1.31 then 0.95; G 12 to 13, 1.25 then 1.05. The comparison stars' scatter over the predicted error went from 1.48 to 1.02 (60 s) and from 1.83 to 0.78 (30 s, fallback with the site at 0; 0.91 at 1460 m). The ratio of 1 for the bright stars follows from fitting the coefficient to the comparison stars of the same session. It shows that the term is the right size for the field's other bright stars, and it does not show that the cause is only the air.
- **Verdict:** Not judged.
- **Limits:** One night, one camera and one target. The measured scatter holds the comparison ensemble's noise, any real variability and cloud, and the model has no term for them. The brightest stars scatter more than the model. The split by peak shows the large excess belongs to stars at the clip (saturation or the nonlinearity above about 60,000 ADU), and it shows no rise between the stars under 40,000 ADU and those at 40,000 to 55,000 ADU. For the unsaturated stars the scatter stays 1.3 to 1.4 times the model with scintillation (about 3.5 mmag in quadrature). Candidates the data are consistent with, and this check cannot separate: a scintillation coefficient 1.5 times Young's (the factor Osborn et al. 2015, MNRAS 452, 1707, measured on average) would make scintillation about 4.3 mmag and the total about 4.8 mmag; no flat field (the frames are not flat-fielded) combined with the pointing wander of the stars across the sensor; and noise from the comparison ensemble. The faint bin has one star, because stars need 40 points. Scintillation is ASSUMED: it uses a sea-level site and the literature coefficient 0.09, and no bound is claimed. The site's real height would lower it (by about 12 percent for each kilometer, from the exp(-h/8000) factor), while measured coefficients run about 1.5 times Young's (Osborn et al. 2015), so the true value may lie on either side. The star-to-star correlation of scintillation that the normalization removes is not modeled. The dark current is assumed to be zero, as the photometry assumes. The noise is that of one star in one frame, not of a differential light curve. Method change, not yet measured on real data: since 2026-11-22 a star's saturated points are removed from its light curve before any statistic or search (design estimate [PHO-D36](#design-estimates); the counts `photometry.saturated_points_removed_count` and `photometry.stars_with_saturated_points_removed_count` record the removal). The scatter of the stars at the clip, measured here before the change, is the baseline to compare against: after the change the same run should show those stars with far fewer points and a scatter near that of the other bright stars. This has only been checked with synthetic light curves in unit tests.
- **To tune for your setup:** Set the site height in the configuration (`elevation` in `[Observatory.Location]`) so the height is no longer assumed (the coefficient stays a literature value); list the optic with its focal ratio. Then repeat the procedure.
- **Regenerate with:** The procedure above and `science/s5/check_noise_model.py` in the session's scratch folder; no script in `astrometricslib/scripts/`.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_noise_budget.py` (Young's formula by hand, the exact recovery of the background term from the CCD equation, the sum of the sources) and `astrometricslib/pipelines/photometry/test/post_processing/test_record_science_outcomes.py` with `test_runner_science_outcomes.py` (assumed gain, read noise and site height, missing airmass, the runner storing the rows).
- **Raw record:** None kept.

### PHO-18

**Window function of the observing times: the strongest alias peaks of a run**

- **Claim:** The window function of a run's frame times is stored as the frequency and power of its three strongest peaks. Two periods whose frequencies differ by one of these frequencies cannot be told apart by the run. A run of one night has no daily echo and stores nothing. The function is the same Lomb-Scargle call the alias check uses.
- **Settings it supports:**
  - code constant `ALIAS_PEAK_COUNT` = 3 in `astrometricslib/pipelines/photometry/processing/observing_window.py`. Relation: sanity check only. On the real runs checked here the first three peaks all have power near 1, so three is not shown to be enough. <!-- impl: astrometricslib.pipelines.photometry.processing.observing_window.ALIAS_PEAK_COUNT -->
  - code constant `MAXIMUM_ALIAS_FREQUENCY_PER_DAY` = 2 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.photometry.processing.observing_window.MAXIMUM_ALIAS_FREQUENCY_PER_DAY -->
- **Status:** Partly measured. The peaks follow from the times alone, so they are exact for the times used; what has not been checked is that they predict which periods a real light curve confuses.
- **Data you need:** Any run of two or more nights.
- **Procedure:**
  1. Collect the distinct frame times of the run and call `strongest_window_peaks` <!-- impl: astrometricslib.pipelines.photometry.processing.observing_window.strongest_window_peaks -->, or read the six `photometry.window_alias_*` rows of a run.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
for rank in (1, 2, 3):
    for quantity in ("frequency_per_day", "power_fraction"):
        for row in astrometrics.quality.records.query(
            metric=f"photometry.window_alias_{rank}_{quantity}", target=astrometrics.targets.get("Vega")
        ):
            print(rank, quantity, row.value, row.reason)
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The frequencies of the peaks (cycles per day) and their power from 0 to 1. A power near 1 means the schedule cannot separate periods that differ by that frequency.
- **Our result:** 2026-10-23, the stored light curves of the scratch copy, frame times taken from the five stars nearest each target (`science/s5/real_outcomes.py`). Nightly schedules give the daily echo: M 106, 2 nights, 1.019 per day (power 1.00); M 81, 3 nights, 0.950 and 1.901 per day; NGC 2244, 3 nights, 0.983 per day (power 1.00) and 1.310 (0.90). Albireo, 2 nights 3 days apart, 0.986, 1.314 and 1.643 per day, all of power 1.00 (a spacing of 0.329 per day, one over the 3.04 days between the nights). Vega, 2 nights months apart, 0.024, 0.032 and 0.040 per day (a spacing of one over 42 days). With two clusters of identical nights every peak of the series has power near 1, so their order is decided by small differences and the set of frequencies, not the rank, is what to read. The 26 targets with one night store nothing, and the M 57 run on 2026-10-03 stored six not-measured rows with the reason. The last run of all 38 targets with light curves used the final code and gave the same peaks. Sample: the number of distinct frame times, 9 to 299. Data split: not applicable.
- **Verdict:** Not judged.
- **Limits:** Frame times are taken from the stars' light curves, which leave out frames dropped as outliers. A window made of a few clusters of nights has many equal peaks, so the first three are not the only ones that matter. The window says nothing about the star's own brightness changes. The peaks are listed only up to 2 cycles per day; a period shorter than 12 hours is not searched for aliases.
- **To tune for your setup:** Change `ALIAS_PEAK_COUNT` to store more peaks; a new rank also needs two metric declarations in `photometry/metrics.py`.
- **Regenerate with:** The procedure above; no script in `astrometricslib/scripts/`.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_observing_window.py` (the window is 1 at zero frequency and equals the alias check's call, nightly sampling puts the peak at one per day, a single night stores nothing) and `astrometricslib/pipelines/photometry/test/post_processing/test_record_science_outcomes.py`.
- **Raw record:** None kept.

### PHO-19

**Target amplitude, from its own light curve or from the VSX catalog, each with its source**

- **Claim:** The amplitude of the target star is stored twice and the two are never mixed. From the light curve it is the difference between the faintest and brightest of ten phase-bin medians, once at least eight bins hold three points each; the period is the star's own periodogram result when it is detected or possible, else the VSX period. From the catalog it is the VSX magnitude range. On an injected sine of 0.40 mag with 600 points over 12 cycles the fold gives 0.40 within 8 percent (the ten bins smooth the extremes). Only a target that is a single star by its name gets an amplitude, and its star is the one carrying the target's catalog name, not the nearest star. On the 38 targets with light curves in the scratch copy none gives a light-curve amplitude: 27 are clusters, galaxies, nebulae or solar system bodies by name, 7 have no catalog-identified star carrying their name, 3 have a named star 726 to 1,005 arcsec from the target position (the cross-check refuses them), and 1 (Mirach) has its star but neither a period from its periodogram nor a VSX period.
- **Settings it supports:**
  - code constants `PHASE_BIN_COUNT` = 10, `MINIMUM_POINTS_PER_BIN` = 3 and `MINIMUM_FILLED_BIN_FRACTION` = 0.8 in `astrometricslib/pipelines/photometry/processing/target_amplitude.py`. Relation: sanity check only ([PHO-D28](#design-estimates)). <!-- impl: astrometricslib.pipelines.photometry.processing.target_amplitude.PHASE_BIN_COUNT -->
  - code constant `MAXIMUM_TARGET_DISTANCE_ARCSEC` = 30 in the same file. Relation: sanity check only. The distance is a cross-check only: the star is found by its name, and one farther than this from the target's position is refused, not used. <!-- impl: astrometricslib.pipelines.photometry.processing.target_amplitude.MAXIMUM_TARGET_DISTANCE_ARCSEC -->
- **Status:** Design estimate. The fold is tested on injected light curves only; no stored run has a target star with a period and a covered cycle.
- **Data you need:** A run whose target is a periodic variable with a light curve covering most of a cycle, and VSX answers saved on the star (`backfill_variable_star_flags.py --refresh-vsx-ranges`).
- **Procedure:**
  1. Run the photometry stage, then read the three `photometry.target_*` rows.
  2. For the catalog value, fetch it with `vsx_entries_from_matches` <!-- impl: astrometricslib.pipelines.shared.variable_star_catalogs.vsx_entries_from_matches --> (the backfill script saves it on the star).

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
for metric in (
    "photometry.target_light_curve_amplitude_mag",
    "photometry.target_phase_coverage_fraction",
    "photometry.target_catalog_amplitude_mag",
):
    for row in astrometrics.quality.records.query(metric=metric, target=astrometrics.targets.get("Mirach")):
        print(metric, row.status, row.value, row.reason)
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The light-curve amplitude with its error and its phase coverage, beside the catalog amplitude and its band. Where both exist, a light curve far below the catalog value is a smoothed or partly covered cycle, or a different band.
- **Our result:** 2026-10-23. Injection: a 0.40 mag sine, 600 points over 12 cycles, gave an amplitude within 8 percent of 0.40; a fold on a wrong period (1.37 times) gave under 0.2; 3 days of a 10-day period filled too few bins and gave none. Stored runs, rerun on 2026-10-24 with the star found by its catalog name (`science/s5/real_outcomes.py`, 38 targets): 27 are not stars by name, 7 have no star carrying their name, 3 have a named star 726 to 1,005 arcsec from the target position, and Mirach (`* bet And`, 2 arcsec from the target position, 79 points) has neither a periodogram period (not detected) nor a saved VSX period, so no run had a light-curve amplitude. The earlier nearest-star rule had found a star within 30 arcsec for 7 targets, including clusters and a galaxy (M 13, M 31, M 42, M 81, NGC 2244, M 45), which are not single stars; that rule is gone. VSX asked live for Mirach: type LB, 2.01 to 2.10 V, amplitude 0.09 mag, no period. The ranges VSX listed for IC 1396 and NGC 1893 stars had a minimum brighter than the maximum (an amplitude written without the flag) and are dropped; a minimum in a different band than the maximum (`n_min` differs from `n_max`) also gives no range. Stars saved before VSX ranges were kept carry `vsx_range_checked` false and the catalog row says "saved before VSX ranges were kept; run backfill with --refresh-vsx-ranges". Sample: 38 targets. Data split: not applicable.
- **Verdict:** Not judged.
- **Limits:** The folded amplitude is smoothed by the bins; a narrow eclipse reads low. The fold assumes a strictly periodic star. The target star is found by its catalog name, so a target whose name SIMBAD does not give to any star in the run (a common name SIMBAD stores under another id) gets nothing; that is deliberate (not measured over a guess). The VSX range is for the band VSX names (stored beside it), often from visual or old data, and is not converted to this telescope's band. The saved VSX entries are not refreshed by a run; they come from the backfill script.
- **To tune for your setup:** Change `MAXIMUM_TARGET_DISTANCE_ARCSEC` if your pointing catalog is less accurate; change the bin settings in the same file for sharper minima, and the comparison is then not with the earlier rows.
- **Regenerate with:** The procedure above; no script for the stored comparison in `astrometricslib/scripts/` (`backfill_variable_star_flags.py` saves the VSX values).
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_target_amplitude.py`, `astrometricslib/pipelines/photometry/test/post_processing/test_record_science_outcomes.py`, `astrometricslib/pipelines/shared/test/test_variable_star_catalogs.py` and `astrometricslib/scripts/test/test_backfill_variable_star_flags.py`.
- **Raw record:** None kept.

### PHO-20

**Stars not judged for variability: step-aligned changes, saturation and the frame edge (M 52)**

- **Claim:** On M 52, 12 of the 19 stars the candidate rule flagged are not listed as variable in SIMBAD, Gaia DR3 or VSX. Four of the 12 dim by 4 to 8 percent in their raw flux exactly across the frames where the field's shift jumps (frames 28 to 37), and no other star of the 390 does. The aperture sits on the star in every frame (within 0.13 px), so the dips are not an aperture-placement error. A step check, a saturation-coverage check and a frame-edge check keep these stars out of the candidates, mark them "not judged" with the reason, and keep all seven cataloged variables.
- **Settings it supports:**
  - `STEP_SHIFT_JITTER_SIGMAS` = 6 <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.STEP_SHIFT_JITTER_SIGMAS -->, `STEP_MINIMUM_SHIFT_PX` = 1 <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.STEP_MINIMUM_SHIFT_PX -->, `STEP_MINIMUM_SIGNIFICANCE` = 5 <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.STEP_MINIMUM_SIGNIFICANCE --> `STEP_MINIMUM_BLOCK_VARIANCE_FRACTION` = 0.5 <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.STEP_MINIMUM_BLOCK_VARIANCE_FRACTION --> and `STEP_FIELD_MINIMUM_SPREADS` = 5 <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.STEP_FIELD_MINIMUM_SPREADS --> (a field of fewer than 10 stars is judged on each star alone) in `astrometricslib/pipelines/photometry/processing/instrumental_artifacts.py`. Relation: confirmed by this entry, on one field.
  - `MINIMUM_UNSATURATED_FRACTION` = 0.9 <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.MINIMUM_UNSATURATED_FRACTION --> in the same file. Relation: confirmed by this entry, on one field.
  - The frame-edge distance (the outer sky radius plus one pixel plus the largest shift of the field; 13 px on the reference setup with no shift). Relation: derived from the aperture geometry, not from the data; no star of M 52 was caught by it.
- **Status:** Partly measured. One field (42 frames of 120 s, 2026-10-03); the frame shifts are not stored with the light curves, so no other target could be re-checked without re-measuring its frames. The step check is judged against the field (added 2026-11-22 after M 31 marked 399 of about 497 stars not judged, which no real field supports): a star's jump at a step has the field's median jump taken out, and what is left must be at least 5 robust spreads of the field's jumps. With this rule the four M 52 stars are still caught and no other star of M 52 is. The M 31 effect itself was not re-run, because its shifts are not stored; it needs a new analysis run of M 31.
- **Data you need:** A photometry run with at least 30 frames in which the field shifts by more than 1.5 px at a few frames (dither or re-centering), stored catalog answers ([PHO-08](#pho-08), step 1), and the frames themselves for step 3.
- **Procedure:**
  1. Run the photometry stage and list the stars flagged as variable that no catalog lists. Read each star's `notJudgedReason` in its light curve.
  2. Compute the check for one light curve from Python (internal functions, not part of the public API; may change). `values` is the star's detrended light curve, `shifts` the shift of the field at each of its points, in time order.

```python
from astrometricslib.pipelines.photometry.processing.instrumental_artifacts import (
    registration_step_threshold_px,
    step_artifact_reason,
)

shifts = [(0.0, 0.0)] * 10 + [(3.0, 0.0)] * 10  # one step of 3 px
values = [1.0, 1.01, 0.99, 1.0, 1.01, 0.99, 1.0, 1.01, 0.99, 1.0] + [
    0.93,
    0.94,
    0.92,
    0.93,
    0.94,
    0.92,
    0.93,
    0.94,
    0.92,
    0.93,
]
threshold = registration_step_threshold_px(shifts)
print(step_artifact_reason(values, shifts, threshold))
```
<!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.step_artifact_reason --> <!-- impl: astrometricslib.pipelines.photometry.processing.instrumental_artifacts.registration_step_threshold_px -->
  1. To see whether the aperture follows the star, read the frames, place the star with the frame's plate solution (`FrameMapping`), re-center it with `refine_star_centroid` and compare the result with a centroid fitted independently on the same pixels. To test a flat-field cause, divide the frames by a master flat before measuring and compare the dips. <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_mapping.FrameMapping --> <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.refine_star_centroid -->

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** For the unlisted stars flagged before the checks: how many are marked not judged, and which check marked them. For the cataloged variables flagged before the checks: that none is marked. The offset between the aperture and the star's own centroid in every frame.
- **Our result:** M 52, 2026-10-03, 42 frames of 120 s with the ZWO ASI533MM Pro. Before the checks: 19 flagged, 7 cataloged variables and 12 unlisted. Frame shifts jump by 2.0, 2.3, 3.0 and 3.8 px at frames 8, 18, 28 and 38; the typical change between frames is 0.29 px (robust spread 0.20 px). Re-measured on the frames, nine of the unlisted stars were followed in every frame to within 0.13 px of their own centroid (some fell back to the solution's position because of saturated pixels, and sat within 0.1 px of the centroid), and their flux with the aperture put on the independent centroid had the same dips (for example 7.6 percent for BSD 19-1123 either way). Dividing the frames by a master flat from the same night changed no dip by more than 0.3 percent. Enlarging the aperture radius from 4 to 8 px changed the spread between groups of frames by 1.1 percentage points at most (BSD 19-1123: 9.0 to 7.9 percent). Of 386 unsaturated stars only three dip by more than 2.5 percent in frames 28 to 37 (median change 0.18 percent). The check marks four stars as step-aligned (jumps of 8.5 to 15.9 errors, between-group variance share 0.81 to 0.91); the largest jump of a cataloged variable is 3.8 errors. The coverage check marks three stars (saturated in 17, 41 and 52 percent of frames); every cataloged variable is unsaturated. Together: 5 of the 12 unlisted stars are marked, 0 of the 7 cataloged variables, so 14 of 19 stay flagged and the share of unlisted stars among them falls from 63 to 50 percent. This count was made on the stored light curves and the measured frame shifts, not on a new run. The cause of the dips is not found: they are not an aperture or flat-field effect.
- **Verdict:** Not judged.
- **Limits:** One field. The step check cannot tell a real change that begins and ends at the steps from an artifact; chance puts that at a few in a thousand stars. The seven remaining unlisted stars (partial dips, early-frame dips, and light curves whose lag-1 autocorrelation of 0.4 to 0.8 makes the false-alarm probability overconfident) are not addressed here. The frame-edge distance caught no star. The thresholds are not set against a false-positive rate on other fields.
- **To tune for your setup:** Run it on your own dithered or re-centered nights. If a known variable is marked, raise `STEP_MINIMUM_SIGNIFICANCE`; if step-aligned stars are flagged, lower it. A mount that never steps needs no change: no step is found and no star is marked.
- **Regenerate with:** The procedure above; no script in `astrometricslib/scripts/`.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_instrumental_artifacts.py`.
- **Raw record:** None kept.

### PHO-21

**Comparison pool by signal-to-noise, with faint fluxes kept (NGC 7331, M 31, M 57, M 52)**

- **Claim:** A comparison candidate needs a median signal-to-noise of at least 50 and a flux with an error in at least 95 percent of the usable frames. The old rule asked for a positive flux in every usable frame, and the measurement clamped a flux below zero to zero, so a faint star lost to noise in one frame left the pool. With the clamp gone and the new rule, the pool and the comparison set are larger on the two faint fields (NGC 7331, M 57), equal on M 52 and four stars smaller on M 31. The ensemble's noise does not rise except by 0.015 percentage points on M 31.
- **Settings it supports:**
  - `MINIMUM_COMPARISON_SIGNAL_TO_NOISE` = 50 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.MINIMUM_COMPARISON_SIGNAL_TO_NOISE --> in `astrometricslib/pipelines/photometry/processing/comparison_ensemble.py`. Relation: derived from the noise a single star adds (1 over the signal-to-noise, 2 percent at 50) and confirmed by this entry.
  - `MINIMUM_MEASURED_FRAME_SHARE` = 0.95 <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.MINIMUM_MEASURED_FRAME_SHARE --> in the same file. Relation: confirmed by this entry (the missing shares below leave a gap above 5 percent), not tested against other values.
- **Status:** Measured. Four fields, one camera (ZWO ASI533MM Pro, gain 0.783 e per ADU, read noise 3.8 e), the real frame worker run on every frame with no write. Crowding flags were not part of the run, so the counts after "not crowded" are not shown.
- **Data you need:** The library frames of a target and its stored stars (read only).
- **Procedure:**
  1. Run the per-frame worker on every frame (`_process_single_frame_worker` with the camera's `DetectorNoise`) and keep each star's flux, error and saturation flag.
  2. Build the flux table with `build_flux_table` and choose the set with `select_comparison_set`. For the old rule, clamp each flux to zero first and use the code before this change.
  3. Read `describe_comparison_pool` for the count after each rule, and build the signal with `build_ensemble_signal` for the ensemble's fractional error.

```python
from astrometricslib.pipelines.photometry.processing.comparison_ensemble import (
    build_flux_table,
    describe_comparison_pool,
    median_signal_to_noise,
    select_comparison_set,
)

table = build_flux_table(stars)  # stars with light curves from the worker
selection = select_comparison_set(table)
print(describe_comparison_pool(table, selection))
print(median_signal_to_noise(table)[:10])
```
<!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.build_flux_table --> <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.select_comparison_set --> <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.describe_comparison_pool --> <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.median_signal_to_noise -->

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The pool (stars that pass the measured, signal-to-noise and saturation rules), the final set, the ensemble's median fractional error over the usable frames, and the members' scatter against the ensemble of the others (1.4826 times the median absolute deviation, in mmag).
- **Our result:** 2026-11-22, all frames of the camera folder.
  - NGC 7331 (135 frames, 102 usable, 914 stars): pool of stars never saturated 1 before and 7 after; set 1 before and 5 after. Only 9 of 903 measured stars reach signal-to-noise 50 (median over stars 1.0); 910 of 914 have a flux at or below zero in some usable frame. The 5 members have a median signal-to-noise of 78, an ensemble error of 0.62 percent, and a scatter against the others of 680 mmag, so the field still gives a poor ensemble: its frames differ in transparency and the 5 stars do not follow each other. The old set of 1 star had no ensemble to measure.
  - M 31 (121 frames, 88 usable, 1,022 stars): never-saturated pool 411 before and 387 after (456 reach signal-to-noise 50 before the saturation rule); set 20 before and 16 after (constancy vetting dropped 79 and 84 of 100). Ensemble error 0.113 percent before and 0.128 percent after; member scatter 8.6 and 8.5 mmag.
  - M 57 (80 frames usable, 495 stars): pool 6 before and 17 after; set 5 and 5. Ensemble error 1.14 percent before and 0.23 percent after; member scatter 755 and 213 mmag (median member signal-to-noise 11 before, 95 after).
  - M 52 (56 frames, 48 usable, 443 stars): pool 339 before and 345 after; set 20 and 20. Ensemble error 0.063 percent and the same scatter (5.1 mmag) both ways.
  - Missing shares: 11, 10, 2 and 0 stars of the four fields lack a flux in 5 percent of the usable frames.
- **Verdict:** Not judged.
- **Limits:** One camera and four fields. Crowding and the scintillation term were not part of the run (the errors are the CCD equation alone). NGC 7331 and M 57 are faint fields: their sets stay at 5 stars and the NGC 7331 members do not agree with each other, so the signal-to-noise rule makes a pool possible there but does not make the ensemble good. M 31 loses 4 members to the stricter rule while its noise is the same within 0.02 percent. The 95 percent share was not tested against other values.
- **To tune for your setup:** Run the procedure on a faint field of yours. If the pool is empty with signal-to-noise 50, check the gain (an assumed gain of 1 makes the errors too large) before lowering it; a candidate at signal-to-noise S adds 1 / S of noise to the signal.
- **Regenerate with:** The procedure above; the run used throw-away scripts that are not in the repository.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_negative_flux_and_signal_to_noise_pool.py` and `astrometricslib/pipelines/photometry/test/processing/test_half_empty_frames.py`.
- **Raw record:** None kept outside the scratch folder of the run.

### PHO-22

**Gain and read noise of the Nikon D5300 at ISO 800**

- **Claim:** In the raw 14-bit files the Nikon D5300 at ISO 800 has a gain of 0.237 electrons per ADU and a read noise of 1.70 electrons. The library holds no flat or bias frames at ISO 200, so that setting has no measured values.
- **Settings it supports:**
  - Config key `[Observatory.Camera.Nikon D5300] sensor_noise` in the configuration file: an entry for gain setting (ISO) 800, offset 0, binning 1x1 holding `gain_e_per_adu` (0.237, kind `measured`) and `read_noise_e` (1.70, kind `measured`) (`astrometricslib/astrometrics.config.example.toml` ships it). A frame at another ISO does not use them. Relation: derived from this entry. <!-- impl: astrometricslib.models.camera_profile.CameraProfile -->
- **Status:** Measured. One ISO and one signal level, so no photon transfer curve was fitted.
- **Data you need:** For your camera at one ISO: 5 or more pairs of flat frames taken back to back at one exposure, and 3 or more pairs of bias frames (the shortest exposure the camera allows), all indexed in the calibration library.
- **Procedure:**
  1. Call `measure_sensor_noise` for the camera and ISO, with the offset 0 and one flat exposure, which writes nothing.
  2. Check the gain spread across pairs, and repeat on the other flat exposure as a cross-check.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  camera = astro.observatories.configurations.query(text="D5300")[0].camera
  setting = CaptureSetting(
      camera=camera.name, gain=800, offset=0, binning=1, exposure_s=0.04, telescope="Nikkor 300mm"
  )
  result = astro.calibration.measure_sensor_noise(camera, setting)
  print(result.gain_e_per_adu, result.gain_spread_e_per_adu, result.read_noise_adu, result.read_noise_e)
  ```

  <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.measure_sensor_noise -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The gain and its spread across the flat pairs, the read noise in ADU and in electrons, and the pair counts.
- **Our result:** Run on 2026-11-25 on a copy of the configuration, without saving. The frames were cut to the central 1000 by 1000 pixels as they were read, the region the measurement uses, because loading 90 whole frames ran out of memory.

  | Quantity | 0.04 s sky flats | 0.01 s flats |
  | --- | --- | --- |
  | Flat frames, date | 52, 2022-11-26 | 33, 2022-11-13 |
  | Flat pairs | 26 | 16 |
  | Signal (ADU) | 998 | 880 |
  | Gain (e-/ADU) | 0.237 | 0.250 |
  | Spread across pairs | 0.010 | 0.059 |
  | Read noise, RMS (ADU) | 7.19 | 7.19 |
  | Read noise, MAD (ADU) | 6.29 | 6.29 |
  | Read noise (e-) | 1.70 | 1.80 |

  The read noise comes from 88 bias frames at ISO 800 (44 pairs) from the sessions of 2023-10-07 and 2024-03-18; the pair values lie between 7.11 and 7.23 ADU. The profile keeps the 0.04 s set, which has more pairs and a spread six times smaller. Per Bayer channel the 0.04 s set gives 0.242 (red and both greens) and 0.218 (blue); the read noise is 6.65 ADU in green and 7.55 to 7.69 ADU in red and blue. As a sanity check, a gain of about 1.9 e-/ADU at ISO 100, a commonly published figure for this sensor, scales to about 0.24 at ISO 800.
- **Verdict:** Not judged.
- **Limits:** One ISO and a low signal level (about 6 percent of full scale), so linearity is not shown. The channels differ by up to 10 percent in gain and 15 percent in read noise, which suggests the camera scales its channels before it writes the raw file; the stored figure averages them. ISO 200 and other settings need their own flats and bias frames.
- **To tune for your setup:** Take 10 or more flat pairs and bias pairs at each ISO you image with, and run the procedure with `save=True`.
- **Regenerate with:** The procedure above.
- **Guarded by tests:** None.
- **Raw record:** None kept outside the scratch folder of the run.

### PHO-23

**Siril's aperture photometry against ours on one M 13 session, and the faint stars' errors**

- **Claim:** With the same circle, sky ring, gain and saturation level, Siril's `seqpsf` photometry gives the same fluxes as ours to 0.14% on the bright stars and the same bright-star scatter (0.0073 against 0.0070 mag). On the faint stars Siril's scatter is about 10% lower. Our errors with the scintillation term match the bright stars' scatter, while Siril's bright stars scatter 1.7 times their errors. Our faint stars scatter about 16% more than their errors predict, a finding whose cause is open. With its default settings Siril measured a neighbor in place of 12 of the 44 stars, and it passed on wrong points with small errors. On these results the user decided that our photometry measuring stays and that Siril is not used for photometry. Since issue 230 photometry no longer plate-solves frames with Siril either; its frame maps come from the stack ([PHO-28](#pho-28)).
- **Settings it supports:**
  - Code constants `APERTURE_RADIUS_PX`, `SKY_ANNULUS_INNER_RADIUS_PX` and `SKY_ANNULUS_OUTER_RADIUS_PX` in `astrometricslib/pipelines/photometry/pre_processing/frame_photometry.py` (4 px and 7 to 12 px at this star width; design estimate [PHO-D01](#design-estimates)). Relation: sanity check only. Siril measured the same circle and ring to the same flux, which checks how they are measured, not the choice of radius. <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.APERTURE_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.measure_aperture_photometry -->
  - The scintillation term's per-session coefficient (`processing/scintillation_term.py`; its limits are design estimate [PHO-D38](#design-estimates)). Relation: sanity check only. On this session it was measured as 1.11 from 20 comparison stars and 39 frames, and it brought the bright stars' scatter over their errors from 1.53 to 1.61 down to 1.00 to 1.03. <!-- impl: astrometricslib.pipelines.photometry.processing.scintillation_term.MINIMUM_MEMBERS_FOR_COEFFICIENT -->
  - Config key `[Observatory.Camera.ZWO ASI533MM Pro] sensor_noise`, the gain of 0.783 e-/ADU and read noise of 3.8 e- of [PHO-03](#pho-03). Relation: sanity check only. The frames were taken at offset 0, and the run used the offset-10 values, as its own note says. <!-- impl: astrometricslib.models.camera_profile.CameraProfile -->
  - Code constants `SEQUENCE_BASE_TIMEOUT_SECONDS` (30 s) and `SEQUENCE_TIMEOUT_SECONDS_PER_FRAME` (10 s) in `astrometricslib/_internal/drivers/siril/astrometry/sequence_solve.py`, the time one Siril run of a group of up to 50 frames gets. Relation: sanity check only. A frame that solved took about 0.1 to 0.25 s in a group (39 frames in 3.6 s here, and in 9.9 s through the driver). A failed frame took about 5 s in the app check of [AST-23](astrometry.md#ast-23), alone; it was not timed inside a group run, and Siril's own search limit is 30 s a frame. 10 s a frame is twice the one measured time of a failed frame, so a group of 50 frames in which every frame fails finishes (530 s); a design estimate. A group that still overruns is stopped and keeps the solutions Siril had written. Photometry no longer calls this solve (issue 230), so these constants no longer set a photometry run's time; they stay in the driver. <!-- impl: astrometricslib._internal.drivers.siril.astrometry.sequence_solve.SEQUENCE_BASE_TIMEOUT_SECONDS --> <!-- impl: astrometricslib._internal.drivers.siril.astrometry.sequence_solve.SEQUENCE_TIMEOUT_SECONDS_PER_FRAME -->
- **Status:** Partly measured. One session of one target from one camera, 44 stars of which 12 are faint, and Siril ran from the study scripts, not through the app.
- **Data you need:** One session of 30 or more light frames of a rich field from one camera with a measured gain and read noise. The field needs bright unsaturated stars for a comparison ensemble, faint isolated stars, a few catalog variables with periods under a day and a few saturated stars. You also need Siril 1.4 with its local Gaia astrometry catalog.
- **Procedure:** The scripts are in the study folder, outside the repository (see **Regenerate with**). They read and write only that folder, and the frames are copies taken out of the library. Steps 1 and 5 call internal functions, not part of the public API, which may change.
  1. Run our measuring step on the copied frames inside the equipment context of the camera and optic, as the pipeline's task runner does (`run_ours.py`). This is `VariabilityAnalyzer.process` with 8 workers and then `normalize_light_curves`. A second pass runs the per-frame worker one frame at a time on one core, to record every star's aperture position and the single-core time. <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.process --> <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer.normalize_light_curves -->
  2. Plate-solve every frame with Siril, headless and offline, with a private copy of the user's Siril settings that holds `update_default_scale=false`: `link m13`, then `seqplatesolve m13 <ra>,<dec> -focal=405 -pixelsize=3.76 -force`.
  3. Choose the study stars and give each one its sky position from the reference frame's Siril solution (`select_stars.py`). Ten of our 20 comparison stars, every second one by brightness, form a common ensemble. The other ten are the bright constant stars. Twelve faint stars are spread in brightness rank from about 150 to 1,500, isolated (no star within 20 pixels), not crowded, at least 400 pixels from the cluster core and 150 pixels from the frame edge. The variables are our stars within 3 arcsec of 8 short-period catalog variables (VSX types and periods from the library). Four stars reach the clip.
  4. Run Siril's `seqpsf <sequence> -wcs=<ra>,<dec>` once for each star in one Siril session, in two modes (`run_siril_phot.py`). Matched mode first sets `setphot -inner=7 -outer=12 -aperture=4 -dyn_ratio=0 -gain=0.783 -max_val=65000`, our circle, ring, gain and saturation level. Default mode sets Siril's documented defaults: a ring of 20 to 30 pixels, a circle of 2 FWHM (`-dyn_ratio=4`), a gain of 2.3 and a pixel limit of 60,000.
  5. Compare the two (`compare.py`). Divide every star by the common ensemble (inverse-variance weighted, each ensemble star measured against the other nine) on the 37 frames our run kept, for both methods. Then take each star's flux ratio, its RMS scatter in magnitudes, its RMS over the median predicted error and the slope of each variable over the run. A Siril star whose position in the first frame lies more than 2 pixels from the requested one is counted as a neighbor and left out.
- **Acceptance criterion:** Not recorded (set after the result). The study compared the two methods side by side and set no limit in advance.
- **What to look at:** The median Siril over ours flux ratio and its frame-to-frame robust scatter (1.4826 times the median absolute deviation); a ratio near 1 with a small scatter means the two measure the same light. The RMS of each constant star's normalized light curve, in magnitudes; lower is better. That RMS over the median predicted error; near 1 means the errors describe the scatter, above 1 means they are too small. The slope of each variable, in magnitudes per hour, against its standard error.
- **Our result:** 2026-11-27. Code version: commit 1257e980 for the photometry code. Siril 1.4.5 (Flatpak), offline, with its Gaia DR3 astrometry catalog. Data: M 13, ZWO ASI 533MM Pro on the 405 mm Apertura 75Q, 39 raw luminance frames of 30 s at gain 0 and offset 0, dated 2026-05-24 and spanning 24 min. Our run found 2,000 stars and dropped 2 of the 39 frames as outliers, and the comparison uses the other 37 for both methods. Sample size: 44 stars, namely the 10-star common ensemble, 10 bright constant stars, 12 faint stars, 8 catalog variables and 4 saturated stars. Uncertainty: each number is a median over the stars of a group; no confidence interval was estimated. Data split: no value was tuned on these frames.

  **Table A.** Siril over ours flux ratio: the median over the stars of each star's median ratio, and the median of each star's frame-to-frame robust scatter.

  | Group | Matched mode | Default mode, stars found correctly |
  | --- | --- | --- |
  | Common ensemble (10) | 0.9986, scatter 0.14% | 1.0234, scatter 1.1% |
  | Bright constant stars (10) | 0.9987, scatter 0.16% | 1.025, scatter 1.1% |
  | Faint stars (12) | 0.9956, scatter 4.6% | 1.0205, scatter 2.5% |
  | Catalog variables (8) | 0.9873, scatter 3.1% | 1.016, scatter 4.7% |

  In matched mode Siril found every star within 2 pixels of its position. In default mode it locked on a neighbor 18 to 51 pixels away for 12 stars: 1 bright constant star, 8 of the 12 faint stars and 3 of the 8 variables.

  **Table B.** Constant stars against the common ensemble, 37 frames: median RMS and median RMS over the predicted error. Our errors are given with and without the scintillation term (CCD only).

  | Group | Ours | Ours, CCD only | Siril, matched | Siril, default |
  | --- | --- | --- | --- | --- |
  | Common ensemble (10) | 0.0067 mag; 1.00 | 1.53 | 0.0069 mag; 1.68 | 0.0165 mag; 5.77 |
  | Bright constant stars (10) | 0.0070 mag; 1.03 | 1.61 | 0.0073 mag; 1.75 | 0.0220 mag; 6.83 (9 stars) |
  | Faint stars (12) | 0.0843 mag; 1.16 | 1.19 | 0.0799 mag; 0.96 | 0.0443 mag; 1.31 (4 stars) |

  Star by star, the median ratio of Siril's matched RMS to ours is 1.017 for the ensemble, 1.013 for the bright stars, 0.896 for the faint stars and 0.899 for the variables. Siril's default RMS is 2.37 times ours on the ensemble and 3.64 times on the bright stars. Our pipeline's own light curves, normalized by its full 20-star ensemble, give the same picture: bright 0.0070 mag and 1.05, faint 0.0842 mag and 1.17.

  The faint-star errors. Our RMS over the predicted error on the 12 faint stars runs from 0.77 to 1.33, and 10 of the 12 lie above 1.05. Our predicted errors and Siril's are close on the same stars (for example 0.0129 and 0.0119 mag on the brightest faint star). Siril's measured scatter is lower, which points to our faint-star measurement rather than the error formula. Measuring with our code at three positions per frame left the faint scatter unchanged (0.0843, 0.0862 and 0.0836 mag; see [PHO-24](#pho-24)). The star positions therefore do not explain it. The sky estimate and the pixel handling in the circle are the parts this study did not compare.

  The variables. The slopes of all 8 agree between ours and Siril's matched mode within one standard error. The two with a clear slope: the EW variable with a period of 0.375 d changed by -0.317 ± 0.042 mag/h (ours) and -0.305 ± 0.040 mag/h (Siril), and the EW variable of 0.280 d by 0.186 ± 0.060 and 0.193 ± 0.052 mag/h. A negative slope means the star brightened. Siril's default mode gave -0.180 ± 0.068 and 0.350 ± 0.138 mag/h.

  Saturation. The four saturated stars reach 65,532 ADU in 38, 25, 21 and 1 of the 39 frames. Our run removed exactly those points, and Siril's matched mode refused the same frames ("pixel out of range"). On the frames left for the other three, the flux ratios are 1.0012, 0.9986 and 0.9969.

  Wrong points with small errors. In matched mode Siril measured one bright constant star (Star_26) 0.66 and 0.62 mag too faint in frames 022 and 027 (file numbers), with errors of 0.0053 mag and no message. It refused frames 028 and 029 ("not in area"). Its RMS on that star is 0.158 mag against our 0.0070. In default mode one variable (Star_441) is 1.05 mag too faint in frame 025 with an error of 0.066 mag. Our run has no such point on these stars.

  Run time. Our measuring step took 36.9 s for the 39 frames and 2,000 stars with 8 workers, or 1.57 ms per star and frame on one core. Siril's `seqplatesolve` took 3.6 s for the 39 frames with 12 threads. Its `seqpsf` measures one star per command: 2.45 s for the 44 stars in matched mode (0.043 s per star over the 39 frames, 1.10 ms per star and frame) and 9.0 s in default mode. At the matched rate, 2,000 stars would take about 90 s; this is a scaling of the measured rate, not a measurement. On 2026-12-05 the same per-star loop, run on the stack's whole star list of M 27 (57,776 stars), took a median of 135.6 s per frame; the batch measuring of [PHO-29](#pho-29) replaces it.

  **Decision.** The user decided on 2026-11-27, on these results, that our photometry measuring stays and that Siril is not used for photometry.
- **Verdict:** Not judged.
- **Limits:** One session of 24 min, one target, one camera and one optic, on raw frames that were not flat-fielded. Twelve faint stars are a small sample for a 16% effect: the median ratio of 1.16 rests on stars that range from 0.77 to 1.33. Siril ran from the study scripts with one star per command, so the app's own Siril driver was not tested. The comparison divides both methods by one common 10-star ensemble, not by each method's own ensemble. Two frames our run dropped are left out of both. The run time of 2,000 stars in Siril is scaled from 44 stars. What would settle the faint-star finding: compare our sky value and Siril's for each faint star and frame; add stars of known flux to copies of the frames and compare their scatter with their errors; and repeat on another session and target with 100 or more faint stars.
- **To tune for your setup:** Run the study on one session of your own camera. If your bright stars' scatter over their errors is far from 1, check the gain and read noise first ([PHO-03](#pho-03)) and then the scintillation term ([PHO-17](#pho-17)). If your faint stars also show a ratio above 1, compare the sky values before changing the error formula. If you run Siril's `seqpsf` yourself, set its ring and circle to match the stars, because its defaults locked on neighbors here.
- **Regenerate with:** The study scripts in `~/.cache/astrometrics/photometry-study/scripts/` on the observatory computer, outside the repository, in the order `run_ours.py`, the Siril plate solve of step 2, `select_stars.py`, `run_siril_phot.py matched`, `run_siril_phot.py default` and `compare.py`. `compare.py` prints `summary.json` and writes the tables. `env.sh` points the run at a copy of the library, which the folder no longer holds, so a rerun starts by making one. No script in the folder writes `timing.json`; its times were collected by hand.
- **Guarded by tests:** None.
- **Raw record:** Not in the repository. The study folder's `out/` folder on the observatory computer (`~/.cache/astrometrics/photometry-study/out/`) holds `summary.json`, `flux_ratio_per_star.csv`, `differential_rms.csv`, `variables.csv`, `light_curves_mag.json`, `timing.json`, `ours.json`, `stars.json`, `siril_matched.json`, `siril_default.json` and each Siril run's log.

### PHO-24

**Star positions from per-frame Siril plate solutions against the drift tracking (M 13)**

- **Claim:** On one M 13 session whose field drifted by up to 16 pixels, the star positions that each frame's own Siril plate solution predicts agree with those of our drift tracking to a median of 0.064 pixels. Each lies about as close to the stars' measured centers as the other. Photometry measured at either position has the same scatter as photometry at our re-centered positions. On this result the user decided that per-frame Siril plate solutions replace the drift tracking. The result shows that the two agree on this session; it does not show that the plate solutions are better. Since issue 230 (2026-12-06) a frame's map comes from the stack's registration rather than from its own Siril solution ([PHO-28](#pho-28)); this result stays as the evidence that a Siril solution places stars as well as the tracking did, and [PHO-30](#pho-30) and [PHO-31](#pho-31) compare the new maps with Siril's solutions and with the stars' own centroids.
- **Settings it supports:**
  - Code constant `MAX_CENTROID_SHIFT_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.MAX_CENTROID_SHIFT_PX --> in `astrometricslib/pipelines/photometry/pre_processing/frame_photometry.py`. Relation: sanity check only. The tracking matched the plate solutions here, and the largest move from a tracked position to the measured center was 1.50 pixels, at the 1.5 pixel limit. The drift tracking itself (`FrameAlignment`, fitted by `calculate_frame_alignment`) and its constants `ALIGNMENT_ANCHOR_REACH_PX` and the others were removed on 2026-11-28 (see [PHO-25](#pho-25)).
- **Status:** Partly measured. One session of one target with a steady field; a field that turns during the session was not tested.
- **Data you need:** One session of 30 or more frames whose field drifts across the sensor, plate-solved frame by frame, and our photometry run on the same frames. A second session whose field turns, such as the NGC 2403 night of [PHO-04](#pho-04), tests the case this one does not.
- **Procedure:** The same study folder and scripts as [PHO-23](#pho-23), after its steps 1 and 2. The steps call internal functions, not part of the public API, which may change.
  1. For every star of our run, take its position in the reference frame, turn it into a sky position with the reference frame's Siril solution, and turn that back into a position in each later frame with that frame's own solution (`compare.py`).
  2. In each frame, compare three positions of every star: that plate-solution position, our drift-tracking prediction (`FrameAlignment.predict_many`) and our re-centered position. Measurements whose re-centering fell back are left out of the comparisons with the re-centered position.
  3. Measure every study star with our aperture code (`measure_aperture_photometry`, the run's circle, ring, neighbor mask, gain and read noise) at each of the three positions with no re-centering (`forced_positions.py`). Then compute each star's RMS against the common ensemble as in [PHO-23](#pho-23) (`compare_forced.py`).
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The distance between each pair of positions, in pixels: its median, its 95th percentile and its largest value. Distances well under the star width (an FWHM of about 2.4 pixels here, as Siril measured it) mean the apertures fall on the same pixels. The median photometric RMS at each position, in magnitudes.
- **Our result:** 2026-11-27, on the session, frames and code version of [PHO-23](#pho-23): 38 frames after the reference frame. Our drift tracking moved the field by -2.5 to 2.1 pixels in x and -15.7 to 0.7 pixels in y, at most 15.9 pixels in all. Its fitted rotation stayed under 2.5e-5 rad and its scale change under 1.3e-4. Siril solved all 39 frames. Sample size: 11,400 star positions of the 300 brightest stars, and 74,784 of all stars. Uncertainty: medians and percentiles over star positions; no confidence interval was estimated.

  **Table A.** Distance between positions, in pixels: median, 95th percentile and largest.

  | Pair | 300 brightest stars | All stars |
  | --- | --- | --- |
  | Siril solution against our tracking | 0.064; 0.245; 0.53 | 0.066; 0.235; 0.555 |
  | Our tracking against the re-centered position | 0.085; 0.58; 1.50 | 0.26; 0.98; 1.50 |
  | Siril solution against the re-centered position | 0.102; 0.573; 1.54 | 0.265; 0.983; 1.79 |

  **Table B.** Median RMS against the common ensemble of photometry measured with our code at each position, 37 frames.

  | Group | Re-centered | Tracked | Siril solution |
  | --- | --- | --- | --- |
  | Bright constant stars (10) | 0.00695 mag | 0.00690 mag | 0.00697 mag |
  | Faint stars (12) | 0.0843 mag | 0.0862 mag | 0.0836 mag |
  | Catalog variables (8) | 0.0649 mag | 0.0656 mag | 0.0660 mag |

  Star by star, the median RMS over that at the re-centered position is 0.995 (tracked) and 1.003 (Siril solution) for the bright stars, and 1.007 and 0.999 for the faint stars.

  **Decision.** The user decided on 2026-11-27, on this result, that per-frame Siril plate solutions replace the drift tracking for placing the photometry's apertures. The code was changed on 2026-11-28; [PHO-25](#pho-25) checks the light curves.
- **Verdict:** Not judged.
- **Limits:** One session of 24 min with a drift of about 16 pixels, mostly along one axis, and almost no rotation or scale change. A field that turns during the session, the case the rotation fit of [PHO-04](#pho-04) was built for, was not tested. Neither was a frame that Siril cannot solve, such as a cloudy or trailed one. The positions of the plate solutions and of the tracking both start from the same reference positions, so an error in those is common to both. Siril ran from the study scripts, not through the app.
- **To tune for your setup:** Repeat the comparison on a session whose field turns and on one with poor frames before relying on either method alone. If the plate-solution positions and the tracked positions differ by more than a few tenths of a pixel, compare each with the re-centered positions of the bright stars to see which one is off.
- **Regenerate with:** The study scripts of [PHO-23](#pho-23), outside the repository: `compare.py` for Table A and `forced_positions.py`, then `compare_forced.py`, for Table B.
- **Guarded by tests:** None.
- **Raw record:** Not in the repository. The study's `out/` folder (`~/.cache/astrometrics/photometry-study/out/`) holds `positions_per_frame.csv`, `forced.json`, `forced_rms.csv`, the position summary in `summary.json`, and the per-frame Siril solutions in `siril_wcs/`.

### PHO-25

**Light curves with positions from each frame's Siril plate solution, against the earlier drift tracking (M 13 and NGC 2403)**

- **Claim:** With each frame's own Siril plate solution placing the stars, the photometry's light curves equal those of the earlier drift tracking on a steady field (M 13) and on a field that turned (NGC 2403). The median change of a star's curve is under 0.0001 mag, and 3 of 4,168 compared stars changed by more than 0.02 mag. The corner displacement of the turned field reads 1.40 px from the solutions against 1.20 px from the tracking, and both fail the 1 px limit. Issue 230 replaced the Siril-solution route that this entry compares with the stack route on 2026-12-06 ([PHO-28](#pho-28)); this entry stays as the evidence for the earlier change and for the gate values.
- **Settings it supports:**
  - `MAXIMUM_CORNER_DISPLACEMENT_PX` = 1.0 <!-- impl: astrometricslib.pipelines.photometry.post_processing.record_quality.MAXIMUM_CORNER_DISPLACEMENT_PX --> in `astrometricslib/pipelines/photometry/post_processing/record_quality.py`. Relation: sanity check only. The limit was set on the tracking's corner displacement ([PHO-04](#pho-04)); the solutions read 0.2 px larger on NGC 2403.
  - `MAX_CENTROID_SHIFT_PX` = 1.5 <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.MAX_CENTROID_SHIFT_PX --> in `astrometricslib/pipelines/photometry/pre_processing/frame_photometry.py`. Relation: sanity check only. The share of centroids refused at that limit was the same with both methods (6.9% on M 13, 8.1% on NGC 2403).
- **Status:** Partly measured. Two targets, one camera, one optic; the rotation of NGC 2403 is small (a corner moves about 1.4 px).
- **Data you need:** A library copy that holds a target with a stack whose astrometry result is current and a night of 30 or more frames; a second target whose field turns during the night (NGC 2403 of [PHO-04](#pho-04)). Siril 1.4 with its local Gaia catalog.
- **Procedure:** On copies of the library only:
  1. Make two copies of the library database. Copy the target's stack files into each copy's stacks folder and point the copy's database at them, so astrometry cannot write into the real stacks.
  2. On one copy run the code before the change (commit 62906cee), on the other the code after it: `processing.astrometry.run(target)`, save the target, then `processing.photometry.run(target)` and save the target. Photometry reads astrometry's result, so astrometry runs first.
  3. Dump every star's stored light curve from each copy's database (read-only SQL) and compare them star by star. Match the points by time stamp, divide by the star's own normalized flux, turn it into magnitudes, and take each star's median change, the RMS of the change about its median and its robust scatter before and after.
  4. Read the `registration_corner_displacement` gate of each run.
- **Acceptance criterion:** Not recorded (set after the result). The user's rule was that the light curves of a checked field are no worse than before.
- **What to look at:** The median over stars of the RMS change of a curve, in magnitudes, for all stars and for the brightest 300; the median ratio of the robust scatter after over before; the stars whose curve changed by more than 0.02 mag or by more than half their scatter; the gate's corner displacement.
- **Our result:** 2026-11-28, code version before: commit 62906cee; after: the commit that added `frame_mapping.py`. ASI 533MM Pro on the 405 mm optic. Siril 1.4.5 (Flatpak), offline.

  | Target | Stars compared | Median RMS change, all stars | Median RMS change, brightest 300 (95th percentile) | Median scatter ratio | Stars changed |
  | --- | --- | --- | --- | --- | --- |
  | M 13 (2 nights, 41 frames kept) | 1,086 | 0 mag | 0.000016 mag (0.0021 mag) | 1.00 | 2 |
  | NGC 2403 (35 frames, 30 kept) | 3,082 | 0 mag | 0.000089 mag (0.00053 mag) | 1.00 | 1 |

  The three changed stars: on M 13, a star of median flux 1,748 ADU/s changed by -0.007 mag with an RMS change of 0.025 mag (scatter 0.016 to 0.019 mag; one more point after), and one of 860 ADU/s had an RMS change of 0.055 mag with its scatter falling from 0.053 to 0.038 mag; on NGC 2403, one of 513 ADU/s changed by -0.023 mag with scatter 0.145 to 0.127 mag. The two runs measured the same number of stars (981 on M 13, 494 on NGC 2403) and kept the same number of frames (41 and 30). The re-run of the earlier code on the copy reproduced the curves stored in the copy (zero median change).

  The gate: M 13 passed in both runs, with the field offset from the first frame at most 16.2 px. NGC 2403 failed in both runs on the corner displacement: 1.40 px from the solutions and 1.20 px from the tracking (95th percentile over 29 frames); the earlier value of 1.8 px ([PHO-04](#pho-04)) was measured on other frames.

  Time: Siril solved the 39 M 13 frames of [PHO-23](#pho-23) in 9.9 s through the driver (the first frame alone, then the other 38 in one run), about 0.25 s a frame after the first. The photometry runs took 77 s and 96 s on M 13 and 105 s and 66 s on NGC 2403 (before and after), which includes other jobs sharing the computer.
- **Verdict:** Not judged.
- **Limits:** Two targets and one camera. The star list and the stars' reference positions are common to both runs. Neither run tested a frame Siril cannot solve (cloud, trails): the new code leaves such a frame out, where the tracking would have measured it at a guessed place (unit tests only). The comparison counts only stars with five or more points in both runs (1,086 of 4,279 on M 13). The corner displacement of the solutions includes any change of distortion between frames, not only the rotation and the scale. Siril ran through the app's driver, but the copy's frames were read from their real place.
- **To tune for your setup:** If `registration_corner_displacement` fails on a field that you know did not turn, check the solutions' distortion terms between frames before raising `MAXIMUM_CORNER_DISPLACEMENT_PX`. If many frames have no solution, look at Siril's log lines for the reason (focal length, the start position or the catalog).
- **Regenerate with:** The scripts in `~/.cache/astrometrics/photometry-study/siril_positions_build/` on the observatory computer, outside the repository: `prepare_stack.py`, `chain.sh` (with `run_photometry.py`), `dump_curves.py` and `compare_curves.py`.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/pre_processing/test_frame_mapping.py` (a known shift, rotation and scale change, and a field that turns), `astrometricslib/pipelines/photometry/test/processing/test_variability_analyzer_timestamps.py` (a frame with no solution is left out), and `astrometricslib/_internal/drivers/siril/test/test_siril_sequence_solve.py`.
- **Raw record:** Not in the repository. The study's `siril_positions_build/` folder holds the two copies' light curves (`baseline_*_curves.json`, `new_*_curves.json`), the comparisons (`cmp_*.json`) and the runs' result files.

### PHO-26

**Frame outliers on a night with a slow drift out of focus (M 31, M 13 and NGC 2403)**

- **Claim:** A slow drift out of focus lowers the ensemble level of the frames, and the whole-night clip then rejects the drifting frames although nothing is wrong with them. On M 31 it rejected 47 of 120 frames. Judging each frame also against a straight line fitted to its 31 neighbors in time keeps those frames, rejects only 4, leaves every measured light curve unchanged, and rejects the dips of one and three frames that the whole-night clip rejects. A circle that grows with each frame's star width was tried too: it flattens the frames' zero point but makes the light curves of NGC 2403 worse, so it was not built.
- **Settings it supports:**
  - Code constant `OUTLIER_TREND_WINDOW_FRAMES` = 31 <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.OUTLIER_TREND_WINDOW_FRAMES --> in `astrometricslib/pipelines/photometry/processing/variability_analyzer.py` (changing it means editing the code). Relation: derived from this entry. The drift on M 31 was monotonic and ran over about 50 frames, and a window of 31 follows it. A window of 15 frames also kept the frames but rejected the reference frame and two others as edge effects. A change that is faster than about half the window is a dip.
  - The choice to keep the 3σ clip of the whole night and add the neighbor test with "and". Relation: derived from this entry. The new rule never rejects a frame that the old rule keeps.
- **Status:** Partly measured. One night with a drift (M 31), two nights without one (M 13, NGC 2403), one camera and one optic. The dips were injected into measured levels, not into frames.
- **Data you need:** A library copy that holds a target with 100 or more frames whose star width grows over the night (a drift out of focus), and the two targets of [PHO-25](#pho-25). Siril 1.4 with its local Gaia catalog.
- **Procedure:** On copies of the library only:
  1. Run `processing.photometry.run(target)` with the code before the change (commit 3c839df0) and keep the job's rejected frames. Dump every star's stored light curve with read-only SQL (`dump_curves.py` of [PHO-25](#pho-25)).
  2. Record every frame's ensemble level at the start of `_reject_outlier_frames` (a temporary line that writes `factors_list` to a file) and test the rules on these levels (`rules2.py`). Add a dip of 1, 3, 8 and 14 frames at 60% of the night, 9% down (0.1 mag), and count the frames each rule rejects.
  3. Run the photometry again with the new code. Compare the curves of the stars that both runs measured, on the frames both kept: the median over stars of each star's RMS in magnitudes (`cmp_scatter.py`, `cmp3.py`).
  4. For the circle that follows the star width (the design that was not built): measure every frame's star width with `measure_fwhm_from_data`, scale the circle and ring by the width over the median width (limits 0.75 and 1.5), run the photometry, and compare as in step 3 (the patch is saved as `design_a_full.diff`).
- **Acceptance criterion:** The user's rule, as in [PHO-25](#pho-25): the light curves of M 13 and NGC 2403 are no worse than before. Cloud rejection is not weaker than before.
- **What to look at:** The frames kept. The median RMS of the curves of the stars measured in both runs, over the frames both kept, in magnitudes. The step of the frames' catalog zero point across the refocus (mean of frames 53 to 60 minus frames 45 to 52). The dips that each rule rejects.
- **Our result:** 2026-11-28, ASI 533MM Pro on the 405 mm optic, Siril 1.4.5. M 31 night of 2026-11-05: 120 frames of 60 s; the star width (`measure_fwhm_from_data`) grew from 1.8 to 2.5 px in 50 frames, and an autofocus before frame 53 brought it back to 1.9 to 2.1 px. Sample size: 451 stars measured in both runs on 73 frames. Uncertainty: medians over stars; no interval was estimated.

  **Table A.** M 31 under each design.

  | Design | Frames kept | Median RMS, same stars and 73 frames | Median RMS, all stars of the run | Zero-point step at the refocus |
  | --- | --- | --- | --- | --- |
  | Before: whole-night clip, fixed circle | 73 (47 rejected) | 0.0100 mag | 0.0100 mag | +0.064 mag |
  | Neighbor test, as built (line of 31 frames) | 116 (4 rejected: 004, 049, 051, 052) | 0.0100 mag | 0.0117 mag | +0.064 mag |
  | Running median of 15 frames alone | 117 (3 rejected: the reference frame, 002, 114) | not measured | 0.0114 mag | +0.064 mag |
  | Circle follows the star width | 120 | 0.0100 mag (ratio 0.996) | 0.0108 mag | +0.016 mag |
  | Circle follows the width, and running median | 118 | not measured | 0.0115 mag | +0.013 mag |

  The curves of the frames that both runs kept are the same to four decimals under the neighbor test, because it changes no measurement. The circle that follows the width flattens the zero point, but the light curves of the same stars on the same frames do not scatter less. On the same 73 frames a circle of 0.9, 1.0 and 1.1 times the default gave a median RMS of 0.0094, 0.0100 and 0.0110 mag on M 31 with the earlier rule, so the scatter follows the circle's radius.

  **Table B.** The neighbor test on the two other targets, against the stored run with the Siril positions ([PHO-25](#pho-25)).

  | Target | Frames kept before; after | Frames rejected before; after | Curves of stars measured in both runs |
  | --- | --- | --- | --- |
  | M 13 (43 frames) | 41; 41 | 008, 010 and 036; the same | Identical |
  | NGC 2403 (30 frames) | 30; 30 | none; none | Identical |

  **Table C.** The circle that follows the width on the same two targets, with the changed stars only (485 and 438 stars).

  | Target | Median RMS before; after, brightest 300 | Ratio |
  | --- | --- | --- |
  | M 13 | 0.0146; 0.0153 mag | 1.05 |
  | NGC 2403 | 0.0972; 0.1132 mag | 1.16 |

  On NGC 2403 the star width grew from 2.2 to 3.2 px over the night, the circle with it, and the run chose 17 comparison stars instead of 20. Limiting the scale to 0.9 to 1.1 gave a ratio of 1.06; smoothing the widths did not help. On M 13 the two frames the old rule rejected were kept, since they were outliers of the width.

  **Dips.** A dip of 9% (0.1 mag) in the level of 1, 3, 8 and 14 frames, put at 60% of the night into the measured levels of the three targets. Frames caught of those injected, whole-night clip (before) and with the neighbor test (after): M 31 1 of 1, 3 of 3, 0 of 8, 0 of 14 for both; M 13 1 of 1, 3 of 3, 8 of 8, 0 of 14 for both; NGC 2403 none for both. On M 31 the clip rejected 41 other frames beside a dip of one frame; the new rule 2. Injected into the frames themselves (frames 90 to 92 of M 31 dimmed to 91.2%, run with the circle that follows the width): the three frames were rejected and 117 kept.
- **Verdict:** Not judged.
- **Limits:** One night with a drift. The dips were injected into the levels and, for one design, into three frames of M 31; no real cloud was tested, since none of the three nights has a recorded one. The rule is no better than the old one on a dip of 8 or more frames on M 31, whose broad spread of levels hides it. A dip that lasts more than about 15 frames is read as a trend by the neighbor test, and only the whole-night clip can reject it. Frames 49, 51 and 52 of M 31, just before the refocus, are rejected because the line cannot follow the step. The zero point still steps by 0.064 mag at the refocus, because the circle is unchanged: the light that leaves the circle is lost to every star alike, which differential photometry removes, so the light curves are not affected. The circle that follows the width was measured with one camera and with fixed limits.
- **To tune for your setup:** If a real cloud lasting 10 to 20 frames is kept, lower `OUTLIER_TREND_WINDOW_FRAMES`. If a smooth drift still loses frames, raise it. Check on a night of your own with a known drift and a known cloud.
- **Regenerate with:** The scripts in `~/.cache/astrometrics/photometry-study/focus_drift/` on the observatory computer, outside the repository: `variants.sh` and `v4.sh` (runs), `lv.sh` (levels), `rules2.py` (rules on levels), `cmp_scatter.py` and `cmp3.py` (curves), and `metrics.py` (zero points).
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/processing/test_outlier_frame_trend.py` (a slow drift keeps every frame, a sudden dip is rejected, a constant level is judged as before).
- **Raw record:** Not in the repository. The study's `focus_drift/` folder holds the stored curves (`curves_*.json`), the level files (`levels_*.json`), the run results (`out_*/`) and the metric files (`metrics_*.txt`).

### PHO-27

**The faintest light curve that is saved: a light-curve signal-to-noise of 250 (M 27 and M 13)**

- **Claim:** A run measures every star of the stack's star list (57,776 on M 27) but saves a light curve only when its light-curve signal-to-noise reaches 250 in at least one exposure group. The signal-to-noise is the median over the group's frames of a star's flux over its flux error, times the square root of the number of frames that gave a usable point. Sinusoids of 0.1 mag from peak to peak, planted in the real light curves, were recovered by the cycle search (at its own false-alarm limit) half of the time at a signal-to-noise of 251 on M 27 (95% range 235 to 267) and 259 on the held-out M 13 (233 to 289). At 0.05 mag the half-way point was 611 and 600. The floor keeps 1,693 of the 57,776 stars of the M 27 list and 384 of the 6,130 stars of M 13.
- **Settings it supports:**
  - `MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE` = 250 <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE --> in `astrometricslib/pipelines/photometry/processing/variability_analyzer.py`. Relation: derived from this entry. It is the half-way point of a 0.1 mag variable, rounded, as the user approved on 2026-12-05.
- **Status:** Measured. Two targets, one camera and one optic, sinusoids only (no dips), planted in the light curves of the study run and not in frames. The signal-to-noise and the recovery were measured on curves normalized with a stand-in for the pipeline's comparison ensemble (the study's `normalize` step), because the stored curves of the full star list did not exist yet. The floor will be rechecked on the stored curves of M 27 and M 13 after a real run of the new route.
- **Data you need:** A library copy that holds M 27 (three exposure groups, 54 frames) and M 13 (39 frames) with stacks whose astrometry is current, and the measured light curves of every star of the stack's list.
- **Procedure:** On copies of the library only:
  1. Measure every star of the stack's list in every frame, and keep each star's flux and flux error per frame.
  2. For each exposure group of 9 frames or more, divide each frame by the group's comparison ensemble, and compute each star's light-curve signal-to-noise as above.
  3. Plant sinusoids of 0.05 and 0.1 mag peak to peak, with random phases and periods of 1.5 to 4 cycles over the group, into stars of every signal-to-noise bin. Run the library's Lomb-Scargle cycle search at its own false-alarm limit. Count a star as recovered when its verdict is "detected".
  4. Fit a logistic curve of recovery against the logarithm of the signal-to-noise on M 27 (tuning) and on M 13 (held out), with a bootstrap interval, and read the half-way point. Run the same search on the untouched curves for the false alarms.
- **Acceptance criterion:** The user's rule, 2026-12-05: the floor is where a variable of 0.1 mag is recovered half of the time, and the held-out target agrees with the tuned one.
- **What to look at:** The signal-to-noise at which the recovery of 0.1 mag and of 0.05 mag reaches one half, for M 27 and M 13, with their 95% ranges; the stars and the rows each floor keeps; the false alarms on the untouched curves.
- **Our result:** 2026-12-05, ASI 533MM Pro on the 405 mm optic. M 27 (tuning): 5,505 sinusoids planted in stars with detections, 46 false alarms in 5,505 untouched curves; half-way point 251 at 0.1 mag, 611 at 0.05 mag. M 13 (held out): 2,340 sinusoids, 13 false alarms; half-way point 259 at 0.1 mag, 600 at 0.05 mag. Stars kept at a floor of 250: 827, 1,458 and 1,342 in the three M 27 exposure groups (1,693 stars in all of the 57,776 on the list) and 384 of 6,130 on M 13. When "possible" counts as a recovery too, the half-way point of 0.1 mag falls to 132 on M 27 and 146 on M 13, with 228 of 5,505 and 85 of 2,340 false alarms.
- **Verdict:** Pass. The two targets agree to 3% on the 0.1 mag half-way point.
- **Limits:** Two targets, one camera and optic. The sinusoids are planted in measured light curves, which keeps the real noise but not a real variable's shape; dips and eruptions are not tried. A group of 9 frames or fewer cannot be judged by the period search (`MINIMUM_POINTS_FOR_PERIOD_SEARCH`), so a star that reaches the floor only in such a group is saved but gets no search. The curves of the study were normalized by a stand-in for the comparison ensemble, not by the pipeline's own ensemble, so the recovery on the stored curves may differ; the recheck on those curves is open. The signal-to-noise uses the raw flux errors of the frames, not the errors after the comparison ensemble. At 0.05 mag no floor recovers half of the stars short of about 600, so a variable that faint is found only among the brightest stars.
- **To tune for your setup:** Plant sinusoids of the size you want to find into your own light curves and read the half-way point as above. A different camera, exposure or frame count moves it. Lower the floor to save more stars; the cost is more light curves in the catalog that cannot show a variable.
- **Regenerate with:** The study's scripts (`prep.py`, `inject.py`, `ls_inject.py`, `ls_analyze.py` and `counts.py`) in the working folder `snr_floor/` of the 2026-12-05 session, outside the repository. No script of this study is in the repository yet.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/test_measure_sessions.py` (the signal-to-noise follows its definition, and the best exposure group counts) and `astrometricslib/pipelines/test/test_pipeline_tasks.py` (a faint star is measured and counted but not saved, and a rerun replaces the earlier light curves).
- **Raw record:** Not in the repository. The study's `snr_floor/` folder holds the per-group signal-to-noise (`snr_*.npy`), the planted-signal records (`ls_records*.json`, `injection_records.json`) and the analyses (`ls_analysis*.txt`, `counts.txt`).

### PHO-28

**Light curves from the stack's star list and frame maps, against per-session identification and per-frame Siril solutions (M 27 and M 13)**

- **Claim:** A run that takes its stars and their names from the stack's astrometry (the stack's matched stars, plus the Gaia stars outside its trimmed area) and places each star through a sky map made from the stack's registration gives the same per-frame fluxes as the earlier route, within each point's error. The earlier route found and named stars again in every session and plate-solved every frame with Siril. The new route also ties sessions through about 50,000 shared stars on M 27 (the earlier route shared 428, 0 and 0 in its three pairs of sessions), and it fixes the names of the M 27 session of 2026-10-02, which the earlier route misnamed.
- **Settings it supports:** No tuned value. The run's star list, frame maps and centroid choice are design estimates ([PHO-D40](#design-estimates)), the faintest saved curve is [PHO-27](#pho-27), and the star-match fit is [PHO-30](#pho-30).
- **Status:** Partly measured. Two targets, one camera and one optic, measured with study scripts that follow the new route and measure with the per-star loop. The shipped code was compared with the earlier route on 2026-12-06 (below).
- **Data you need:** A library copy that holds M 27 (three sessions, 54 frames) and M 13 (two sessions), each with a stack whose astrometry is current and whose identification file is saved, and the Gaia tiles under the frames in the local cache. The earlier route's per-frame fluxes come from the code before issue 230 (commit e76365a1).
- **Procedure:** On copies of the library only. Siril's settings follow `XDG_DATA_HOME`, so set it to a folder of the copy, and keep any copy that Siril reads out of `/tmp` (the Flatpak build cannot see it).
  1. Run the earlier route on each target and keep every star's per-frame raw flux and flux error (before normalization), with each session's frames.
  2. Run the new route (`processing.photometry.run(target, stack)`) on the same frames and keep the same numbers.
  3. For every star and frame that both routes measured, take |Δ|/σ = |F(new) − F(old)| / σ(old). Leave out each session's reference frame, where the earlier route placed stars from detections. Report the median, the 95th and 99th percentiles, the share within 1σ and the same numbers for the shape of each curve (each divided by its median).
  4. List every point with |Δ|/σ above 1 by session and frame, and explain each one.
  5. Count the stars that two sessions share. Check the session of 2026-10-02 on its own: its stars' names against the stack's identification (the earlier route's positions in that session are wrong, so a comparison by flux does not apply).
  6. Time the run on M 27 against the earlier 471 s.
- **Acceptance criterion:** On the stars both routes measure, the median |Δ|/σ is at most 0.05 and the 99th percentile at most 0.5, and every point beyond 1σ is explained. The M 27 session of 2026-10-02, which the earlier route misnamed, is reported on its own: it passes when its names agree with the stack's identification. An M 27 run takes under 90 s. A raw frame's file hash is the same before and after the run.
- **What to look at:** The median, 95th and 99th percentile of |Δ|/σ, the share of points within 1σ, and the unexplained points by frame. The number of stars shared by each pair of sessions. The names of the 2026-10-02 session. The run time of each step.
- **Our result:** 2026-12-05, study scripts on a library copy, ASI 533MM Pro on the 405 mm optic; the shipped code is not yet compared. The study took the stack's matched stars (34,647 on M 27, 5,674 on M 13), added the Gaia stars on a frame but outside the stack's area (23,129 on M 27, 456 on M 13), and placed them through the composed frame maps, with the star-match fit for the frames that have no transform ([PHO-30](#pho-30)).

  | Target | Points compared | Median difference (σ) | 95th percentile (σ) | Within 1σ | Shape, 95th percentile (σ) |
  | --- | --- | --- | --- | --- | --- |
  | M 27 (3 sessions, 923 stars) | 18,302 | 0.0 | 0.051 | 98.3% | 0.109 |
  | M 13 (2 sessions, 952 stars) | 19,852 | 0.0 | 0.063 | 97.9% | 0.117 |

  The 99th percentile was not computed in the study. Shared stars: M 27, 49,957, 49,916 and 50,422 for the three pairs of sessions (the earlier route 428, 0 and 0); M 13, 5,071 (the earlier route 398). Setup took about 19 s on M 27, against 265 s for the earlier route's per-session identification (236 s) and Siril solves (29 s). The 2026-10-02 session of M 27: 234 of the earlier route's 493 stars had position-only names and the rest were named after stars 15 arcsec away, because its reference frame (075) lies outside the stack's registration; only 8 of its 493 stars are in the stack's list by name. Matched by position instead (359 stars within 1.5 px on the reference frame), its points differ from the earlier route's by a 95th percentile of 4.6σ, and one frame, 092 (shifted 195 px from the stack), by 59σ; the other frames of that session by 0.8 to 1.9σ. The first two sessions differ by 0.016σ and 0.032σ (95th percentile). The differences of the 2026-10-02 session are not yet explained beyond the earlier route's wrong positions.

  Shipped-code check, 2026-12-06 (the earlier route's per-frame raw fluxes from commit e76365a1, the new route's from the shipped code, both on a library copy; the earlier route's reference frames left out, stars matched by position within 1.5 px):

  | Target | Points compared | Median (σ) | 95th percentile (σ) | 99th percentile (σ) | Within 1σ |
  | --- | --- | --- | --- | --- | --- |
  | M 27 (3 sessions, 1,350 stars) | 22,455 | 0.000004 | 0.41 | 9.0 | 96.6% |
  | M 13 (2 sessions, 952 stars) | 19,852 | 0.000001 | 0.48 | 2.9 | 96.4% |

  The M 27 99th percentile was 33σ before the frame-wide centroid check ([PHO-D40](#design-estimates)); 173 of the worst 224 points are frame 092 of 2026-10-02, whose stars appear twice about 5 px apart (a jolt in the exposure). The earlier route measured its main images (0.72 of its neighbors' flux); the new route's box centroid fell between the two images, 1.1 px from the map, at the 1.5 px limit, so 83% of the stars were re-centered and 17% were not (0.83 of the flux). The frame is now measured at the map's positions (median ratio to the earlier route 1.03) and the run rejects it as a global frame outlier either way. The 1,114 saturated points are flagged in both routes (no point flagged in only one); 19 differ by more than 5% and are removed before any analysis. On M 13 the worst points belong to a few bright stars in the cluster core whose own centroid lies about 1.45 px from the Gaia position, at the 1.5 px limit, so re-centering was accepted in some frames and refused in others (flux 1.0 against 0.86 of the earlier route's); 41 of 1,207 stars that were to be re-centered flipped this way on M 13 and 603 of 8,149 on M 27 in one session, and their flux scatter was 1.6 to 2.1 times that of the stars that never flip. The decision is now made once per star for the whole run (the first session whose reference frame measures it), and the star's own centroid, as a sky position, starts every frame of every session ([PHO-D40](#design-estimates)). The stars that still flip fall to 12 of 41 (M 13) and 297 of 603 (M 27, one session) (the rest are refused at a frame's edge, at a saturated pixel or by a neighbor), and the median flux scatter of the stars that flipped falls from 0.080 to 0.067 (M 13) and from 0.109 to 0.095 (M 27, one session; 0.133 to 0.122 in the third). The 95th percentile of the comparison with the earlier route is higher than in the study, because a re-centered star is now measured on the same centroid in every frame while the earlier route re-centered it from its own start in each frame.

  Run time, 2026-12-06, on a library copy with a GTX 1650, 12 cores and the user's desktop running: the earlier route took 471 s on M 27. The shipped code took 141 s with the card. A speed pass that kept every stored star, per-point value, candidate and frame map the same brought M 27 to 90 to 95 s over five runs (median about 92 s) with the card and 135 s without it, and M 13 to 92 s. The pass paused Python's cycle collector during the run (it took 15 s), mapped the frames in a pool of worker processes (17.6 s to 9 s), tested only the possible outside stars against each frame (7.7 s to 2.8 s), read the catalog tiles' row identities as columns (5 s to 1.7 s), computed the variability indices, the light-curve statistics and the frame normalization with array operations, and searched the stars for periods on threads (9.8 s to 5.4 s on M 27). What is left on M 27 is the card's own work (about 25 s of the 54 frames), the star-match frames and the pool's start (9 s), the three seedings and reference frames (about 15 s) and the merge (6.5 s). On M 13 the period search of one star's repeated shuffles takes 73 s of the 92 s.

  A check of the shipped code's frame maps on 2026-12-06 is in [PHO-31](#pho-31); it found that two M 27 frames (032 and 034) got no map with the neighbor list as the star source; the star-match step was then changed ([PHO-30](#pho-30)) and fits them.
  Rerun, 2026-12-06, after the between-night changes ([PHO-D18](#design-estimates)), which do not touch the measuring: the comparison above is unchanged (M 27 22,455 points, median 0.000004σ, 95th percentile 0.41σ, 99th percentile 9.0σ, 96.6% within 1σ; M 13 19,852 points, 0.000001σ, 0.48σ, 2.9σ, 96.4%). The M 27 run took 92.1 s and 92.3 s (the second with the frame capture on) with the card, on the user's desktop (load average about 3.7, so not a quiet machine): sky maps 9.2 s, star list outside stars 2.8 s, seeding 3.5 s, frame measuring 19.1 s (of 33.2 s for the three sessions' measuring step, 48.0 s with the star list, maps and catalogs), normalizing and flagging the three sessions 14.0 s, the tie 1.1 s, the merge 6.4 s, recording the stars 1.6 s and the period search 12.8 s. M 13 took 32 s. M 57 (held-out target of [PHO-D18](#design-estimates), 66 frames, two sessions) took 65.5 s, and its astrometry run 461 s. Candidate counts of the shipped code against the earlier route: M 27 270 variable and 2,125 long-term candidates among the 53,779 listed stars (the earlier route 7 and 13 of its 994 measured stars; 478 stars matched across sessions); M 13 33 variable and no long-term candidate (one usable night); M 57 53 and 676 (no earlier route run). The new route lists 46,607 stars on M 27 that it measures against 994; the counts are not like for like.
- **Verdict:** Fail on the 99th-percentile limit on M 27 (9.7σ against 0.5σ), which frame 092 and the stars whose re-centering flips explain; M 13 also exceeds the 99th-percentile limit (1.9σ). The median limit is met on both targets. The decision on stars whose own centroid lies at the 1.5 px limit is open.
- **Limits:** Observation, not explained and not acted on: on M 27, frames 031 to 034 (2026-09-23, header `EXPTIME` 120 s, among 30 s frames) read 0.85 mag fainter per second than the 30 s frames of the same night, while the 120 s frames of 2026-10-02 read the same per second as the 30 s ones (+0.007 mag). Each frame is normalized by its own comparison stars, so the light curves do not show it. Two targets, one camera and optic. The study measured with the per-star loop and its own frame-by-frame bookkeeping, not the shipped code. The comparison covers only stars that the earlier route also measured (about 500 per session), which are the brightest ones; the new route's faint stars have no earlier measurement. The earlier route's reference frames are left out. The stack's trimmed area, not the frames' own edges, bounds the matched stars, so the Gaia stars outside it rest on the frame maps alone.
- **To tune for your setup:** If your stacks are mostly of one exposure group, the registration record has fewer group alignments to compose, and the frame maps are easier. If many frames have no transform in the registration record, read [PHO-30](#pho-30) before relying on the star-match fit.
- **Regenerate with:** The study scripts in `~/.cache/astrometrics/photstudy/` on the observatory computer, outside the repository: `baseline_run.py` (the earlier route), `study1_stack_list.py` (the new route and the comparison) and `study1_pixel_match.py` (the comparison by position). Their numbers are in `out/study1_*.json`. No script in the repository repeats the check on the shipped code.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/pre_processing/test_stack_star_list.py` (the list, the outside stars, proper motion, blended stars), `astrometricslib/pipelines/photometry/test/pre_processing/test_stack_frame_maps.py` (composed and star-matched maps), `astrometricslib/pipelines/photometry/test/test_measure_sessions.py` (one pool, one list for all sessions, a raw frame is not changed) and `astrometricslib/pipelines/test/test_pipeline_tasks.py` (the skips for a stack with no current astrometry, and a rerun replaces the light curves).
- **Raw record:** Not in the repository. The study's `out/` folder (`~/.cache/astrometrics/photstudy/out/`) holds `study1_M_27.json`, `study1_M_13.json`, `study1_M_27_pixel_match.json`, their per-frame fluxes (`study1_*_fluxes.npz`) and the earlier route's (`baseline_*.pkl`).

### PHO-29

**Measuring all the stars of a frame at once gives the per-star loop's numbers (CPU and GPU)**

- **Claim:** `measure_frame_batch` measures every star of a frame in one pass over arrays and gives the same numbers as the per-star loop (`refine_star_centroid` and `measure_aperture_photometry`): the largest relative difference of any field is about 1e-14 on a simulated scene, with neighbors, saturated stars and stars at the frame edge. The graphics-card version, with 32-bit pixels, differs from the CPU batch by at most 8e-6 of a flux error. On the prototypes, the CPU batch was about 6 times faster than the loop and the card about 30 times faster than the CPU batch.
- **Settings it supports:** No tuned value. The memory budget of one batch is [PHO-D41](#design-estimates).
- **Status:** Partly measured. A simulated scene of 158 stars, and timings on one machine; no real frame has been through both paths yet.
- **Data you need:** For the identity: none from the sky. For the real-frame check: one raw frame of a rich field, its detected stars, and a machine with an NVIDIA card for the card's check.
- **Procedure:**
  1. Build the test scene (`build_scene` in the test file of the batch), run the per-star loop and `measure_frame_batch` on it, and take, for each field, the largest of |a − b| / max(|b|, 1).
  2. With a card and CuPy installed, run the card's kernel on the same scene with the pixels as 32-bit floats, and divide the flux difference from the CPU batch by the flux error.
  3. On a real frame of a library copy, repeat both steps for every star of its stack's star list, and time the loop, the CPU batch and the card on one core.
- **Acceptance criterion:** The CPU batch equals the loop to a relative 1e-10 in every field. The card's flux is within 0.01 of a flux error of the CPU batch for every star. Without a usable card, or when the card fails, the CPU batch answers and the run says so once.
- **What to look at:** The largest relative difference of each field (position, flux, flux error, peak, saturation, crowding, masked sky share). The largest flux difference in flux errors for the card. The time per frame of each path.
- **Our result:** 2026-12-06, on the test scene (158 stars, with close pairs, saturated stars and stars too near the edge to measure), this code version. The CPU batch against the loop, with and without the neighbor list: flux 1.0e-14, flux error 4.5e-16, position 1.4e-16, nearest-neighbor distance 2.0e-16, and exactly 0 for the peak, the saturation flag, the nearest-neighbor flux ratio, the masked sky share, the crowding flag and the centroid flag. The card (GTX 1650, CuPy 14.2) against the CPU batch: largest flux difference 6.3e-6 to 7.4e-6 flux errors on three scenes with neighbors (the 99th percentile 5.9e-6 to 6.3e-6), and 8.5e-6 (99th percentile 6.8e-6) on a 35,000-star synthetic frame of 3008 by 3008 pixels; the sky level differs by at most 1.4e-7 ADU per pixel (7e-6 flux errors over the circle) and the flux error by at most 1.2e-8 ADU; the saturation, crowding, measured and re-centered flags are identical. The ring's sort and its deviations run in 32 bits since 2026-12-06; the kernel time on the 35,000-star frame fell from 0.52 s to 0.39 to 0.41 s. Timings from the study prototypes (5,846 stars of one frame, one machine): the loop 5 s, the vectorized CPU path 0.8 s, the card 24 ms. The real-frame check has not been run.
- **Verdict:** Pass on the simulated scene. Not judged on real frames.
- **Limits:** One simulated scene and one card. The aperture sum uses the exact pixel overlap computed in 64 bits and not `sep.sum_circle`, whose sums differ from the loop's by about 2e-9 relative, up to 1e-8, on a noise frame (as the batch module's description records). The timings come from the prototypes and one machine, not the shipped code. A card with less shared memory than a window needs is refused and the CPU answers.
- **To tune for your setup:** If a run on your machine fails over to the CPU, read the one warning the run logs; a card whose shared memory is too small for the aperture and ring, or a CuPy that cannot compile the kernel, is the usual cause. The memory budget (PHO-D41) trades chunk size against the number of workers.
- **Regenerate with:** `.venv/bin/pytest astrometricslib/pipelines/photometry/test/pre_processing/test_batch_aperture_photometry.py astrometricslib/pipelines/photometry/test/pre_processing/test_gpu_aperture_photometry.py` checks the bounds above; the largest differences are printed by calling `max_relative_difference` of the first test file on the scene's two results. The timings were taken by the study scripts `~/.cache/astrometrics/gpubench/fused_cupy.py` and `~/.cache/astrometrics/photstudy/study3_sep.py`, outside the repository.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/pre_processing/test_batch_aperture_photometry.py` (identity to 1e-10, with chunks of a few stars, with other radii, no refinement, empty lists) and `astrometricslib/pipelines/photometry/test/pre_processing/test_gpu_aperture_photometry.py` (within 0.01 flux errors; the fallback when CuPy fails or is missing; the probe is false with no device), `astrometricslib/_internal/drivers/test/test_gpu_import_enforcement.py` (only the probe and the kernel import CuPy).
- **Raw record:** None kept. The numbers above were printed by a one-off script on 2026-12-06.

### PHO-30

**Fitting a frame to the stack by matching stars, against Siril's solutions and the registration record (M 27)**

- **Claim:** For a frame with no transform in the stack's registration record, matching its detected stars with the stack's star list gives an affine map from the frame to the stack that places 220 test stars within 0.07 to 0.36 px (median) of Siril's own solution of the frame, in under one second (about two seconds in the shipped path, which includes finding the stars). On the six frames that do have a transform it agrees with the composed map to 0.03 to 0.19 px. A wrong lock is refused. The study frames' good fits had 101 to 307 matched stars, a fit RMS of 0.14 to 0.31 px, a scale within 4.8e-4 of one, a shear under 5.1e-5 and 14 or more matches in each quadrant; the limits sit outside those and the wrong locks the study met.
- **Settings it supports:**
  - `MINIMUM_MATCHED_STARS` = 40 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.MINIMUM_MATCHED_STARS -->, `MAXIMUM_FIT_RMS_PX` = 0.5 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.MAXIMUM_FIT_RMS_PX -->, `MAXIMUM_SCALE_ERROR` = 0.001 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.MAXIMUM_SCALE_ERROR -->, `MAXIMUM_SHEAR` = 0.001 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.MAXIMUM_SHEAR --> in `astrometricslib/pipelines/shared/frame_star_match.py`: the four limits a fit must meet. Relation: derived from this entry.
  - `MINIMUM_MATCHES_PER_QUADRANT` = 5 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.MINIMUM_MATCHES_PER_QUADRANT --> and `MINIMUM_COVERED_QUADRANTS` = 3 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.MINIMUM_COVERED_QUADRANTS -->: matches must cover at least three of the frame's four quadrants. Relation: derived from this entry.
  - `FINAL_PAIRING_RADIUS_PX` = 2 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.FINAL_PAIRING_RADIUS_PX -->, `CANDIDATE_PAIRING_RADIUS_PX` = 40 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.CANDIDATE_PAIRING_RADIUS_PX -->, `RANSAC_RESIDUAL_THRESHOLD_PX` = 1 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.RANSAC_RESIDUAL_THRESHOLD_PX --> and `RANSAC_MAXIMUM_TRIALS` = 2000 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.RANSAC_MAXIMUM_TRIALS -->: how stars are paired. Relation: derived from this entry.
  - `VOTE_FRAME_STAR_COUNT` = 400 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.VOTE_FRAME_STAR_COUNT -->, `VOTE_STACK_STAR_COUNT` = 1500 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.VOTE_STACK_STAR_COUNT -->, `VOTE_BIN_WIDTH_PX` = 24 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.VOTE_BIN_WIDTH_PX -->, `VOTE_ANGLE_RANGE_DEG` = 6 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.VOTE_ANGLE_RANGE_DEG --> and `VOTE_ANGLE_STEP_DEG` = 1 <!-- impl: astrometricslib.pipelines.shared.frame_star_match.VOTE_ANGLE_STEP_DEG -->: the vote for the first guess of the shift and turn. Relation: derived from this entry.
- **Status:** Measured. Twelve frames of one target (M 27, ASI 533MM Pro on the 405 mm optic): six with no transform and six with one as a control. Every fit was compared with Siril's solution of the same frame; the limits were set from that study.
- **Data you need:** A library copy with a stack whose astrometry is current, frames of that stack (some with no transform in its registration record, some with one), Siril 1.4 with its local Gaia catalog for the comparison, and the stack's identification file.
- **Procedure:** On copies of the library only.
  1. Read the stack's identification and registration. Take its 1,500 brightest matched stars, and put them on the stack's pixels with the registration-grid sky map.
  2. For each frame, detect its stars with the star finder and keep the 400 brightest. Run `fit_frame_to_stack` (an internal function, not part of the public API; it may change) with the frame's size.
  3. Record the number of matches, the fit RMS, the scale, the shear and the stars in each quadrant. Put 220 isolated stars (G 9.5 to 14.5, no other listed star within 10 px) through the fit and through Siril's solution of the same frame (one run of `seqplatesolve`), and take the median, 95th percentile and largest distance between the two. For a frame with a transform, also compare with the composed map.
- **Acceptance criterion:** Every frame with a good solution is fitted, every fit is within 0.5 px (median) of the other method, no fit that fails a limit is used, and a fit that locks on noise is refused. The limits in the code were set from this study's frames, so this criterion was set with the result in view: each limit sits outside what the right fits showed and inside what the wrong ones showed.
- **What to look at:** The number of matches, the fit RMS, the scale and shear, the matches in each quadrant, and the distance from Siril's solution (median and 95th percentile), for each frame.
- **Our result:** 2026-12-05 and 2026-12-06, module `frame_star_match.py` on the frames of the M 27 stack (the code of this branch).

  | Frame | Transform | Matched | Fit RMS (px) | x scale − 1 | Fewest in a quadrant | Median vs Siril (px) | Median vs composed (px) |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | 031 | none | 282 | 0.142 | −6.8e-5 | 69 | 0.074 | |
  | 032 | none | 278 | 0.179 | −9.6e-5 | 62 | no Siril solution | |
  | 033 | none | 279 | 0.143 | −6.2e-5 | 69 | 0.130 | |
  | 034 | none | 282 | 0.139 | −7.6e-5 | 66 | 0.358 | |
  | 075 | none | 294 | 0.194 | −5.1e-5 | 70 | 0.142 | |
  | 092 | none | 101 | 0.306 | −4.7e-5 | 14 | 0.129 | |
  | 004 | yes | 290 | 0.149 | −7.9e-5 | 71 | 0.066 | 0.029 |
  | 028 | yes | 285 | 0.145 | −9.9e-5 | 67 | 0.070 | 0.078 |
  | 036 | yes | 290 | 0.159 | −4.8e-4 | 71 | 0.063 | 0.048 |
  | 073 | yes | 284 | 0.159 | −4.6e-4 | 67 | 0.105 | 0.083 |
  | 084 | yes | 305 | 0.172 | 8.8e-5 | 53 | 0.172 | 0.191 |
  | 091 | yes | 307 | 0.173 | 7.0e-5 | 53 | 0.135 | 0.171 |

  The largest shear was 5.1e-5 (frame 036). Each fit took 0.47 to 0.66 s. Siril found no solution for frame 032 from the start position, and the fit placed it. Frame 092 (shifted 195 px from the stack, with the fewest matches) found its shift only with 400 frame stars and 1,500 stack stars; with 150 and 500 the vote locked on noise (17 votes against 76) and a least-squares fit without RANSAC kept only 12 pairs (RMS 0.97 px) and gave a map 16 px from Siril's. With RANSAC the same frame gives 0.129 px.

  The shipped path, through `build_frame_maps`, on 2026-12-06. With the run's neighbor list as it was (400 brightest detections), frames 032 and 034 were refused, with fit RMS of 0.70 and 0.74 px (limit 0.5 px): the list is made for masking, and its brightest entries include blends and saturated cores. The star-match step now keeps only stars with no other detection within 3 px and no pixel at 95 percent of the frame's maximum within 3 px, takes the 400 brightest of those, and moves each to the center of mass of its 7 by 7 pixel box (`photutils.centroids.centroid_com`). All 12 frames are then accepted, with the 0.5 px limit unchanged:

  | Frame | Matched | Fit RMS before (px) | Fit RMS after (px) |
  | --- | --- | --- | --- |
  | 031 | 296 | 0.129 | 0.136 |
  | 032 | 318 | 0.701 (refused) | 0.288 |
  | 033 | 289 | 0.242 | 0.142 |
  | 034 | 322 | 0.736 (refused) | 0.255 |
  | 075 | 290 | 0.371 | 0.144 |
  | 092 | 219 | 0.142 | 0.205 |
  | 004 | 298 | 0.130 | 0.136 |
  | 028 | 297 | 0.130 | 0.134 |
  | 036 | 295 | 0.121 | 0.137 |
  | 073 | 295 | 0.131 | 0.150 |
  | 084 | 315 | 0.139 | 0.143 |
  | 091 | 314 | 0.138 | 0.151 |

  A frame takes about 2.0 to 2.4 s from the file read to the fitted map, nearly all of it the star finder. The fit RMS is about 0.1 px above the study's finder on the frames the study fitted well, and the map's agreement with Siril's solution has not been remeasured with the shipped finder.
- **Verdict:** Pass for the limits on the study frames, and the shipped path now fits all 12 of them.
- **Limits:** One target, one camera and one optic, twelve frames, and a frame size of 3,008 by 3,008 px. The study measured Siril's solutions and the composed maps as the references, and neither is the sky's truth; Siril's solution of frame 034 differs from the fit by 0.36 px, and which of them is closer is not known. The limits for the vote (counts, bin and angle range) were set on this study's frames, which lie within 1 degree of a quarter turn. A frame with far fewer stars, a larger drift or a different field is not covered. The fit assumes the frame and the stack share one optical system, so the scale is one.
- **To tune for your setup:** If the fits of your frames are refused with a fit RMS a little above 0.5 px, look at the star centroids (the step keeps isolated, unsaturated stars and takes their center of mass) before raising `MAXIMUM_FIT_RMS_PX`: noisy centroids on a poor frame give the same RMS as a wrong map. If a frame is shifted by more than a quarter of its width, check that the vote's stack star count covers the overlap.
- **Regenerate with:** The study scripts in `~/.cache/astrometrics/photstudy/` (`study2_star_match.py`) and the check of the shipped module (`module_check.py`, in the working folder `starmatch/` of the 2026-12-05 session), outside the repository.
- **Guarded by tests:** `astrometricslib/pipelines/shared/test/test_frame_star_match.py` (a known shift and rotation and a half turn are recovered; a wrong lock in a crowded field, too few stars, a sheared map and matches in too few quadrants are refused).
- **Raw record:** Not in the repository. `~/.cache/astrometrics/photstudy/out/study2_star_match.json` holds the study's per-frame numbers.

### PHO-31

**Frame maps from the stack, against each frame's own bright-star centroids (M 27 and M 13)**

- **Claim:** A star placed through a frame's sky map from the stack falls within a fraction of a pixel of its own centroid in that frame, whether the star lies inside the stack's trimmed area or outside it, and for frames fitted by star matching as well as for frames composed from the registration record.
- **Settings it supports:** No tuned value. The corner-displacement limit that judges these maps is [PHO-04](#pho-04).
- **Status:** Partly measured. Two targets, one camera and one optic; the acceptance criterion was set after the first result.
- **Data you need:** A library copy that holds the target, with a stack whose astrometry is current; its frames; and the Gaia tiles under them in the local cache.
- **Procedure:** On copies of the library only.
  1. Build the run's star list (`read_run_star_list`), the frame maps (`build_frame_maps`) and the stars outside the stack (`add_stars_outside_the_stack`), as the run does.
  2. Keep stars of G 10 to 14.5 that have no other listed star within 12 arcsec, a proper motion under 20 mas per year, and no blend flag.
  3. For each mapped frame, put each kept star through the frame's map and, for the ones at least 30 px from the edge, re-center it with `refine_star_centroid`. Keep the distance from the mapped position to the centroid for the stars the re-centering accepted.
  4. Report the median and the 95th and 99th percentiles of the distance for the frames composed from the registration record and for the frames fitted by star matching, each for the stars inside and outside the stack's trimmed area. Report the share of stars the re-centering accepted, and the frames that got no map.
- **Acceptance criterion:** The median distance of a frame is under 0.4 px (about a sixth of the star width), the medians inside and outside the trimmed area differ by under 0.1 px, and every frame that gets no map says why. The 0.4 px was set after the first result, so this check is not an independent pass.
- **What to look at:** The median and 95th percentile of the distance, inside and outside the trimmed area, by kind of map; each frame's median; the share of stars re-centered; the frames with no map.
- **Our result:** 2026-12-06, the code of this branch, on a library copy, ASI 533MM Pro on the 405 mm optic. M 27: 53 frames, of which 47 composed, 4 star-matched, 2 with no map; 4,053 stars used (797 of them outside the trimmed area). M 13: 43 frames, all composed, about 700 stars in a frame.

  | Target and kind of map | Stars | Median (px) | 95th percentile (px) | 99th percentile (px) |
  | --- | --- | --- | --- | --- |
  | M 27, composed, inside | 144,897 | 0.228 | 0.782 | 1.226 |
  | M 27, composed, outside | 19,221 | 0.223 | 0.641 | 1.035 |
  | M 27, star-matched (031, 033, 075), inside | 9,163 | 0.216 | 0.830 | 1.243 |
  | M 27, star-matched (031, 033, 075), outside | 1,220 | 0.223 | 0.752 | 1.133 |
  | M 13, composed, inside | 27,698 | 0.136 | 0.568 | 1.248 |
  | M 13, composed, outside | 104 | 0.156 | 0.433 | 0.981 |

  The median of each frame's distances runs from 0.19 to 0.37 px on the M 27 composed frames (four frames, 041, 054, 061 and 063, are above 0.3 px) and from 0.12 to 0.16 px on M 13. Re-centering accepted 96% of the stars on the composed M 27 frames and 94% on M 13. Frames 032 and 034 got no map in this run; since the star-match step was changed to use isolated, unsaturated stars with precise centers they are fitted ([PHO-30](#pho-30)), and this table has not been remeasured with them. Frame 092, star-matched, has only 22% of its stars accepted by the re-centering (each of its stars appears twice, about 5 px apart, so the box centroid falls between the images; the run now measures such a frame at the map's positions), and the accepted ones lie at a median of 1.4 px, which is the selection of the stars the re-centering could accept, not the map: the signed offsets between the mapped positions and the nearest detections of the frame are at most 0.1 px in every 500 px band of x and y.
- **Verdict:** Inconclusive. Of the 51 mapped M 27 frames of that run, 50 meet the criterion (the largest median is 0.37 px). Frame 092 does not: the re-centering refuses most of its stars, so its distance cannot be judged this way, though the nearest-detection offsets say its map is good. M 13 meets it on all 43 frames. The four M 27 frames above 0.3 px are not explained.
- **Limits:** The distance includes the centroid noise of a star (about 0.13 px at a signal-to-noise of 10), so it overstates the map's error; no independent truth is used. The re-centering accepts only moves up to 1.5 px, so a map that is wrong by more than that shows as a lower accepted share and not a larger distance. Two targets and one camera; the outside stars are few on M 13 (104). The frames' Siril solutions are not used here; the agreement with them is in [PHO-30](#pho-30) and the per-frame Siril check of the earlier route in [PHO-24](#pho-24).
- **To tune for your setup:** If a frame's median distance is above about 0.4 px or its share of accepted stars is low, plot the signed offsets against the position in the frame; a trend means a scale or rotation error of the map, and a fixed shift means the registration record for that frame is off.
- **Regenerate with:** The check script `check.py` in the working folder `frame_map_check/` of the 2026-12-06 session, outside the repository. It reads frames from the library and writes only its own result files.
- **Guarded by tests:** `astrometricslib/pipelines/photometry/test/pre_processing/test_stack_frame_maps.py` (the affine move gives the map the stack would give; composed and star-matched frames; a frame that cannot be read is left unmapped with the reason) and `astrometricslib/pipelines/photometry/test/pre_processing/test_frame_mapping.py` (the corner-displacement figures).
- **Raw record:** Not in the repository. The working folder holds `M_27.json` and `M_13.json` with the distance of every star.

## Design estimates

These tuned values have not been measured. They are reasoned choices.

| ID | Setting | Value | Where | Risk if wrong | How you could measure it on your data |
| --- | --- | --- | --- | --- | --- |
| PHO-D01 | Aperture radius; sky ring radii | 4 px; 7 to 12 px | `APERTURE_RADIUS_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.APERTURE_RADIUS_PX -->, `SKY_ANNULUS_INNER_RADIUS_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.SKY_ANNULUS_INNER_RADIUS_PX -->, `SKY_ANNULUS_OUTER_RADIUS_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.SKY_ANNULUS_OUTER_RADIUS_PX --> in `pre_processing/frame_photometry.py`, the defaults of the arguments of `measure_aperture_photometry` | Extra scatter from a poorly sized aperture. | Run [PHO-02](#pho-02) at several radii and keep the one with the smallest ensemble scatter for your star width. On M 31 the median scatter rose with the radius (0.0094, 0.0100 and 0.0110 mag at 0.9, 1.0 and 1.1 times the default, [PHO-26](#pho-26)), so 4 px may be larger than needed there. |
| PHO-D02 | Re-centering box; passes; largest move; sky cutout | 11 px; 3; 1.5 px; cutout half-width 15 px for the centroid sky, and the outer sky radius rounded up plus 1 px (13 px on the reference setup) for the aperture cutout | `CENTROID_BOX_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.CENTROID_BOX_HALF_WIDTH_PX -->, `CENTROID_REFINEMENT_PASSES` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.CENTROID_REFINEMENT_PASSES -->, `MAX_CENTROID_SHIFT_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.MAX_CENTROID_SHIFT_PX -->, `CENTROID_SKY_CUTOUT_HALF_WIDTH_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.CENTROID_SKY_CUTOUT_HALF_WIDTH_PX --> in `pre_processing/frame_photometry.py` | Apertures off the star, or more centroid fallbacks. | Read the fallback share of the `registration_corner_displacement` gate ([PHO-04](#pho-04)) at several values on your own frames. |
| PHO-D03 | The star-finder ladder of the reference frame | 5 tries, kernel (4, 3, 5, 6, 3) px on the reference setup (following the star width) at thresholds (3, 2, 3, 4, 1.5) σ | `REFERENCE_DETECTION_KERNEL_WIDTHS_PX` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.REFERENCE_DETECTION_KERNEL_WIDTHS_PX -->, `REFERENCE_DETECTION_THRESHOLDS_SIGMA` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.REFERENCE_DETECTION_THRESHOLDS_SIGMA --> in `processing/variability_analyzer.py` | Too few stars found on the reference frame of a sparse field. | Run the stage on a sparse field and read the number of stars and the try that found them. The anchor limits that once shared this row were removed with the drift tracking ([PHO-05](#pho-05), retired). |
| PHO-D04 | Retired: the anchor spread, the fewest anchors for a shift and for a rotation fit, and the clipping of the fit were removed with the drift tracking (2026-11-28) | None | None | None: each frame's own plate solution places the stars ([PHO-24](#pho-24), [PHO-25](#pho-25)). | None. |
| PHO-D05 | Comparison band; vetted candidates | brightest 2% skipped, band to 30%, widened to at least 10 candidates; at most 100 | `BRIGHTEST_SKIPPED_FRACTION` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.BRIGHTEST_SKIPPED_FRACTION -->, `FAINTEST_BAND_FRACTION` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.FAINTEST_BAND_FRACTION -->, `MINIMUM_VETTING_CANDIDATES` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.MINIMUM_VETTING_CANDIDATES -->, `MAXIMUM_VETTING_CANDIDATES` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.MAXIMUM_VETTING_CANDIDATES --> in `processing/comparison_ensemble.py` | A noisier comparison ensemble. | Run [PHO-02](#pho-02) with several band edges and keep the smallest ensemble scatter over predicted. |
| PHO-D06 | Minimum and cap of comparison stars | 5 and 20 | `MINIMUM_COMPARISON_STARS`, `DEFAULT_MAXIMUM_COMPARISON_STARS` in `comparison_ensemble.py` | A noisy ensemble, or no gain from extra stars. | Re-run [PHO-02](#pho-02) with `VariabilityAnalyzer(maximum_comparison_stars=...)` and watch the ensemble error stop falling. |
| PHO-D07 | Vetting consistency limit; usable-frame share; fewest frames to vet | 3σ; nine tenths; 4 frames | `EXCESS_SCATTER_SIGMA` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.EXCESS_SCATTER_SIGMA -->, `MINIMUM_USABLE_FRAME_FRACTION` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble.MINIMUM_USABLE_FRAME_FRACTION -->, `_MINIMUM_FRAMES_FOR_VETTING` <!-- impl: astrometricslib.pipelines.photometry.processing.comparison_ensemble._MINIMUM_FRAMES_FOR_VETTING --> in `processing/comparison_ensemble.py` | Variable stars kept as comparison stars, or good ones dropped. | Plant a known variable among the comparison candidates of a real session, as [PHO-01](#pho-01) does on synthetic ones. The usable-frame share was set from a real run of the frame worker on every frame (2026-11-22; Design estimate): the frame shares have no gap (M 31 0.68 to 1.05, NGC 7331 0.81 to 1.29), and the pool of stars positive in every frame grows from 5 to 411 for M 31 as the share goes from 0.5 to 0.9. The count of stars in a frame uses a positive flux, as before the faint-flux change. Frames below the share stay in the light curves. The candidate rules (signal-to-noise and measured share) are in [PHO-21](#pho-21). |
| PHO-D08 | Frame outlier clip; per-star outlier clip | 3σ (at least 5 frames); 5σ; a run of 2 points is kept as real | `VariabilityAnalyzer._reject_outlier_frames`, `_reject_outlier_measurements_for_star`; `MINIMUM_FRAMES_FOR_OUTLIER_REJECTION` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_FRAMES_FOR_OUTLIER_REJECTION -->, `MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_RUN_LENGTH_KEPT_AS_REAL_CHANGE --> in `processing/variability_analyzer.py` | Good points clipped, or bad points kept. | Count clipped points on constant stars against the share a normal distribution predicts. The frame clip also needs the neighbor test of [PHO-26](#pho-26). |
| PHO-D09 | Share of frames rejected before the run is flagged | 25% (and at least 5 frames) | `MINIMUM_ENSEMBLE_REJECTION_FRACTION_TO_FLAG`, `MINIMUM_ENSEMBLE_REJECTION_COUNT_TO_FLAG` in `record_quality.py` | Bad nights pass, or good nights are flagged. | Run `report_gate_limits.py` over the library and set the limit above the rejection share of known-good nights. |
| PHO-D10 | Noise model sizes; fewest points per star | 20 stars; 10 per bin; 0.5 mag wide bins (partly measured, [PHO-06](#pho-06)); 5 points | `MINIMUM_STARS_FOR_NOISE_MODEL` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.MINIMUM_STARS_FOR_NOISE_MODEL -->, `MINIMUM_STARS_PER_NOISE_BIN` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.MINIMUM_STARS_PER_NOISE_BIN -->, `NOISE_BIN_WIDTH_MAG` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.NOISE_BIN_WIDTH_MAG -->, `MINIMUM_POINTS_FOR_INDICES` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_indices.MINIMUM_POINTS_FOR_INDICES --> in `processing/variability_indices.py` | A poor noise model on small fields. | Vary them in [PHO-06](#pho-06) with a field size like yours and watch the AUC. |
| PHO-D11 | Thresholds | excess scatter 1.5; chi-square and J at median + 2.326 robust sigma | `EXCESS_SCATTER_THRESHOLD`, `CALIBRATION_SIGMAS` in `variability_indices.py` | Missed variables or false candidates. | Checked only on synthetic fields ([PHO-06](#pho-06)); run [PHO-09](#pho-09) on your field at several values. |
| PHO-D12 | False discovery level | 0.01 | `FALSE_DISCOVERY_LEVEL` in `variability_indices.py` | More false candidates, or fewer true ones. | Count untouched stars flagged in [PHO-09](#pho-09) at several levels. |
| PHO-D13 | Fewest usable stars for a scatter population | 10 | `MINIMUM_STARS_FOR_SCATTER_POPULATION` in `record_quality.py` | The gate judged on too few stars. | Run [PHO-06](#pho-06) with very small fields and see where the AUC collapses. |
| PHO-D14 | Discrimination AUC floor; fewest stars for the test; chance level | 0.7; 10 cataloged variables and 30 unlisted stars; 1.645 standard errors above 0.5 | `MINIMUM_DISCRIMINATION_AUC` <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill.MINIMUM_DISCRIMINATION_AUC -->, `MINIMUM_KNOWN_VARIABLES` <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill.MINIMUM_KNOWN_VARIABLES -->, `MINIMUM_UNLISTED_STARS` <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill.MINIMUM_UNLISTED_STARS -->, `_ONE_SIDED_FIVE_PERCENT_Z` <!-- impl: astrometricslib.pipelines.photometry.post_processing.variability_skill._ONE_SIDED_FIVE_PERCENT_Z --> in `post_processing/variability_skill.py` | Poor fields pass the gate, or good fields fail it. | Collect the gate's AUC over many fields ([PHO-08](#pho-08)) and compare runs you trust with runs you do not. |
| PHO-D15 | Largest acceptable detectable amplitude | 0.3 mag peak to peak | `MAXIMUM_DETECTABLE_AMPLITUDE_MAG` in `record_quality.py` | Fields that cannot see small variables pass. | Compare the gate's estimate with the 50% depth of `validate_photometry_injection.py` ([PHO-09](#pho-09)) on the same field. |
| PHO-D16 | Corner displacement; centroid fallback share. The 20 px limit on the offset of the field from the first frame was dropped on 2026-11-28: each frame's plate solution follows the field wherever it goes. The gate's stored value moved to the new metric `photometry.gate_registration_corner_displacement`; the old `photometry.gate_registration_drift` rows stay as history | 1 px; 20% | `MAXIMUM_CORNER_DISPLACEMENT_PX`, `MAXIMUM_CENTROID_FALLBACK_FRACTION` in `record_quality.py` | A poor plate solution passes, or good nights are flagged. | Collect the `registration_corner_displacement` values over many nights ([PHO-04](#pho-04), [PHO-25](#pho-25)) and set each limit above the nights you trust. |
| PHO-D17 | Retired: the low-coverage and low-confidence-margin flags (0.5; 1 MAD) were removed, and the numbers they read (`coverage_fraction`, `margin_in_mad_units`) stay as measurements | None | `coverage_fraction`, `margin_in_mad_units` | None: no flag or rule reads a limit. | A wayfindinglib rule that reads these numbers would need its own entry. |
| PHO-D18 | Between-session flag | significance above 3; amplitude at least the larger of 0.02 mag and 3 times the widest session's tie spread in magnitudes (0.026 mag on M 27, 0.028 mag on M 13); at least 2 sessions of 5 points each; each night adds 0.5% of its level to its error in quadrature; a star the run could not re-center is not compared between nights (one job warning names the count) | `BETWEEN_SESSION_SYSTEMATIC_FRACTION` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.BETWEEN_SESSION_SYSTEMATIC_FRACTION -->, `_not_recentered_ids` in `batch.py` <!-- impl: astrometricslib.pipelines.photometry.batch._not_recentered_ids -->, `DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.DEFAULT_LONG_TERM_SIGNIFICANCE_THRESHOLD -->, `MINIMUM_LONG_TERM_AMPLITUDE_MAG` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_LONG_TERM_AMPLITUDE_MAG -->, `long_term_amplitude_floor_mag` in the same file, `MINIMUM_SESSIONS_FOR_LONG_TERM_SEARCH` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_SESSIONS_FOR_LONG_TERM_SEARCH -->, `MINIMUM_POINTS_PER_SESSION_FOR_LONG_TERM_SEARCH` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_POINTS_PER_SESSION_FOR_LONG_TERM_SEARCH --> in `processing/variability_analyzer.py` | False between-session flags, or missed ones. After the tie, constant stars still differ between sessions by the tie's spread (0.7 to 0.8% on M 27, 0.85% on M 13), so a fixed 0.02 mag stood inside that scatter; the floor now follows it (issue 230, 2026-12-06). Injection into the saved stars of the copy (a level change of 0.03, 0.05 and 0.10 mag planted in one session of each star, the real rule run): M 27 (1,343 stars) recovery 79%, 91% and 92% with the fixed floor against 70%, 91% and 92% with the new floor; M 13 (329 stars) 51%, 69% and 94% against 45%, 67% and 93%. The cap near 92% is stars with a session of too few points. The new floor costs nine points at 0.03 mag on M 27 and nothing from 0.05 mag. Without a planted change 8.1% of the M 27 saved stars and 20% of the M 13 ones are still flagged (M 13's second session has 3 to 4 frames, so its medians are poor). Fewest points in a night (issue 230, 2026-12-06; `MINIMUM_POINTS_PER_SESSION_FOR_LONG_TERM_SEARCH`, 3 before): the saved stars of M 27 (about 1,300 stars; nights of 9, 20 and 20 points) were subsampled to N points a night and the rule run with the floor above. Constant stars flagged: 14.7% at 3 points, 10.3% at 4, 9.7% at 5, 8.6% at 6 and 8.3% at 8; recovery of a planted 0.03, 0.05 and 0.10 mag change at 3, 5 and 8 points: 50%, 74%, 94% / 55%, 84%, 97% / 60%, 89%, 99%. A night with fewer than N points is left out and its star is judged on the others. Held out, M 13 has one night of 4 points and one of 37: at 3 and 4 points 20% and 18% of its constant stars were flagged and 0.05 mag was recovered 57% and 61% of the time; from 5 points the short night is left out and nothing is judged. The count stops improving at 5 points (4 to 8 points flag 8% to 10%), so 5 is the value; it is a design estimate from two targets, and the rate that remains on M 27 (8% of the saved stars with nothing planted) is the tie's scatter in the tails, not a count of points. The 5-point night also leaves the tie: M 13's January night, with 4 points, is no longer tied to the field and its run says so. Long-term flags on M 27: 3,063 of the 53,779 listed stars, 103 of the 1,352 saved stars, and 28 of the 997 stars the earlier route measured (it flagged 13 of them). On M 13: none (one night is left out); the earlier route flagged 50 of 579. Between-night systematic and stars not re-centered (issue 230, 2026-12-06). Cause found on M 27 (three nights, 1,037 stored stars with the floor 0.026 mag): the 2026-10-02 night was not offset (its stars sat a median of -0.0008 mag from the others after the tie, robust sigma 0.0080 mag; 2026-09-23 against 2026-09-24 gave 0.0096), and the 0.04 mag seen was the median amplitude of the flagged tail. Color (Gaia BP-RP, 983 stars) and the airmass difference (0.01) explained nothing; brightness showed no trend. Of 90 flags, 30 were known variables (Gaia VARIABLE or in VSX; 28% of the 108 known variables), 24 were among 35 stars whose centroid the run refused at the reference frame (every one by the 1.5 px shift limit, the centroid lying 1.5 to 5.5 px from the mapped position, in a close pair; the aperture then holds more or less of the neighbor as the seeing changes: star width 1.56, 2.38 and 1.96 px on the three nights; median dev +0.013, -0.018 and -0.002 mag on the sharpest, widest and middle night), 10 were stars not measured in every session, and 19 were isolated, re-centered stars not known as variable (2.8% of 690). Within a night the error model is right (half-split medians give z of 0.96 to 0.99); between nights it is short by 0.0045 to 0.0057 mag per night (0.41% to 0.52% of the level, from isolated, re-centered stars). Smooth chip-position and flat-field terms explain part of it (a flat field applied per frame cut the 2026-10-02 against 2026-09-24 spread from 0.0106 to 0.0082 mag) and not the tail. The rule now leaves the refused stars out (their between-night amplitude and significance stay empty, nothing is stored on the star, and one job warning per run gives the count and the reason) and adds 0.5% of the level to each night's error. Scenarios on the saved M 27 stars of the first run (flagged share of non-variable stars): A, nothing changed, 6.5%; C, refused and unmeasured stars left out, 3.2%; E, C plus the 0.5% term, 1.4%. Run with the shipped code: stars left out as not re-centered 71 of 1,343 (the references of the second and third nights also decide stars; the third night's is a 300 s frame); no flags planted, 46 of 1,343 saved stars flagged (3.4%; before 103, 7.7%), 23 of 1,207 non-variable stars (1.9%; before 75, 6.2%), 23 of 136 known variables (before 28); recovery of a planted 0.03, 0.05 and 0.10 mag change 57%, 89% and 93% (before 68%, 91% and 92%). Held out, M 57 (ASI533MM, 405 mm, two nights of 10 and 56 frames, tie spread 0.51%, floor 0.020 mag; frames and stack copied to the check library, astrometry and photometry run on it): 85 of 1,707 stored stars flagged with nothing changed (5.0%; 50 of 1,584 non-variable, 3.2%), 79 with the refused stars left out (4.6%), 48 with the term only (2.8%), 45 with both (2.6%; 19 of 1,584 non-variable, 1.2%; 26 of 123 known variables against 35); recovery of 0.03, 0.05 and 0.10 mag: 62%, 85%, 99% before and 42%, 82%, 99% after. The term costs 15 to 20 points of recovery at 0.03 mag on both targets and at most 5 points from 0.05 mag; 0.5% was taken from M 27 and not tuned on M 57. 0.5% is a design estimate: it is the middle of M 27's measured range on one camera and one optic, held out on one target. | Count flags on stars a catalog calls constant over a multi-session target ([PHO-14](#pho-14)). |
| PHO-D19 | Period checks: alias rival share; agreeing nights; window peaks | 90% of the best peak; more than half; a window peak at least half the strongest, 3 schedule peaks tried | `_RIVAL_ALIAS_POWER_SHARE` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._RIVAL_ALIAS_POWER_SHARE -->, `_AGREEING_SHARE` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._AGREEING_SHARE -->, `_SIGNIFICANT_WINDOW_PEAK_SHARE` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._SIGNIFICANT_WINDOW_PEAK_SHARE -->, `_WINDOW_PEAKS_TRIED` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._WINDOW_PEAKS_TRIED --> in `processing/period_checks.py` | Alias periods reported as real. | Run `holdout_cycle` and `alias_check` on a star of known period observed on several nights. |
| PHO-D20 | Stars searched for a period | target plus 10 brightest | `MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH` in `batch.py` | Run time grows with the number of stars searched. | A cost choice; time `search_periods_and_save` on your largest field. |
| PHO-D21 | Shuffles when a search is slow; cap on repeats; stop at the "possible" cutoff | 150 above 400,000 point-periods; repeats capped at 5000; a search stops once its false-alarm probability is certain to be above 0.05 (and above the matching one-search limit when repeated) | `_REDUCED_SHUFFLE_COUNT` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._REDUCED_SHUFFLE_COUNT -->, `_SLOW_SEARCH_WORK_LIMIT` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._SLOW_SEARCH_WORK_LIMIT --> and the `stop_above` argument (default `FALSE_ALARM_FOR_POSSIBLE` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search.FALSE_ALARM_FOR_POSSIBLE -->) in `processing/periodicity_search.py`; `MAXIMUM_REPEAT_SHUFFLES` <!-- impl: astrometricslib.pipelines.photometry.processing.family_wise_correction.MAXIMUM_REPEAT_SHUFFLES --> and `single_search_limit` <!-- impl: astrometricslib.pipelines.photometry.processing.family_wise_correction.single_search_limit --> in `processing/family_wise_correction.py` | A less precise false-alarm probability. A result above the cutoff reports a probability from fewer shuffles than planned (its `shuffleCount` says how many), which can differ by sampling noise from the full run; no verdict changes, because the stop happens only when the verdict is certain. | Repeat [PHO-12](#pho-12) at 150 shuffles, and run a search with `stop_above=None` beside the default one on the same light curves to see that verdicts and periods agree (see "Search speed" in [PHO-12](#pho-12)). |
| PHO-D22 | Frequency grid cap; refined peaks; grid step | 20,000 points; 20 peaks, 3 coarse steps; 10 samples per peak | `_MAXIMUM_SEARCH_GRID_POINTS` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._MAXIMUM_SEARCH_GRID_POINTS -->, `_CANDIDATE_PEAK_COUNT` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._CANDIDATE_PEAK_COUNT -->, `_REFINE_HALF_WIDTH_COARSE_STEPS` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._REFINE_HALF_WIDTH_COARSE_STEPS -->, `_SAMPLES_PER_PEAK` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._SAMPLES_PER_PEAK --> in `processing/periodicity_search.py` | A real period missed on long baselines. | Inject a known period into a long, multi-month light curve and check it is recovered. |
| PHO-D23 | Hold-out period search: window, step and size cap | 25% of the frequency either side; step 1/(5 T) for training span T; at most 20,000 frequencies | `_FREQUENCY_WINDOW` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._FREQUENCY_WINDOW -->, `_SAMPLES_PER_PEAK` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._SAMPLES_PER_PEAK -->, `_MAXIMUM_WINDOW_POINTS` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._MAXIMUM_WINDOW_POINTS --> in `processing/period_checks.py` | A period that the other nights would recover is missed, or a wrong peak is accepted as the same period. | Run `holdout_cycle` on a star of known period observed on several nights with the window at 10%, 25% and 50% and the step at 1/(3 T), 1/(5 T) and 1/(10 T), and see where the result stops changing. |
| PHO-D24 | Catalog zero point: central region; stars needed (also the band rule); signal-to-noise cut; share of frames for the fixed star set | 0.5 of the half-diagonal; 10 stars; 20; 80 percent | `CENTRAL_RADIUS_HALF_DIAGONAL_FRACTION`, `MINIMUM_STARS_FOR_ZERO_POINT`, `MINIMUM_SIGNAL_TO_NOISE`, `SESSION_STAR_FRAME_SHARE` in `processing/catalog_zero_point.py` | Vignetting leaks into the zero point, too few stars are left in a thin frame, or a faint star that vanishes in cloud moves the level. The band rule: Gaia G whenever its fixed set has at least 10 stars, else SIMBAD V; a wrong rule mixes a worse band into the zero point. | Flat-field the frames with the master flat and compare the inner and outer stars ([PHO-15](#pho-15)); repeat with the share at 60 and 95 percent on a night with more cloud. |
| PHO-D25 | Catalog zero point: color slope needs stars; color spread | 20 stars; 0.4 mag | `MINIMUM_STARS_FOR_COLOR_SLOPE`, `MINIMUM_COLOR_RANGE_MAG` in `processing/catalog_zero_point.py` | A slope fitted to noise, or a real slope not reported. | Inject a known slope into frames and find the smallest color spread that recovers it. |
| PHO-D26 | Night-summary helper: frames needed | 10 | `MINIMUM_FRAMES_FOR_SCATTER` in `processing/catalog_zero_point.py` | A spread with an error too large to read. | Bootstrap the spread of a steady night at 10, 20 and 40 frames ([PHO-16](#pho-16)). |
| PHO-D27 | Scintillation formula: coefficient; airmass power; scale height; no site factor | 0.09; 1.75; 8000 m; 1 | `YOUNG_COEFFICIENT`, `YOUNG_AIRMASS_POWER`, `SCINTILLATION_SCALE_HEIGHT_M` in `processing/noise_budget.py` <!-- impl: astrometricslib.pipelines.photometry.processing.noise_budget.YOUNG_COEFFICIENT --> | Scintillation off by tens of percent; sites scatter around the formula. The photometry's error term uses these values times a coefficient measured for each session (PHO-D38), so a wrong value here moves the fallback and the predicted value shown in `sessionScintillation`, not the measured term. | Compare the model with the scatter of bright, unsaturated stars on several nights at known airmass and site height ([PHO-17](#pho-17)). |
| PHO-D28 | Target amplitude: phase bins; points per bin; filled share; target distance | 10; 3; 80 percent; 30 arcsec | `PHASE_BIN_COUNT`, `MINIMUM_POINTS_PER_BIN`, `MINIMUM_FILLED_BIN_FRACTION`, `MAXIMUM_TARGET_DISTANCE_ARCSEC` in `processing/target_amplitude.py` <!-- impl: astrometricslib.pipelines.photometry.processing.target_amplitude.PHASE_BIN_COUNT --> | A sharp minimum smoothed away, a part-covered cycle taken as covered, or the wrong star taken as the target. | Inject eclipses of several widths and depths into a real light curve and see where the folded amplitude stops recovering them ([PHO-19](#pho-19)). |
| PHO-D29 | Noise model magnitudes; alias peaks stored; alias grid | G 10, 12, 14; 3 (ranks 1 to 3); grid starts 2 widths from zero; 5 samples per peak | `NOISE_MODEL_MAGNITUDES` <!-- impl: astrometricslib.pipelines.photometry.metrics.NOISE_MODEL_MAGNITUDES -->, `WINDOW_ALIAS_RANKS` <!-- impl: astrometricslib.pipelines.photometry.metrics.WINDOW_ALIAS_RANKS --> in `metrics.py`; `ALIAS_PEAK_COUNT` <!-- impl: astrometricslib.pipelines.photometry.processing.observing_window.ALIAS_PEAK_COUNT -->, `_CENTRAL_PEAK_WIDTHS` <!-- impl: astrometricslib.pipelines.photometry.processing.observing_window._CENTRAL_PEAK_WIDTHS -->, `_SAMPLES_PER_PEAK` <!-- impl: astrometricslib.pipelines.photometry.processing.observing_window._SAMPLES_PER_PEAK --> in `processing/observing_window.py` | A reader needing another magnitude or more peaks has none stored. | Compare the stored values with the stars and schedules the observatory really has ([PHO-17](#pho-17), [PHO-18](#pho-18)). |
| PHO-D30 | Fewest points for a period or dip search | 5 points for the smooth-cycle search; 8 for the dip search | `MINIMUM_POINTS_FOR_PERIOD_SEARCH` <!-- impl: astrometricslib.models.stellar_source.MINIMUM_POINTS_FOR_PERIOD_SEARCH -->, `MINIMUM_POINTS_FOR_TRANSIT_SEARCH` <!-- impl: astrometricslib.models.stellar_source.MINIMUM_POINTS_FOR_TRANSIT_SEARCH --> in `models/stellar_source.py` | A star with a usable light curve gets no search, or a search runs on too few points to mean anything. | Cut the light curve of a star of known period to fewer and fewer points and see where the search stops finding the period. |
| PHO-D31 | Periods a search covers | Shortest period 3 measurement gaps; at least 2 cycles in the time span; longest to shortest period at most 2000 | `_MINIMUM_PERIOD_CADENCES` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._MINIMUM_PERIOD_CADENCES -->, `_MINIMUM_CYCLES_IN_SPAN` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._MINIMUM_CYCLES_IN_SPAN -->, `_MAXIMUM_PERIOD_RATIO` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._MAXIMUM_PERIOD_RATIO --> in `processing/periodicity_search.py` | A real short period is missed, a period seen for under two cycles is searched, or a wide range makes the search too slow. | Inject known periods near each limit into a real light curve and see which ones the search recovers. |
| PHO-D32 | Dip search: box widths | 5 widths, from 2 measurement gaps up to 12 gaps | `_DURATION_COUNT` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._DURATION_COUNT -->, `_LONGEST_DIP_CADENCES` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._LONGEST_DIP_CADENCES --> in `processing/periodicity_search.py` | A real dip is too wide or too narrow for any box tried and is missed, or a slow dimming is taken for a dip. | Inject eclipses of several widths into a real light curve and see which widths the dip search recovers. |
| PHO-D33 | Dip counts for a verdict | Possible: at least 2 dips and 3 points inside them; detected: at least 3 dips and 6 points | `_EVENTS_FOR_POSSIBLE` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._EVENTS_FOR_POSSIBLE -->, `_EVENTS_FOR_DETECTION` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._EVENTS_FOR_DETECTION -->, `_POINTS_IN_DIP_FOR_POSSIBLE` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._POINTS_IN_DIP_FOR_POSSIBLE --> in `processing/periodicity_search.py` | A single dip, or a chance group of points, is called a repeating pattern, or a real pattern is called not detected. | Run the dip search on stars of known eclipse period with the counts set higher and lower and see where the verdict changes. |
| PHO-D34 | Period hold-out check: nights, sizes and tests | A gap over 0.25 day splits nights; at least 3 nights; 8 points in a night left out and 15 in the rest; 199 random phases at the 5% level; a dip seen at 2 standard errors with 3 points inside | `NIGHT_GAP_DAYS` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks.NIGHT_GAP_DAYS -->, `MINIMUM_NIGHTS` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks.MINIMUM_NIGHTS -->, `MINIMUM_HELD_OUT_POINTS` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks.MINIMUM_HELD_OUT_POINTS -->, `MINIMUM_TRAINING_POINTS` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks.MINIMUM_TRAINING_POINTS -->, `_PERMUTATION_COUNT` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._PERMUTATION_COUNT -->, `_AGREEMENT_P_VALUE` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._AGREEMENT_P_VALUE -->, `_DIP_Z_SCORE` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._DIP_Z_SCORE -->, `_MINIMUM_POINTS_IN_DIP` <!-- impl: astrometricslib.pipelines.photometry.processing.period_checks._MINIMUM_POINTS_IN_DIP --> in `processing/period_checks.py` | A real period fails the check or a chance one passes; with 199 random phases the smallest p-value is 1/200. | Run `holdout_cycle` on a star of known period observed on several nights and see where the result changes as each value moves. |
| PHO-D35 | Crowding: neighbor mask, margin and peak fraction | A bright neighbor is masked out of the sky ring (the AST-17 rule, with a Moffat star of beta 3 at one star width); a star is crowded when a neighbor with at least 0.1 of its peak lies within the aperture radius plus 1.5 star widths (3.5 px at the reference setup); the neighbor search is the astrometry star finder with its minimum separation lowered to one star width | `NEIGHBOR_PROFILE_WIDTH_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.NEIGHBOR_PROFILE_WIDTH_PX -->, `CROWDING_MARGIN_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.CROWDING_MARGIN_PX -->, `CROWDING_NEIGHBOR_PEAK_FRACTION` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.frame_photometry.CROWDING_NEIGHBOR_PEAK_FRACTION --> in `pre_processing/frame_photometry.py` | A neighbor that is missed lifts the sky ring and makes the star read faint, or adds light inside the circle and makes it read bright; too wide a margin leaves too few comparison stars. | Measure the stars of a crowded stack with and without the mask (a 300-star run on the NGC 7331 L stack found about 10% crowded, a sky change of -0.09σ and a flux change of +1.2% at the median of the masked stars), inject a star of known flux beside a real one at several distances, and see where the flux error passes 1%. |
| PHO-D36 | Saturated points removed from a star's light curve: flag level; flag share; effect | A frame's point is flagged when at least 0.1% of the aperture's pixels are at or above the camera profile's saturation level (the 65,000 ADU default without a profile); every flagged point is removed from the star's light curve before normalization, so no statistic or search sees it | `VariabilityAnalyzer._remove_saturated_points` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.VariabilityAnalyzer._remove_saturated_points -->, `is_saturation_significant` and `DEFAULT_SATURATION_FLAG_THRESHOLD` (STK-D04) in `pipelines/shared/quality/saturation.py`; counts `photometry.saturated_points_removed_count` and `photometry.stars_with_saturated_points_removed_count` | A point near the saturation level that is not flagged stays in the light curve with a flux that is too low; a point flagged on one hot pixel is lost for nothing. Too few points left leaves a star with no scatter or period verdict. Status: design estimate; no real-data evidence yet, only unit tests with synthetic light curves. | Run the photometry stage on a target with a saturated star, count the star's `saturated_points_removed`, and compare its scatter (`coefficient_of_variation`) with the scatter before the change (the earlier stored value). The peak-pixel split in [PHO-17](#pho-17) shows the stars at the clip scatter far more than the rest. |
| PHO-D37 | Session tie: fewest tie stars; clipping limit | At least 20 tie stars after clipping, with ratios beyond 3 robust standard deviations of the median clipped, repeated until none is clipped (at most 5 rounds); a tie star has at least 3 points in both sessions, no saturated point removed, no catalog listing as variable, no flag as a possible variable in either session, and a light-curve signal-to-noise at or above the saved-curve floor ([PHO-27](#pho-27)) in both | `MINIMUM_TIE_STARS` <!-- impl: astrometricslib.pipelines.photometry.session_tie.MINIMUM_TIE_STARS -->, `TIE_CLIP_SIGMA` <!-- impl: astrometricslib.pipelines.photometry.session_tie.TIE_CLIP_SIGMA --> in `session_tie.py`; the counts `photometry.sessions_tied_count` and `photometry.sessions_untied_count` and the spread `photometry.session_tie_spread_worst_fraction` | With too low a minimum, the factor is poor (the standard error of a median is 1.2533 x spread / sqrt(N); at a 10% spread and N = 20 it is 2.8%, about 0.03 mag, the size of the smallest between-session change flagged) and hides or invents a change; with too high a minimum, sessions are left untied and cannot be compared. Too narrow a clip drops good stars, and too wide a clip lets a changed star move the factor. Status: design estimate; the 20 follows from that error and from the 20-star size of one comparison ensemble, and it has not been checked on a real target with known constant stars. Limiting the tie stars to the saved-curve floor (issue 230, 2026-12-06): on M 27 the tie over all 24,000 shared stars was set by faint stars, whose session ratios carry a sky-level error (their 2026-10-02 to 2026-09-24 ratios ran from +0.5 to +1.7 mag at the faint end against -0.05 mag for the bright stars), so the bright stars of 2026-10-02 sat 0.04 mag below the others and 75% of the saved stars were flagged as long-term variables. With the floor, the tie has 584 and 824 stars with spreads of 0.68% and 0.83% (8.3% before) and 11% of the saved stars are flagged. | Run the photometry stage on a multi-session target, list `sessionTies`, and for the tie stars compare the between-session amplitude with 0 (the median should sit near 0 and the 90th percentile under the 0.02 mag floor). Repeat with a session thinned to 10, 20 and 40 shared stars and see where the factor moves by more than its stated uncertainty. |
| PHO-D38 | Scintillation term: fewest comparison stars and frames; range of the coefficient; fallback factor; clip | 5 stars; 20 frames; 0.5 to 3; 1.5; 5 standard deviations | `MINIMUM_MEMBERS_FOR_COEFFICIENT` <!-- impl: astrometricslib.pipelines.photometry.processing.scintillation_term.MINIMUM_MEMBERS_FOR_COEFFICIENT -->, `MINIMUM_FRAMES_FOR_COEFFICIENT` <!-- impl: astrometricslib.pipelines.photometry.processing.scintillation_term.MINIMUM_FRAMES_FOR_COEFFICIENT -->, `MINIMUM_COEFFICIENT` <!-- impl: astrometricslib.pipelines.photometry.processing.scintillation_term.MINIMUM_COEFFICIENT -->, `MAXIMUM_COEFFICIENT` <!-- impl: astrometricslib.pipelines.photometry.processing.scintillation_term.MAXIMUM_COEFFICIENT -->, `FALLBACK_YOUNG_FACTOR` <!-- impl: astrometricslib.pipelines.photometry.processing.scintillation_term.FALLBACK_YOUNG_FACTOR --> and `_CLIP_SIGMA` in `processing/scintillation_term.py`; the metrics `photometry.scintillation_coefficient`, `photometry.scintillation_term_median_mag` and `photometry.scintillation_not_measured_sessions_count` | With too few stars or frames the fitted coefficient is noise (5 stars and 20 frames give 100 points, so the squared coefficient has a relative error of about sqrt(2 / 100) = 14%, the coefficient about 7%); with too many required, short sessions always use the fallback. A range that is too wide lets a cloud set the term; one that is too narrow overrides a real site or telescope effect. The fallback factor of 1.5 is the factor of Osborn and others (2015). Status: design estimate for the minimums, range and clip; the fallback is a published value that agreed with one night (PHO-17). | Run the photometry stage on a field with a session of at least 20 frames and list `sessionScintillation`. Thin the session to 10, 20 and 40 frames and 3, 5 and 10 comparison stars, and see where the fitted coefficient moves by more than 7%. Repeat on several nights at different airmass and exposure and see whether the coefficient stays within 0.5 to 3. Set the site height and see how it moves. |
| PHO-D39 | Noise-only versions searched on threads: most threads for the cycle and the dip search; work below which one thread runs; versions per round | Cycle search at most 4 threads, dip search at most 8, each at most the computer's cores less one; 100,000 (measurements times grid points); 2 versions per thread per round | `_MAXIMUM_CYCLE_SEARCH_THREADS` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._MAXIMUM_CYCLE_SEARCH_THREADS -->, `_MAXIMUM_DIP_SEARCH_THREADS` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._MAXIMUM_DIP_SEARCH_THREADS -->, `_THREADED_WORK_LIMIT` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._THREADED_WORK_LIMIT -->, `_VERSIONS_PER_THREAD_ROUND` <!-- impl: astrometricslib.pipelines.photometry.processing.periodicity_search._VERSIONS_PER_THREAD_ROUND --> in `processing/periodicity_search.py` | Too many threads leave the user's other work too few cores; too few lose speed; a work limit that is too low costs more in thread start-up than it saves; a round that is too long delays a cancel. The thread count never changes a result. Measured on one 12-core computer with two real light curves: the dip search ran 3.3 times faster on 8 threads, the cycle search 1.7 times faster on 4 threads and slower on more. | Time `lomb_scargle_search` and `box_search` on a 50-point, 700-day light curve and on a 40-point, 3-day one with `_noise_thread_count` set to 1, 2, 4, 8 and 12, and see where the gain stops. The result must be the same at every count. |
| PHO-D40 | The run's star list, frame maps and centroid choice: faint limit of the Gaia stars outside the stack's area; edge margin of those stars; stars used by the star-match fit; signal-to-noise below which a star is not re-centered; the median move of a frame's re-centered stars above which the frame is not re-centered; whether each star is re-centered at all (decided once for the run, on the reference frame of the first session that measures it); the reference-frame check of the sky map (share, stars judged, fewest detections) | The 90th percentile of the stack stars' G magnitudes; 20 px; 400 frame stars matched with 1,500 stack stars; 10; 0.75 px at the reference star width; at least one half of the 100 brightest detections, with at least 20 detections | `OUTSIDE_STAR_DEPTH_PERCENTILE` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.stack_star_list.OUTSIDE_STAR_DEPTH_PERCENTILE -->, `OUTSIDE_STAR_EDGE_MARGIN_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.stack_star_list.OUTSIDE_STAR_EDGE_MARGIN_PX --> in `pre_processing/stack_star_list.py`; `STAR_MATCH_FRAME_STAR_COUNT` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps.STAR_MATCH_FRAME_STAR_COUNT -->, `STAR_MATCH_STACK_STAR_COUNT` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps.STAR_MATCH_STACK_STAR_COUNT --> in `pre_processing/stack_frame_maps.py`; `MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement.MINIMUM_SIGNAL_TO_NOISE_TO_REFINE_CENTROID -->, `MAXIMUM_FRAME_CENTROID_OFFSET_PX` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement.MAXIMUM_FRAME_CENTROID_OFFSET_PX --> in `pre_processing/run_frame_measurement.py`; `MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_BRIGHT_DETECTIONS_WITH_A_LISTED_STAR -->, `BRIGHT_DETECTIONS_JUDGED` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.BRIGHT_DETECTIONS_JUDGED -->, `MINIMUM_DETECTIONS_TO_JUDGE_REFERENCE_MAP` <!-- impl: astrometricslib.pipelines.photometry.processing.variability_analyzer.MINIMUM_DETECTIONS_TO_JUDGE_REFERENCE_MAP --> in `processing/variability_analyzer.py` | A star outside the stack's area that is too faint is measured for nothing, or a useful one is missed; a faint star re-centered on noise loses flux, or a bright one is left off its center; a frame with too few stars is matched wrongly; a wrong sky map passes, or a right one is refused. | Count the outside stars that reach the floor of [PHO-27](#pho-27) at several depths. Re-measure a night with the signal-to-noise limit at 5, 10 and 20 and compare the scatter of the faint stars. List every frame's median re-centering move: ordinary frames sat at 0.17 to 0.43 px (92 frames of M 27 and M 13) and the double-image frame 092 at 1.10 px. Shift one session's sky map by a known amount and see where the share of detections with a listed star falls. |
| PHO-D41 | Batch measuring: memory one batch may use for its working arrays | 64 MiB | `BATCH_WORKING_MEMORY_BYTES` <!-- impl: astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry.BATCH_WORKING_MEMORY_BYTES --> in `pre_processing/batch_aperture_photometry.py` | A budget that is too small makes chunks so small that NumPy's per-call cost shows; one that is too large lets several workers hold too much together. | Time `measure_frame_batch` on one frame with budgets of 8 MiB to 512 MiB; chunks of 100 to 2,000 stars ran within 10 percent of each other on a synthetic frame. |
