# Spectroscopy pipeline

This document describes what happens when the pipeline turns a spectroscopy image into a classified spectrum for each star. It describes the stages, not the code.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This document also defines each term the first time it appears.

## Terms used here

- **Slitless spectroscopy.** A spectrum is a star's brightness at each wavelength (color) of light. Here a transmission grating (a clear plate ruled with fine parallel lines, which bends light by an angle that depends on its wavelength) sits in front of the camera with no slit. Every star in the field is spread into its own short rainbow at once, with nothing to block the sky or neighboring stars.
- **The spectrum trail.** Each star's rainbow appears on the image as a short band of light, the spectrum trail (in this document, "the trail"). Distance along the trail maps to wavelength; the direction along it is the dispersion direction.
- **The zero order.** The grating also lets part of the star's light through unbent. That light forms an ordinary point-like image of the star, the zero order, at one end of the trail. The pipeline measures every wavelength as a distance from the zero order, so the zero order is the anchor of the wavelength scale.
- **What the pipeline produces.** For each star: a calibrated spectrum (brightness against wavelength, with an error on every sample), a spectral type, up to two reference curves to draw over the spectrum (`star.spectrum.reference_spectra`: `role` `"best_match"` or `"catalog"`, `reference_type`, `wavelengths_angstrom`, `flux`; blurred to the spectrum's resolution, scaled with the classifier's best-fit scale and cut to the compared range, so on the scale of `data.flux`; `build_reference_spectra` in `post_processing/spectrum_record.py`; the `catalog` curve needs a catalog type; none for an unclassified star or glowing gas), the absorption and emission features it found, the star's B-V color, and quality records at every stage. For each run: gates (defined below). B-V is the star's magnitude through a blue (B) filter minus its magnitude through a visual, yellow-green (V) filter. Magnitudes are a logarithmic brightness scale on which a larger number is fainter, so a larger B-V means a redder star. The G band (a band of the CH molecule) is left out for stars typed O, B or A, because CH cannot survive in atmospheres that hot (`withhold_g_band_from_hot_stars` in `processing/spectrum_analysis.py`).
- **Spectral types.** Stars are sorted by temperature on the O-B-A-F-G-K-M ladder, hottest (O) to coolest (M), with each letter split into ten subtypes 0 to 9 (G0 is hotter than G9). "Early" types are the hot end of the ladder and "late" types the cool end. A luminosity class follows the type and says how large and bright the star is for its temperature: V for a dwarf (a main-sequence star: an ordinary star in the long, stable middle of its life, like the Sun), III for a giant, I for a supergiant.
- **Why it is hard.** The blur is large: one resolution element (the smallest wavelength difference the instrument can separate) is about 40 to 150 Å (ångströms; 1 Å is 0.1 nm), so neighboring subtypes look alike. The zero-order anchor can be saturated (its pixels at the camera's maximum value) or pulled by a neighbor. The air dims and bends blue light more than red. The camera and grating add their own color tilt. Dust between us and the star reddens it, which looks like a cooler type. A neighbor's trail can leak into the star's own, and a much brighter star on the same dispersion line adds its second-order light (flagged as a neighbor-contamination window; partly measured).
- **Frame.** One camera exposure file.
- **Checkpoint.** A per-spectrum record of quality numbers taken at one point in the pipeline (see [Quality checkpoints](#quality-checkpoints)).
- **Gate.** A run-level pass-or-fail entry in the run's quality record (see [Quality outputs](#quality-outputs)).
- **Flag.** A soft warning string on a checkpoint or a result.

## What the pipeline does, in order

The pipeline follows one star from the image to its classified spectrum. These steps also define the terms that the quality checkpoints use. Each stage README gives the detail.

1. **Find the star.** The pipeline names the stars in the spectral image from a normal (non-spectral) image of the same field (see [How this runs in practice](#how-this-runs-in-practice)). Each star's zero order marks where its trail begins.
2. **Extract the trail.** At each one-pixel step along the trail, the pipeline adds up the light in a short box across the trail (the extraction box) and subtracts the sky, measured in strips on both sides of the box. The result is a list of brightness samples, each at a known distance in pixels from the zero order. Two settings choose the extraction path:
   - *Where the box runs.*
     - **Dispersion-line extraction** (the default, `use_flare_mask_extraction = false`): the box starts at the distance from the star that the instrument model predicts and runs in a straight line along the predicted dispersion direction.
     - **Flare-mask extraction** (`use_flare_mask_extraction = true`): the pipeline first re-centers the zero order in a 21 by 21 pixel box. It then starts the box a set distance past it (`dispersion_start_px`, 120 pixels by default), so the bright flare around a bright star's zero order (its glare and astigmatism, a blur from imperfect optics) stays out of the box, and follows the trail's measured tilt column by column. `utilities/calibration_tuner.py` turns this on for a camera when the star's own flare saturates the pixels where the spectrum should start.
   - *How the box follows the trail.*
     - **Traced extraction** (the default, `extraction_method = "traced"`): at each step the pipeline fits a Gaussian (a bell curve) across the trail, fits a smooth curve (a degree-2 polynomial) through the fitted centers, and sizes the box from the fitted widths. It records the trail's width at each step.
     - **Fixed-box extraction** (`extraction_method = "fixed"`, also called untraced): a straight box of fixed half-width (`extraction_radius`, 10 pixels by default). It fits no width.

   The two settings combine, so there are four paths, such as the traced flare-mask extraction.
3. **Turn distance into wavelength.** The grating equation, `wavelength = d sin(arctan(x / L))`, gives the wavelength of a sample at distance `x` from the zero order (`d` is the spacing of the grating's lines and `L` the distance from the grating to the sensor, fitted once per camera; see [Calibration tuning](#calibration-tuning)). The scale is anchored at the zero order, so an error in the zero order's measured position shifts every wavelength of that spectrum by the same amount. That shift is the wavelength zero point (a constant wavelength offset; not the magnitude zero point of photometry). Pre-processing first corrects the shift that atmospheric refraction causes, then measures the wavelength zero point from known lines and removes it when the lines agree. When a star's own shift cannot be used (emission lines, lines that disagree, nothing measured), it gets the shift of the other stars in the same stack if at least three have a trusted one (`pre_processing/neighbor_zero_point.py`); the star's own emission lines never set it, because that would be circular.
4. **Remove what is not the star.** The pipeline divides the spectrum by the sensor's quantum efficiency (the fraction of arriving light it records at each wavelength) and by the instrument response (the smooth color tilt that the grating, telescope and camera add together, measured once on a standard star, a star of known spectrum). It then corrects for the difference in the air's dimming between this frame and the standard star's frame (atmospheric extinction). The response is a fixed shape built from many typed stars and kept in the library, plus a tilt and an air-band correction measured on the other typed stars of the same stack (see [Equipment correction](pre_processing/README.md#equipment-correction)).
5. **Know the blur.** The instrument blurs every spectrum. The line spread is that blur at each wavelength, given as a FWHM (full width at half maximum: the width of a blurred profile where it drops to half its peak) in ångströms. One FWHM is one resolution element. The pipeline has two measures of it:
   - *From the trail width.* The width of the trail across the dispersion, in pixels, times the ångströms per pixel. This gives about 40 Å at 5000 Å (partly measured). A spectrum with no trail width (the fixed-box extraction) uses a fixed 45 Å (partly measured).
   - *The stored line-spread profile* (`data/line_spread_*.json`). It is fitted to the depths of real absorption lines (partly measured): 42 Å at 4200 Å, about 100 to 110 Å from 4861 to 5175 Å, and 148 Å at H-alpha (6563 Å). It is wider than the trail width above about 4400 Å. A fit to line depths may include scattered light that the trail width does not see. The classifier, the wavelength zero-point fit, the equivalent widths and the Gaia XP comparison use this stored profile.

   Two limits are set at half a resolution element at 5000 Å, 20 Å: the wavelength zero-point limit and the refraction limit (design estimate). Both use the trail-width figure of about 40 Å, not the stored profile's 105 Å, so they are stricter than half of the stored profile. These limits, and the others that are a multiple of the blur, depend on the blur of the run itself. So the extraction measures the run's typical trail width, pixel step and blur from the spectra it has just read, before it applies, corrects or classifies any star (`record_measured_spectral_bases` in `pre_processing/spectral_resolution.py`). Before that, the setup gives the trail width and the pixel step; the blur has no setup value, so nothing that needs it runs before it is measured. Each call to `process_image` drops the values an earlier call recorded in the same run, so a second call reads the same setup values the first one did.
6. **Watch for second-order light.** The grating also sends a fainter copy of the spectrum, twice as spread out, further along the sensor (the second order). Its blue light lands on top of the first-order red light at twice its wavelength. The pipeline does not remove it; it flags where it could matter. A star that sits on the dispersion line of a neighbor at least 5 times as bright gets a neighbor-contamination window over the part of its box that the neighbor's second order reaches (`_neighbor_second_order_window` in `pipeline.py`; partly measured). A bright star's weak negative first order (3% of the positive one, `NEGATIVE_ORDER_FRACTION_OF_FIRST_ORDER`, partly measured on Mizar, Vega, Alhena, Deneb and gamma Cas) reaches a star about 700 to 1900 px behind it and gets a window the same way (`_neighbor_negative_order_window`).
7. **Read the spectrum (processing).** A few terms:
   - The *continuum* is the smooth brightness the star would have without its lines. Line depths are measured against it.
   - The *equivalent width* of a line is the width, in ångströms, of a fully dark band that would remove the same light as the line. Unlike the depth, it does not depend on the blur.
   - The *Balmer lines* are the visible lines of hydrogen (H-alpha at 6563 Å, H-beta at 4861 Å, H-gamma at 4340 Å, and so on).
   - *Same samples as the plot*: the feature and emission-line tests read only the wavelengths where the response-corrected spectrum (the one plotted) has values, so a line in the blue edge below the instrument response's valid range (about 4200 Å) is "not covered" instead of being read from the uncorrected, rising blue edge. With no instrument response, nothing is blanked.
   - *Control windows*: to judge whether a dip at a named feature is real, the feature detector runs the same dip test at many other positions along the spectrum. The spread of those results shows how strong a "feature" this spectrum's own noise produces, and gives the p-value (the chance that noise alone gives a result at least this strong). With fewer than 20 usable positions, the feature gets no verdict (inconclusive, limited by noise, with the reason "too few control positions"): a p-value that assumed independent Gaussian noise would over-state the significance 4 to 5 times, because the noise along a spectrum is correlated.
   - The classifier compares the whole spectrum with reference spectra (templates) of known type. Its score is the *relative RMS*: the root-mean-square (typical) difference between the spectrum and a template, as a fraction of the spectrum's average brightness. 0 is a perfect match. The comparison uses 4200 to 7600 Å (`MAXIMUM_CLASSIFICATION_WAVELENGTH_ANGSTROM`, partly measured): above 7600 Å second-order light starts and the signal is weak, so noise there counted too heavily in the score.
   - *E(B-V)* (color excess) is how much redder dust has made the star, in magnitudes of B-V. Gaia's value is recorded beside the measured type for comparison; it is not removed before the classifier compares the spectrum.
8. **Judge the result (post-processing).** The pipeline compares the type and color with star catalogs, combines its checks into a trustworthy verdict, and compares the calibrated spectrum with an independent spectrum of the same star from the Gaia satellite.

**Gaia XP check.** The run does not download Gaia XP spectra: the Gaia archive builds each one in about 28 s, so a batch request always times out (partly measured). Only a spectrum already in the driver's disk cache is compared. Any other star is stored as not checked, with the reason that the download is turned off, and is not counted as a failed download. The run logs one line at the info level with the number of stars compared from the cache.

## How this runs in practice

- **One image at a time.** The pipeline works out which star is which in a single spectral image, then sets aside two kinds of star before it reads anything: a star with no part of its trail on the image, and a star with no catalog identity. From the stars that remain it extracts the spectra of every one of them; a spectrum below a signal-to-noise of 7 is then dropped (the stack's target star stays), and the rest go through all three stages. The user removed the old top-10 default, along with the cap that lets the wing fit move only the 8 brightest neighbors of each star (design estimate, retired, and the 8-neighbor cap in `pre_processing/README.md`); a caller can still cap a run with `limit` (the brightest first). A star with no identity (when a limit is set, one that sits brighter than the last chosen star) is still read, as a neighbor only, so its light can be taken out of its neighbors' spectra; it gets no analysis unless it has a sky position and its signal to noise is at least 7 (`MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE`). Such a star is stored under a position-based `FIELD_J` id, reusing the neighbor reading. Its record has no catalog values, and its spectrum says its neighbors' light was neither checked (`possible_neighbor_contamination` is `None`) nor removed (`neighbor_wing_status`). A star with a catalog identity and a close neighbor carries `neighbor_share_estimate` (a rough ratio of the neighbors' light to its own box light) and `neighbor_overlap_count`; the wing correction is off (partly measured). A weaker star, or one with no sky map, is not stored. The run counts both kinds of skipped star (`spectroscopy.skipped_no_trail_star_count` and `spectroscopy.skipped_unidentified_star_count`; see `SpectroscopyPipeline.select_stars_for_spectra`). Astrometry is the core layer: spectroscopy reads a plate solution (the fitted map from pixel position to sky position) and never starts an astrometry run. The solution is, in this order, the one of the target's solved normal (non-spectral) stack (an average of many aligned frames) taken with the same camera and optic, turned back when stacking turned that stack north-up (a spectral stack is never turned; `registration_grid_header` in `shared/quarter_turn_wcs.py`) and then shifted onto the spectral stack, or shifted and turned a little when the shift vote has no clear winner (`identify_spectral_stars_via_solution` in `pre_processing/spectral_star_registration.py`), else the spectral stack's own solution when `processing.astrometry.run(target, spectral_stack)` has solved it (read as it is, with no shift; `resolve_spectral_stack_solution` in `shared/target_center_hint.py`). A sky map in the header that is only the mount's pointing does not count. The stars are the stars astrometry detected on that same stack (the stack's `detections` table, with the library's short record of each: its measured sky position and catalog magnitude), down to `REFERENCE_FAINT_LIMIT_G` (15.0), plus the star nearest the target at any brightness (`runner._reference_stars`). A star the stack did not detect is not a reference star, so a saturated star that astrometry did not detect is not placed by name. The target's own position is placed too when no dot is there (`runner._add_target_placement`), so a nebula is read; whether it is extended comes from its measured trail width (`pre_processing/extended_trail.py`), never from the catalog type. Each star takes its library id, so a spectrum attaches to the record photometry measures. With no solution the stage is skipped, not failed: `stages_skipped["spectroscopy"]` gives the reason `needs astrometry: <why>; run processing.astrometry.run(target, stack) first`. It is skipped the same way, as photometry is, when the stack that gives the solution has no current astrometry result or detections (`needs astrometry on the current stack: <why>; ...`; a stack plate-solved without an astrometry run is skipped, and a spectroscopy result older than the identification is out of date). The job lists the skip as a warning (`spectroscopy.notice_needs_astrometry`) and the log has one INFO line (`tasks.missing_astrometry_reason`, `tasks.report_needs_astrometry`); the adapter also refuses inside (`SpectroscopyPipelineAdapter.process_input`). The spectral image must itself be a stack of the target, because each spectrum is saved with the stack it came from: any other image is skipped (and refused by the adapter) before any work, with the reason `needs a stack of the target: ...`, which says to stack the spectroscopy frames first. Before issue 182 the stage ran astrometry on the imaging stack itself. When the borrowed solution matches no star, the pipeline falls back to lining up the star positions of the two images by their geometry (the detections' pixel positions), then fits a sky map from those stars to name the rest (`identify_spectral_stars_via_registered_sky_map`). No star finder runs on a spectral image, because a finder judges a dot by its shape and a zero order is often saturated and flat-topped. The adapter finds the bright zero orders (`find_zero_order_seeds`, no shape test) only to line the solution up with the image. Each catalog star of the direct image is then placed at its zero order through that solution, centered with the trail removed, and kept only if the zero order is bright enough and the centroid stayed close to the mapped position (`place_zero_orders` in `pre_processing/zero_order_placement.py`; design estimate). A catalog star with no zero order is not extracted. The names come from the solution, and the single-frame caller, the calibration tuner and the scripts that read a master spectral stack use the same placement. The mount's reported position never names a star: it was used once to name the star at the frame center, and that was removed because a stack with no solution is now skipped (the evidence was partly measured). Which spectral stacks get a solution is partly measured. A spectral stack that neither borrows a solution nor solves on its own stays skipped until the target has a normal stack of the same camera and optic. A planet, the Moon or the Sun gets no star name, so its spectrum is not saved to the star catalog.

The pipeline saves the results to the shared star catalog after every star in the image has finished its three stages. `record_and_flag_spectroscopy_stars.py` does this save: it reconciles the image's stars with the catalog, saves those with a spectrum (the catalog keeps only measured stars), removes the stack's spectrum records of stars this run did not save (database rows only: the spectrum files stay, the star keeps its other stacks' spectra, and a star left with none looks like one never extracted), and lists the classifications that need a reviewer's attention.

## Quality checkpoints

A checkpoint is a set of quality numbers taken at one point in the pipeline. The pipeline measures a spectrum's quality at four checkpoints: one on the raw frame and one after each of the three stages. Every checkpoint reports its numbers in the same shape, so a reader can compare them and see at which point quality was lost.

```text
checkpoint 0 (raw frame) -> pre-processing -> checkpoint 1 (calibrated spectrum)
  -> processing -> checkpoint 2 (processing result)
  -> post-processing -> checkpoint 3 (final result)
```

### The record

A checkpoint is a `StageQualityCheckpoint` (in `models/quality/spectroscopy_quality.py`). It holds the stage name (`raw_frame`, `pre_processing`, `processing` or `post_processing`), a list of `StageQualityMetric` records, and a list of `flags`. A flag is a short label for a condition worth a reader's attention, such as `zero_order_saturated`. Each stage README lists its checkpoint's flags.

Each `StageQualityMetric` has these fields:

| Field | Meaning |
| --- | --- |
| `name` | A short snake_case name, unique within its checkpoint. |
| `value` | The measured number, or `None` when the pipeline could not measure it. A yes/no check is stored as 1.0 (yes) or 0.0 (no). |
| `unit` | What `value` is measured in, such as `fraction`, `angstrom` or `relative RMS`. |
| `limit` | The number the value is judged against, or `None` when the metric has no limit. |
| `passed` | `True` when the value is on the good side of the limit, `False` when it is on the bad side, `None` when there is no limit or no value. A value exactly at the limit passes, except where a metric sets `limit_is_a_pass=False`. |
| `note` | One sentence of context, such as where the limit comes from. |

The pipeline turns the four checkpoints of each spectrum into the entries of its `quality` group, in stage order. The user interface reads the checkpoint outcomes for its match wording.

### The four checkpoints

| Checkpoint | Stage name | Built by | Built from | Metrics listed in |
| --- | --- | --- | --- | --- |
| 0 | `raw_frame` | `assess_raw_frame_quality` in `pre_processing/assess_raw_frame_quality.py` | The numbers the extraction already measured for the star | [Pre-processing](pre_processing/README.md#quality-metrics) |
| 1 | `pre_processing` | `input_quality_checkpoint` in `pre_processing/assess_input_quality.py` | The `InputQualityAssessment` | [Pre-processing](pre_processing/README.md#quality-metrics) |
| 2 | `processing` | `assess_processing_quality` in `processing/assess_processing_quality.py` | The classification, features, color, emission lines and second-order ratio | [Processing](processing/README.md#quality-metrics) |
| 3 | `post_processing` | `output_quality_checkpoint` in `post_processing/assess_output_quality.py` | The classifier's match numbers and the catalog comparison | [Post-processing](post_processing/README.md#quality-metrics) |

`_apply_result_to_stellar_object` in `pipeline.py` calls the four builders and stores the list. Each builder only gathers numbers that earlier code already produced. None of them changes a spectrum or a classification.

### Where the limits come from

Limits come from the places that define them: `FIT_RMS_FLOOR`, `POOR_FIT_FACTOR`, `AMBIGUOUS_RMS_GAP` and `DIFFERS_FROM_CATALOG_LETTER_STEPS` in `models/stellar_source.py`, `DEFAULT_SATURATION_FLAG_THRESHOLD` in `pipelines/shared/quality/saturation.py`, and `MINIMUM_SPECTRUM_SIGNAL_TO_NOISE` in `processing/spectrum_signal.py`. The checkpoint builders import these shared limits and keep no copy of them. A few limits belong to one measurement and live with it: the refraction limit (`DAR_ALONG_DISPERSION_LIMIT_ANGSTROM` in `pre_processing/assess_raw_frame_quality.py`), the wavelength zero-point limit (`ZERO_POINT_OFFSET_LIMIT_ANGSTROM` in `pre_processing/wavelength_zero_point.py`), the defocus limit (`CHROMATIC_DEFOCUS_RATIO_LIMIT` in `pre_processing/measured_line_spread.py`) and the Gaia XP limits (in `post_processing/compare_to_gaia_xp.py`). A metric with no limit is reported for measurement only.

Each stage README lists its checkpoint's metrics in a table, with the unit, the limit and what a value tells a reader.

### Adding a metric

Adding a metric to a checkpoint takes one `metric(...)` call in that checkpoint's builder. `metric` is in `models/quality/spectroscopy_quality.py`:

```python
metric(name, value, unit, limit=None, higher_is_better=True, note="", *, limit_is_a_pass=True)
```

`metric` casts the value and limit to plain `float`, turns NaN and infinity into `None`, and sets `passed` from the limit and the direction. For example, a per-pixel signal-to-noise floor at the pre-processing checkpoint is one line in the list that `input_quality_checkpoint` builds:

```python
metric("minimum_pixel_signal_to_noise", value, "per pixel", limit=3.0, note="source of the limit")
```

Use these rules:

1. Add the metric in the builder of the checkpoint that owns the stage. Metrics suited to each checkpoint are: atmospheric dispersion at the raw frame; per-pixel signal-to-noise and line width against wavelength at pre-processing; equivalent-width errors and reddening at processing; Gaia XP residuals at post-processing. The scatter of the wavelength zero points across a run is in the run-level summary below.
2. Take a limit from the module that defines it. If the limit does not exist yet, define it once, in `models/stellar_source.py` when it is a classification limit, and leave `limit` out until a validated value exists.
3. Keep the name unique within the checkpoint. The run summary keys its medians by name.
4. Pass `higher_is_better=False` for a quantity where smaller is better. Pass `limit_is_a_pass=False` when reaching the limit already counts as a failure.

A new metric needs no change to the models, the run summary or the generated TypeScript types. The roll-up and the generated types read the list as it is.

### The run-level summary

`runner.py` rolls the per-spectrum checkpoints up into `stage_quality_summary` on the summary's `spectroscopy_metrics` (`SpectroscopyPipelineQualityMetrics`). `summarize_stage_quality` in `post_processing/record_quality.py` builds it. It holds one `StageQualityRollup` per stage, in stage order:

- `spectrum_count`. How many spectra have a checkpoint for the stage.
- `failed_spectrum_count`. How many of them have at least one metric with `passed` equal to `False`. A spectrum counts once per stage.
- `metric_medians`. The median of each metric across the spectra that measured it. A metric that no spectrum measured is left out.

The runner reads each spectrum's checkpoints as plain dictionaries (`stage_quality_rows`). The summary is `None` for a run with no spectra.

`wavelength_scale_summary` on the same metrics (`WavelengthScaleSummary`, built by `summarize_wavelength_scale` in `post_processing/wavelength_scale.py` from the pre-processing checkpoints and the stars' names) holds the scatter of the wavelength zero points across the run. It counts only spectra whose offset the pipeline was sure enough to apply, less the outliers. An offset that was only measured is not reliable, and counting it in full made a run of faint spectra read as a wrong scale (48.8 Å over 16 Alcor spectra):

- `measured_count`, `applied_count` and `spectrum_count`. How many spectra had an offset measured, how many of those had it removed, and how many remain after the outliers are clipped. The clipping is `astropy.stats.sigma_clip` around the median, with the median absolute deviation as the spread (never less than the typical offset error), at `WAVELENGTH_SCALE_CLIP_SIGMAS` (3), and only with at least twice the minimum number of spectra.
- `unapplied_names` and `clipped_names`. The spectra left out because their offset was not applied, and those clipped. The gate's detail names the first five of each, so no warning is lost.
- `consistency_p_value`. The chance that offsets would scatter this much about their weighted mean if only their errors made them differ (a chi-square test, `scipy.stats.chi2`). A small value means the stars' zero points differ by more than the errors allow, and the gate's detail says so.
- `rms_before_correction_angstrom`. The root mean square (RMS) of the counted offsets before any correction.
- `rms_after_correction_angstrom`. The RMS of what is left: each counted spectrum's offset uncertainty, because a correction cannot be more exact than its measurement.
- `offset_saturation_correlation`. The Pearson correlation (from -1 to 1; how closely two quantities rise and fall together) between a spectrum's absolute offset and its zero-order saturated fraction, with `correlation_spectrum_count` spectra behind it. A value near 1 means the saturated zero orders cause the offsets. It is `None` with fewer than three spectra, or when either quantity does not vary. The correlation uses the absolute offset because saturation can pull the center either way.

The `wavelength_scale` gate fails when `rms_after_correction_angstrom` is over `WAVELENGTH_SCALE_LIMIT_ANGSTROM` (11 Å, one pixel of dispersion). The limit is a tuned value (design estimate). The gate is `not_checked` when fewer than three spectra have an applied offset left after clipping; its detail still names the spectra left out.

The `processing_quality` gate reads the processing checkpoint. It fails when more than `PROCESSING_QUALITY_MAXIMUM_FAILED_FRACTION` of the classified spectra fail a processing-checkpoint metric. That limit is 0.5 (50%) (design estimate). The gate is `not_checked` when no classified spectrum has a processing checkpoint, which includes a run with no spectra. A tie between neighboring subtypes does not count: like the `spectral_classification` gate, this gate fails on ambiguity between spectral classes only.

## Calibration tuning

`utilities/calibration_tuner.py` fits the one unknown in the instrument model, the distance from the grating to the sensor. That distance sets how many ångströms each pixel along the trail covers, so it fixes the whole wavelength scale. The tuner reads a frame of a star with known absorption lines (dark dips at fixed wavelengths; Vega, for example) and works in these steps:

1. Extract the star's spectrum with the normal pipeline and smooth it with a 5-sample running mean (`SpectrumCalibrator.apply_smoothing`). Only the tuner smooths; the pipeline itself never smooths a calibrated spectrum.
2. Find the dark valleys (absorption lines) in the smoothed spectrum:
   1. Divide the spectrum by a running median 101 samples wide (its continuum, the slowly changing brightness under the lines). A valley's depth is then a fraction of the continuum, so the same thresholds work for a spectrum of 3000 ADU (the camera's counts) or 3 ADU.
   2. Keep a valley only if its depth is at least 1% of the continuum (the search lowers this to 0.1% when fewer than three valleys pass) and at least 5 times the local noise. The noise is the median absolute deviation of what is left after the continuum is removed, scaled to a standard deviation.
   3. Keep the 12 deepest valleys. This caps the search in step 4, which tries every group of three: 12 valleys give 220 groups, and a noisy spectrum with 60 valleys gave about 34,000.
   4. Refine each valley's position to a fraction of a sample. A parabola through the lowest sample and its two neighbors gives the position of its lowest point, which is within 0.5 sample of the sample itself.
3. Look up where each valley sits. The tuner reads the position from `sample_distances_px`, the distance from the zero-order star, in pixels, that the pipeline recorded for each kept sample. It does not count samples from a fixed start, because the pipeline drops leading samples that are off the image or shorter than the camera's shortest wavelength. Counting from a fixed start would shift every valley by the number of dropped samples and bias the fitted distance. A refined position between two samples gets a distance between their two recorded distances.
4. Try every group of three valleys against the Balmer lines H-delta, H-gamma and H-beta (hydrogen lines at 410.17, 434.05 and 486.13 nm). For each group, solve for the grating distance that makes the grating equation, `wavelength = d * sin(arctan(x / L))`, match the three wavelengths. `d` is the spacing between grating lines, `x` is the position on the sensor, and `L` is the grating distance.
5. Keep the group with the smallest RMS error (the root of the mean squared wavelength error, in nanometers). The tuner raises an error when the best RMS error is above 10 nm. The report lists each line's pixel offset, calibrated wavelength and deviation in nanometers.
6. Save the fitted distance and the start of the spectrum to the camera's configuration, together with two checks: whether the camera needs the flare-mask extraction (see [What the pipeline does, in order](#what-the-pipeline-does-in-order)) and whether the extraction must stop short to stay on the image.

The tuner's accuracy is checked on synthetic frames with the Balmer lines at known positions, and once on Vega (partly measured).

## What the emission-line detector can see

An emission line is a bright bump at one wavelength, made by glowing gas (a nebula, or a star with hot gas around it). The detector is meant to find these.

- **False alarms and sensitivity.** The detector rarely reports a line that is not there, and it misses all but strong lines (partly measured).
- **How faint a spectrum it can use.** It runs on every spectrum that is kept, which is every one at a signal-to-noise of 7 or more, and the target star above the floor of 1.5. Below 7 it finds strong lines and misses weak ones, with few false alarms (partly measured).
- **What is stored.** For glowing gas the detector's rows go into the features table. For a star the detector only decides that it is not glowing gas and which lines are nebula light; the star's emission lines are measured as bumps by the absorption-feature test (side-band continuum, the spectrum's own control bumps, a 5% minimum height), so a cool star's natural hump is not read as emission, and each line has one row from that test (`build_features_table`). A spectrum too faint for the feature test keeps the detector's rows.
- **What it means.** A "not seen" from this detector means only that no strong line is there; it is built for a bright nebula such as M 57 (the Ring Nebula) and will pass a faint emitter.
- **Settings.** The thresholds are 5 error bars for detected and 3 for possible (partly measured).
- **The continuum.** Each line's continuum is fitted in a region around it (the line's box plus 6 resolution elements on each side), not over the whole spectrum, so the curved continuum of a hot star is not read as noise (partly measured). A point source is an emission-line source only when two lines or blends are detected, so a Be star with one detected line is not. A target the pipeline measured as extended (a wide trail) is glowing gas on one strongly detected line that is not hydrogen and not night-sky glow, such as [O III] (partly measured on M 57 only). The "e" in a type needs this detector to detect the same Balmer line that the feature test sees as an emission bump (partly measured).
- **Helium emission on a star.** A point-source star is tested for He I 5876 and He II 4686 emission as well as hydrogen. A bump counts only if it stands at least 30σ above the continuum on the samples' own errors, its peak is nearer the helium line than sodium D once the spectrum's own hydrogen shift is allowed for, sodium D is not itself seen, and the star's own measured type is hot (O, B or A for He I; O or B for He II). Forbidden lines stay off for a star (partly measured: one real line, Sheliak's He I).

## Settings

- **Extraction.** `use_flare_mask_extraction` (default `false`), `extraction_method` (default `"traced"`), `extraction_radius` (10 pixels in the fixed-box method) and `dispersion_start_px` (120 pixels in the flare-mask method) choose the extraction path. The extraction box, sky and clipping values are in the [pre-processing README](pre_processing/README.md#settings).
- **Resolution.** The trail-width figure of about 40 Å at 5000 Å and the fixed fallback of 45 Å are partly measured. The stored line-spread profile is partly measured.
- **Match limits.** `FIT_RMS_FLOOR` is 0.06 and `POOR_FIT_FACTOR` is 2.0 (both measured): a match is poor when it is more than twice the RMS expected from the floor and the spectrum's noise. `AMBIGUOUS_RMS_GAP` is 0.02 (measured). `DIFFERS_FROM_CATALOG_LETTER_STEPS` is 0 subtype steps, so the class letters must match (partly measured).
- **Calibration tuning.** The 5-sample smoothing, the 101-sample continuum window, the valley depth of 1% (down to 0.1%), the 5 times local noise, the 12 deepest valleys and the 10 nm RMS rejection are tuned values (design estimate).
- **Run gates.** The limits of the `wavelength_scale`, `processing_quality`, `zero_order_saturation` and `gaia_xp_agreement` gates are tuned values (design estimate). The other stages give the rest in their own Settings sections: [pre-processing](pre_processing/README.md#settings), [processing](processing/README.md#settings) and [post-processing](post_processing/README.md#settings).

## Quality outputs

A gate is a run-level pass-or-fail entry, as opposed to the checkpoints kept for each spectrum.

A run keeps one record per gate in the summary's `gates` (built in `post_processing/record_quality.py`, by `runner.py`). Each gate is `passed`, `failed` or `not_checked`; a gate that could not look is never recorded as passed. The tests in `test/post_processing/test_record_quality.py` give every gate input that must fail it.

| Gate | Fails when | Not checked when |
| --- | --- | --- |
| `spectra_extracted` | No star produced a spectrum | Never |
| `zero_order_saturation` | 0.1% or more of a zero-order image is saturated (design estimate) | No zero-order saturation was measured |
| `spectral_classification` | A star's best match is above its own limit (`POOR_FIT_FACTOR` times the expected RMS) (measured) or its gap to the best reference of another spectral class is below `AMBIGUOUS_RMS_GAP` (0.02 relative RMS) (measured). Ties between neighboring subtypes do not fail it; the detail reports "N of M classifications ambiguous at subtype level" | No star was given a type |
| `catalog_agreement` | A measured type has a different class letter from the catalog type (`DIFFERS_FROM_CATALOG_LETTER_STEPS`, 0 subtype steps) (partly measured) from the catalog type | No star had a catalog type to compare with |
| `feature_significance` | A star has a named feature with no verdict (too few control windows, or a spectrum too faint beside the line). A warning, expected on a thin spectrum | No star had its features tested |
| `resolution_measured` | Never | The resolution was assumed from the instrument design for every spectrum |
| `processing_quality` | More than 50% of classified spectra fail a metric of the processing checkpoint (design estimate) (see [Quality checkpoints](#quality-checkpoints)) | No classified spectrum has a processing checkpoint, including a run with no spectra |
| `gaia_xp_agreement` | The median absolute slope of observed / Gaia XP over the compared stars is above 3% per 1000 Å (design estimate) | Fewer than three stars were compared with Gaia XP |
| `wavelength_scale` | The RMS of the offset errors left after correction, over the spectra whose offset was applied (outliers clipped), is over 11 Å (one pixel of dispersion) (design estimate) | Fewer than three spectra have an applied offset |

`catalog_agreement`, `feature_significance` and `spectra_extracted` raise at the level of the run what would otherwise show only on a star's own record (a disagreement with the catalog, a named feature with no verdict), and flag a run with no spectra.

The counts behind the gates come from `spectrum_facts`.

### Quality measurements

Next to the summary and its gates, a run stores its numbers as quality measurements, one row for each metric declared in `metrics.py`. `spectroscopy_run_measurements` in `post_processing/record_quality.py` builds them and `record_spectroscopy_quality` stores them through the shared helpers in `pipelines/shared/quality/pipeline_measurements.py`. `runner.py` calls it after the gates are recorded. The gates and the summary are unchanged.

- Every row is about the run (subject level `run`) and carries the job id, the pipeline version, `origin = measured` and a time with a time zone. The caller supplies the time (`measured_at`); a run without it stores nothing and logs a warning.
- A number the run could not make is stored as `not_measured` with a reason, never as zero.
- A gate is stored as a self-check: its value, its outcome (`passed`, `failed` or `not_checked`) and its limit. A limit that follows from what the check is for (a count that must be zero, the one spectrum a run needs) is geometry. The saturation share, the failed-spectrum share, the wavelength-scale RMS and the Gaia XP limits are design estimates, stored with their register entry (`GATE_LIMIT_SOURCES` in `post_processing/record_quality.py`). None claims a validated data set.
- A failure while building or storing the rows is logged and never fails the run. A NaN or infinite number is stored as not measured with the reason "the value was not finite".
- The values are run-level, not stack-level: the runner does not say which stack it read. Each name ends with its unit; a stage metric adds the unit to the checkpoint's own name (for example `stage_raw_frame_streak_tilt_deg`).
- The summary keeps only the median of each checkpoint metric over the spectra, so the stage metrics are those medians. The per-star values stay in the star records. Yes/no verdicts (for example `wavelength_zero_point_applied`) and the failed-spectrum counts are not measurements.

### Run-level metrics

| Field | Unit | Limit (status) | High or low means | Read by |
| --- | --- | --- | --- | --- |
| `failed_spectrum_count` (of `spectrum_count`) | spectra | More than 50% of classified spectra at the processing checkpoint (design estimate) | High: more spectra fail a metric at that stage | `processing_quality` gate |
| `rms_before_correction_angstrom` | Å | None | High: a larger wavelength zero-point scatter before correction | Reviewers |
| `rms_after_correction_angstrom` | Å | 11 Å (design estimate) | High: a poor wavelength scale across the run | `wavelength_scale` gate |
| `offset_saturation_correlation` | correlation (-1 to 1) | None | Near 1: saturated zero orders cause the offsets | Reviewers |
| `metric_medians` | per metric | None | The median of each metric across the spectra that measured it | Reviewers |

## Where each piece lives

1. **[Pre-processing](pre_processing/README.md)** turns the raw image into a calibrated spectrum for each star and measures how good the raw data was.
2. **[Processing](processing/README.md)** finds things in that calibrated spectrum: what features it contains, what type of star it resembles, and what its own color is.
3. **[Post-processing](post_processing/README.md)** evaluates the result: it checks the result against what the pipeline already knew about the star and produces an overall trust score for the classification.

Each star's spectrum moves through all three stages in order. The pipeline stores the result of each stage on the star, so a reviewer can see the final classification along with the input quality and output trust score behind it. A quality checkpoint sits before the first stage and after each stage, so a reviewer can also see where quality was lost (see [Quality checkpoints](#quality-checkpoints) below).

- `metrics.py` is where this pipeline declares its quality metrics for the metric registry: the run totals of the summary, the median of every numeric checkpoint metric (`spectroscopy.stage_<stage>_<metric>`), the wavelength-scale and Gaia XP roll-ups, and one self-check metric for each gate (for example `spectroscopy.gate_wavelength_scale`). Yes/no verdicts are not measurements and are not declared. See [shared quality](../shared/quality/README.md).
- **Utilities** (`utilities/`) hold tools that are not part of processing a target's spectra:
  - `calibration_tuner.py` derives a camera's physical calibration ahead of time (see [Calibration tuning](#calibration-tuning)).
  - `registration_quality.py` checks how well a stack of spectral images aligned. It follows each frame's zero-order star (the star's undispersed image) and flags frames where that star jumps or fades. The stacking stage calls it after it stacks spectral frames (`check_spectral_registration_quality` in `pipelines/stacking/registration_records.py`), and `api/quality.py` exposes its outlier test and thresholds.
- The files at this folder's root drive a star or an image through the three stages above. They implement [How this runs in practice](#how-this-runs-in-practice), not a fourth stage:
  - `pipeline.py` holds `SpectroscopyPipeline`, which extracts and analyzes every star in one image. It measures the dispersion angle once per image, from the median of the 30 clearest trails, so one blended or bright trail cannot set it. The runner measures it from the bright dots before placing the stars and the extraction keeps that angle; it measures again only when the dots gave none. It reads the trails of the stars in a pool of worker processes (`workers_per_job`; one process when that is 1) and keeps the results in star order, so a pooled run gives the same spectra as a run in one process; the steps that need every trace run afterward. The same pool then makes each star's signal-to-noise check, wavelength zero point and analysis, again in star order; the catalog lookups (Gaia reddening, Gaia XP), the refraction correction (it reads the sky map) and the saving stay in the main process. `runner.py` starts the pool before it places the stars, so the workers start while the placement runs.
  - `runner.py` runs one image: it identifies the stars, runs the pipeline and builds the run summary.
  - `frame_analysis.py` (`analyze_frame_spectroscopy`) analyzes one frame for a target outside a full run and merges its stars into the catalog.
  - `record_and_flag_spectroscopy_stars.py` saves one image's stars to the catalog, removes the stack's stale spectrum records and flags shaky classifications. `runner.py` calls it.
- `pre_processing/spectral_frame_check.py` measures raw slitless-spectrum frames for `quality.frames.measure(kind="spectral")`, outside any run: the zero-order position, the trail's tilt and width, and the saturated patches along the spectrum. It finds the zero order with the stacking stage's point-source search, then its extended-target search for targets such as globular clusters, or accepts a position from the caller. It takes the saturation level from the camera profile (`shared/quality/saturation.py`) and records the level and its source in each result.
- `data/` holds the reference spectra, the instrument response, the line-spread profile and the extinction curve (see the [data README](data/README.md)).

## Limits

- **Second order.** The pipeline does not remove second-order light. It flags where it could matter. The 2% second-order figure is a tuned value (partly measured) and the 10% risky share is a design estimate. No run-level gate covers them.
- **Giants.** The reference ladder that sets the type holds dwarfs only, so a G or K giant reads about 3 to 8 subtypes late and an early F giant 2 to 5 early (measured on templates, suggestive on stars). The type does not name a luminosity class.
- **Emission lines.** The emission-line detector has no run-level gate. Its thresholds are tuned values (partly measured), and a faint emitter passes unseen.
- **Resolution.** One resolution element is about 40 to 150 Å, so neighboring subtypes look alike. A small gap between the best and second-best match means the data cannot choose between the two.
- **Dispersion angle.** One angle serves the whole field: the median of the 30 clearest trails' angles. Adding or removing one star moves it by at most 0.03 degree (0.3 px across a 630 px trail). A single trail's angle scatters by about 0.1 degree, and the angle may drift by up to 0.4 degree across 1,000 px of field, which the single angle does not follow (measured).
- **Color tilt of K stars.** A K star that looks too red or too blue against its template is not the instrument response's fault: the response fits F, G, A and cool dwarfs, and the K stars checked agree with Gaia XP while their catalog colors are redder than their catalog types (measured). Compare with Gaia XP before changing the response.
- **Reddening.** A star with no Gaia DR3 id gets no reddening lookup. For a star with Gaia's E(B-V), a copy of the spectrum is dereddened with it and classified again, and the record keeps that best type and its shift from the observed best type (`classify_with_gaia_reddening_removed` in `post_processing/compare_to_catalog.py`). These are catalog-based, since Gaia's value is used and none is fitted. The reported type always reads the observed spectrum.
- **Late names.** A star the library knows only by position (`FIELD_J...`) is named from the local Skiff and IAU catalogs, with no network call, when its record is read (`_star_records_of` in `runner.py`), so its catalog type is known for the comparison and the catalog curve. So is a strong star no catalog names yet, which the run stores by sky position (`_name_unidentified_stars_locally` in `pipeline.py`). The id is kept until the save.
- **Catalog curve.** The catalog reference curve is always on the main-sequence ladder: a catalog G8III is drawn with the G8V reference, and the label keeps the catalog's own type.

## Scope

The pipeline turns slitless spectroscopy images of stars into calibrated spectra, classifies each star, finds absorption and emission features, and compares the result with star catalogs and with Gaia XP spectra. It names stars from a normal image of the same field. It does not remove second-order light, and it gives no star name or catalog entry for a planet, the Moon or the Sun.

For exact behavior, read the code.
