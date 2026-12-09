# Spectroscopy processing

This stage finds things in a star's calibrated spectrum. Everything here takes a spectrum that pre-processing already cleaned up and works out what that spectrum shows about the star. "Cleaned up" means the camera's sensitivity, the instrument's tilt and the difference in the air's dimming between this frame and the standard star's frame are already removed (see the [pre-processing README](../pre_processing/README.md)).

Terms are defined in the [glossary](../../../../documentation/Glossary.md). This document also defines each term the first time it appears.

## What this stage does, in order

In plain words: a spectrum is a star's brightness at each wavelength. Its overall slope says how hot the star is (hot stars are bluer), and dark dips at fixed wavelengths (absorption lines, light absorbed by atoms in the star's outer layers) say which atoms are present and at what temperature. Bright bumps (emission lines) come from glowing gas. This stage reads those clues and names the spectral class on the O-B-A-F-G-K-M ladder (hottest to coolest, each letter split into subtypes 0 to 9). The Star Analyser 200 on the Apertura 75Q is too coarse to measure a subtype, so the reported type is the letter, with the subtype added only when the best reference clearly beats the second best, and an "e" when an emission feature is detected, or possible and deeper than `INCONCLUSIVE_MINIMUM_DEPTH`, and the emission-line detector detects the same Balmer line (`_shows_emission` in `spectrum_analysis.py`; `reported_spectral_type` in `spectral_classifier.py`; partly measured; see [SPE-41](../../../../documentation/library_design/validation/spectroscopy.md#spe-41)). The reference ladder holds dwarfs only, so a G or K giant reads about 3 to 8 subtypes late (partly measured; see [SPE-16](../../../../documentation/library_design/validation/spectroscopy.md#spe-16)). "Early" types sit at the hot end of the ladder and "late" types at the cool end, so "12 subtypes too late" means 12 steps too cool. Wavelengths are in ångströms (Å; 1 Å is 0.1 nm).

`analyze_spectrum` in `spectrum_analysis.py` runs steps 1 to 7 for every spectrum. The pipeline and `scripts/recompute_spectral_analysis.py` both call it, so the two cannot drift apart. Step 8 runs in `pipeline.py` after it.

1. **Check for a real signal.** A star too faint for the frames produces a "spectrum" that is just noise sitting on zero. The pipeline checks for this case before running anything else, because a classification or feature test still produces an answer for pure noise. That answer does not mean anything. A spectrum above that floor can still be too faint for an absorption line to show. Below a signal-to-noise of `MINIMUM_FEATURE_ANALYSIS_SIGNAL_TO_NOISE` (7 per resolution element, partly measured; see [SPE-31](../../../../documentation/library_design/validation/spectroscopy.md#spe-31)), the pipeline drops the spectrum after extraction (`_is_below_feature_limit` in `pipeline.py`) and never calls `analyze_spectrum` for it, so no classification, reddening lookup or Gaia download is spent on it. The run stores one notice with the count of dropped spectra (`spectroscopy.notice_stars_below_feature_limit`). The stack's target star and an extended target are never dropped. `analyze_spectrum` still holds the same limit, for a kept target star: it gets no absorption-feature detection and no classification, and the result says so. A spectrum with too few usable samples is skipped the same way: when `valid_fraction` (the share of the trail that was on the image and inside the camera's range) is below `MINIMUM_FEATURE_ANALYSIS_VALID_FRACTION` (0.25, partly measured; see [SPE-35](../../../../documentation/library_design/validation/spectroscopy.md#spe-35)), `analyze_spectrum` runs no feature test and no classification, because too few control windows are left to calibrate the p-values. The emission lines are still tested, and the star counts as not tested, not uncalibrated, so it does not turn the `feature_significance` gate red.
2. **Look for emission lines.** Every spectrum that reaches this step is tested. The pipeline looks for bright emission humps at the known wavelengths of named emission lines (`emission_line_detector.py`). It does this first because the classification must leave detected emission out of its comparison. When the catalog says the target is extended (a nebula or a cluster), the pipeline stops here: it reports the emission lines and gives no stellar type and no absorption-feature results, because the light is a whole object's, not one star's. An extended target made of emission lines is labeled as glowing gas.
3. **Look for named features.** The pipeline checks the spectrum at the known wavelengths of standard absorption features, such as the hydrogen series (the Balmer lines) and the Ca II H&K blend (two lines of ionized calcium), and asks at each one whether the dip is deep enough that noise alone is unlikely to have produced it. The answer is a p-value (the chance that noise alone gives a dip this strong; small means unlikely to be noise) and a verdict such as detected or possible. Two features closer together than the instrument can separate (the G band and H-gamma) find nearly the same dip. They share it whenever at least one is detected or possible. Both keep their verdicts, and each names the other in `blended_with`. When the star's type expects only one of the two lines (the G band is absent in a B star), `blend_owner` names it. A line whose continuum is too faint to measure gets the inconclusive verdict with a `reason`, not a depth, and so does a line with fewer than 20 control positions. The depth is the mean of the dip over the mean of the continuum (measured; see [SPE-42](../../../../documentation/library_design/validation/spectroscopy.md#spe-42)). Counts of significant features count such a dip once.
4. **Remove interstellar reddening, when the catalog gives it.** Dust between us and a star makes the star look redder than it is. When the star has a Gaia DR3 id (its number in the third data release of the Gaia satellite survey) and Gaia gives a color excess E(B-V) for it (how much redder dust has made the star, in magnitudes), the pipeline removes the reddening from the spectrum (see "Dereddening" below). Without an E(B-V), the pipeline classifies the spectrum as observed.
5. **Classify the star.** The pipeline compares the spectrum's overall shape, such as how steeply its brightness changes across colors and how strong its hydrogen lines are, against a library of reference spectra and reports the closest match as the star's likely spectral type. When step 4 ran, the pipeline classifies both the observed and the dereddened spectrum and reports the dereddened result. The score for each reference is its relative RMS (see "Quality metrics from the classifier" below). Lower is closer. The score is not a probability.
6. **Estimate the type from line strengths.** The pipeline measures a few spectral lines against the continuum next to each one and names the reference with the closest line strengths (see "Line-index cross-check" below). This estimate ignores the continuum slope. It does not change the type from step 5. It reports how far the two types are apart.
7. **Measure the spectrum's own color.** The pipeline measures the star's blue-versus-visual brightness ratio, its B-V color (in magnitudes, the logarithmic brightness scale; a larger B-V is redder), directly from the spectrum, independent of every other step in this stage. It measures the observed spectrum, because the catalog color it is later checked against is also reddened. Post-processing checks this measurement against the star's catalog color.
8. **Flag possible second-order contamination.** A grating sends a small amount of a star's blue light to a second position further along the sensor (the second order), where it lands on top of the star's own red light. For a hot star this can account for a meaningful share of the reported red brightness, so the pipeline flags the risk instead of ignoring it (`second_order_risk.py`). It computes this ratio after the analysis above, and nothing in steps 1 to 7 reads it.

`star_reddening.py` connects a star to the reddening driver for step 4: it reads the star's Gaia DR3 id and asks the driver for E(B-V).

## What this stage records about its input

`analyze_spectrum` stores the airmass extinction record that pre-processing produced in `SpectrumAnalysis.extinction_correction`. The record holds `is_applied` (true or false), `target_airmass` and `reference_airmass` (both unitless; airmass measures how much air the light crossed, 1 straight overhead), `curve_name`, and `reason` (why the correction was skipped, if it was). The analysis does not apply the correction itself. A reviewer reads the record to see whether the classifier compared a spectrum that was scaled to the standard star's airmass or one that was not. When the correction was skipped, a tilt of about 0.09 magnitudes between 4200 Å and 8000 Å per 0.35 airmass of difference can remain. That is as large as the gap between neighboring spectral types, so a skipped correction makes a classification less certain.

## Quality metrics from the classifier

The classifier scores every reference spectrum with one number, the relative RMS. RMS stands for root-mean-square difference. The classifier first scales the reference to the same overall brightness as the observed spectrum. It then takes the typical size of the remaining difference and divides it by the spectrum's average brightness. A relative RMS of 0.05 means a typical sample is off by 5% of the average brightness. Zero is a perfect match, and lower is closer. The score has no units.

The classifier reports three values built from these scores. None of them is a probability, and none is a verdict. The checks later in the pipeline compare them with their limits.

| Value | What it measures | Units | Who reads it |
| --- | --- | --- | --- |
| `classification_rms` | The best reference's relative RMS. | Relative RMS | The checkpoint 2 `classification_rms` metric, the `spectral_classification` gate, the star's `selfDeterminedSpectralTypeRms` field |
| `rms_gap_to_second_best` | The second-best reference's RMS minus the best one's. A large gap means the best reference clearly beats its neighbor. A gap of zero means a tie. It is a difference in RMS, not a probability. `None` when fewer than two references were compared. | Relative RMS | The `rms_gap_to_second_best` metrics at checkpoints 2 and 3, the star's `rmsGapToSecondBest` field |
| `rms_gap_to_next_class` | The RMS of the best reference whose spectral class letter differs from the best one's, minus the best RMS. For a G0V best match, the other class is the closest F, K or other reference. `None` when no other class was compared. It is a difference in RMS, not a probability. | Relative RMS | The `spectral_classification` gate, the checkpoint 2 `rms_gap_to_next_class` metric, the star's `rmsGapToNextClass` field |

The classifier also returns `ranked_types`, the list of every reference it compared, closest first. Each entry holds the type, its `rms` and its Pearson correlation (from -1 to 1; how closely the two spectra rise and fall together). The correlation is kept for comparison only, because it barely separates neighboring types.

A best match above `NO_GOOD_MATCH_RMS` (0.15) fails the `classification_rms` check. The classifier returns no verdict word for it. 0.15 sits between the scores of right and wrong matches on stars of known type (partly measured; see [SPE-16](../../../../documentation/library_design/validation/spectroscopy.md#spe-16)). A best match above `UNRELIABLE_MATCH_RMS` (0.45) gets no type at all, because the closest reference would only invent one (partly measured; see [SPE-17](../../../../documentation/library_design/validation/spectroscopy.md#spe-17)).

The limits `NO_GOOD_MATCH_RMS`, `UNRELIABLE_MATCH_RMS` and `AMBIGUOUS_RMS_GAP` are defined once, in `astrometricslib/models/stellar_source.py`, each with a docstring that states its unit and the measurement behind it. The classifier imports them and defines no limit of its own. A test (`test/test_threshold_single_definition.py`) fails if it does.

Neighboring rungs of the reference ladder sit only a few hundredths of RMS apart (measured; see [SPE-18](../../../../documentation/library_design/validation/spectroscopy.md#spe-18)). Real spectra often fit two neighboring rungs almost equally well, and interstellar reddening shifts the score by about as much as one rung. A small gap therefore means the data cannot choose between the two rungs, and the failed gap check reports that.

## Dereddening

Reddening and the difference between neighboring spectral types look alike at this instrument's resolution. Both tilt the spectrum, so the classifier cannot tell them apart from the spectrum alone (see the header of `spectral_classifier.py`). A catalog value of E(B-V) removes the ambiguity from outside the spectrum.

1. **Find the Gaia id.** `catalog_star_identity.gaia_dr3_source_id_of` (in `pipelines/shared/`) reads the star's stored `gaia_dr3_source_id`, which the star identifier fills from SIMBAD's list of names or from a Gaia match. Otherwise it looks for a `Gaia DR3 <digits>` name in the star's `id`, `name` or `target_ids`. The Gaia XP comparison uses the same function. A star with no Gaia id (the brightest stars are not in Gaia DR3) gets no reddening lookup.
2. **Ask the reddening driver.** Before the per-star loop, the pipeline calls `ReddeningDriver.prefetch_reddening` once with every Gaia id of the run, so the built-in driver asks Gaia in one batched query (see the drivers README). Then `ReddeningDriver.get_reddening` returns an E(B-V) and a note on where it came from. The built-in driver (`drivers/astroquery_gaia_reddening_driver.py`) reads Gaia DR3 `ebpminrp_gspphot`, the color excess E(BP-RP) in magnitudes (the same idea measured in Gaia's own blue and red bands), and divides it by 1.339 to get E(B-V). If that value is missing, it reads `ag_gspphot`, the dimming in Gaia's G band, and divides it by 2.740. Both ratios come from Casagrande and VandenBerg (2018, MNRAS 479, L102) for a typical star.

   A failed lookup is logged with its reason and the spectrum is classified as observed. A failed batch query costs one wait for the whole run. The run counts the stars that went without reddening and stores the notice `spectroscopy.notice_reddening_lookup_failed`, which appears in the job's warnings. Only a test replaces the driver, with `astrometricslib._internal.testing.astrometrics_with_drivers(..., reddening_driver=...)`.
3. **Remove the reddening.** `interstellar_extinction.deredden_spectrum` multiplies the spectrum by 10 to the power of 0.4 A(wavelength), where A(wavelength) is the dimming from the Cardelli, Clayton and Mathis (1989) law with R_V = 3.1 (the formula is in the module's docstring). The law gives how dust dimming changes with wavelength; R_V sets its shape, and 3.1 is the usual value for dust in the Milky Way.
4. **Classify twice.** `analyze_spectrum` classifies the observed and the dereddened spectrum. The reported type, its RMS scores and the candidates come from the dereddened spectrum. If the dereddened spectrum cannot be classified, the observed result stays.

The result keeps `SpectroscopyResult.reddening`: `ebv`, `ebv_source`, `gaia_source_id`, `observed_best_type`, `dereddened_best_type` and `type_shift_steps` (dereddened minus observed position on the O-to-M ladder, negative when dereddening gives a hotter type). The stored spectrum stays as observed.

**Evidence.** On the bundled templates (reference spectra), removing the known E(B-V) brings a reddened template back to its own type (partly measured; see [SPE-21](../../../../documentation/library_design/validation/spectroscopy.md#spe-21)). The catalog value is itself an estimate, so a real star improves by less than a template does.

## Line-index cross-check

**What and why.** The template fit leans on the spectrum's overall slope, which dust and calibration errors can tilt. Line depths measured against the brightness right next to each line do not depend on that slope, so they give an independent second opinion on the type.

`spectral_line_indices.py` estimates the type from six line depths. Each depth is how far the spectrum sits below a local continuum at the line, as a fraction of that continuum (the brightness the star would have without the line). The local continuum is the quadratic curve the feature detector uses (`spectral_feature_detector.measure_local_dip_depth`), so a smooth tilt cancels (partly measured; see [SPE-22](../../../../documentation/library_design/validation/spectroscopy.md#spe-22)).

| Index | Core window | What it tracks |
| --- | --- | --- |
| `h_beta` | 4861 Å, 25 Å either side or half a resolution element | Strongest at A0, weaker toward hotter and cooler stars. |
| `h_alpha` | 6563 Å, 25 Å either side or half a resolution element | The same shape as H-beta. It turns negative in late K and M stars. |
| `mg_b` | 5175 Å, 20 Å either side or half a resolution element | Rises through G and K stars. |
| `na_d` | 5893 Å, 20 Å either side or half a resolution element | Rises through K and M stars. |
| `tio_6200` | 6150 to 6250 Å | Titanium oxide band in M stars. |
| `tio_7100` | 7050 to 7150 Å | Titanium oxide band in M stars. |

The module measures the same indices on every main-sequence reference, blurred to the instrument's line spread. It divides each index by its spread (standard deviation) across the references and picks the reference nearest in that space (the smallest root-mean-square difference over the six scaled indices). The result is `SpectroscopyResult.line_index_classification`: `best_type`, `distance` (unitless, root-mean-square in spread units), `indices`, `template_fit_type` and `steps_from_template_fit`.

**Accuracy.** On the bundled templates, with each template left out of the references in turn (a leave-one-out test, which mimics a star whose exact type is not in the library), it lands within a few subtypes, and its worst miss stays inside the catalog-disagreement limit (partly measured; see [SPE-22](../../../../documentation/library_design/validation/spectroscopy.md#spe-22)).

At this resolution a hot B star and a mid F star have nearly the same line indices. The estimate is therefore a second opinion on the type, good to a few subtypes. It is not a replacement for the template fit, and it cannot separate the hot side of A from the cool side without the continuum.

## Equivalent widths and their errors

**What and why.** The pipeline needs a measure of line strength that does not depend on the instrument's blur, and an honest error on it.

The depth of a feature depends on how much the instrument blurred it. The equivalent width (EW) does not. It is the width, in ångströms, of a rectangle from zero up to the continuum that holds the same area as the line's deficit: the integral of `1 - F / C` over wavelength, with `F` the spectrum and `C` the continuum (the brightness without the line). A dip has a positive EW, and an emission bump a negative one. A Gaussian dip of depth `d` and standard deviation `s` has an EW of `d * s * sqrt(2 * pi)`.

For each named feature that the detector measures, the pipeline adds these keys to the feature's record, next to the depth fields (which stay as they were):

- `equivalent_width_angstrom`
- `equivalent_width_error_angstrom`
- `equivalent_width_window_half_width_angstrom`, how far the integral reached on each side of the feature

They are `None` when the spectrum carries no errors or the window is not covered.

**How it is measured.** The EW is measured at the center of the dip the detector chose. The integral runs over 1.5 times the line spread (`EQUIVALENT_WIDTH_WINDOW_LINE_SPREADS`; the width of the instrument's blur at that wavelength; partly measured; see [SPE-23](../../../../documentation/library_design/validation/spectroscopy.md#spe-23)) on each side. The continuum is the same quadratic the detector fits to the bands beside the feature. When the integration window is wider than the detector's inner band edge, which happens in the red where the blur is wider, the bands start at the window edge instead, so they never hold the line's own wings.

The error has two independent parts, added in quadrature (as a variance sum, the square root of the sum of squares):

- the sample errors inside the window, each scaled by the width of the sample and divided by the continuum;
- the error of the continuum fit, from the covariance of the fitted coefficients (how their errors move together), which the pipeline computes from the sample errors in the bands and propagates to the EW through the slope of the EW with respect to each coefficient.

When the band samples scatter about the fitted curve by clearly more than their errors say, the pipeline inflates the error. The reduced chi-square is the mean squared residual in units of the error bars: about 1 when the scatter matches the errors. For pure noise with `n` degrees of freedom it scatters about 1 with a standard deviation of `sqrt(2 / n)`. "Clearly more" means above `1 + 3 sqrt(2 / n)`, 3 of those standard deviations above 1. Then both parts of the error (the window's sample noise and the continuum fit) are multiplied by the square root of that reduced chi-square, because noise correlated along the spectrum makes a window sum scatter more than independent samples would. `equivalent_width.py` holds the details and its limits. The verdicts and p-values do not use the errors.

**Evidence.** On synthetic lines, the mean EW and the reported error match the truth and the scatter of many noise realizations; with the center chosen by the detector's best-dip search, a faint line's EW reads a few percent high (partly measured; see [SPE-23](../../../../documentation/library_design/validation/spectroscopy.md#spe-23)).

## Reduced chi-square next to the RMS

The RMS says how far a reference is from the spectrum, but not whether that distance is larger than the noise. The reduced chi-square answers that.

When the spectrum carries errors, the classifier gives every reference a second score: the reduced chi-square. It is the sum of the squared residuals, each divided by its sample's error squared, over the number of samples used minus one (for the fitted scale). It uses the same scale and the same samples as the RMS (it leaves out the atmospheric bands and the excluded windows), so it scores the residuals the RMS scores. A value near 1 means the reference fits within the noise. A value far above 1 means the mismatch is larger than the noise, which is the usual case for a bright star, because the references and the instrument response are not exact.

The score appears as `reduced_chi_square` in every `ranked_types` entry, and the classification result carries it for the best and the second-best reference by RMS as `reduced_chi_square` and `second_best_reduced_chi_square`. The ranking, the decision and every threshold still use the RMS alone.

## What this stage produces

This stage produces a likely spectral type, the reddening correction behind it (when there was one), a line-strength estimate of the type, the features found or not found at each expected wavelength, a second-order-contamination risk flag, and the spectrum's own measured color. It attaches all of these to the star for post-processing to evaluate.

## Settings

- **Match limits.** `NO_GOOD_MATCH_RMS` is 0.15, the gap between correct and wrong matches on stars of known type (partly measured; see [SPE-16](../../../../documentation/library_design/validation/spectroscopy.md#spe-16)).
- **Ambiguity gap.** `AMBIGUOUS_RMS_GAP` is 0.02, the smallest RMS distance between two neighboring templates on the reference ladder (measured; see [SPE-18](../../../../documentation/library_design/validation/spectroscopy.md#spe-18)). A smaller gap means the spectrum cannot prefer one rung over its neighbor even by the margin a perfect match to the closest-spaced pair would show.
- **Disagreement limit.** `DIFFERS_FROM_CATALOG_SUBTYPES` is 20 subtype steps, two whole letter classes, such as B to F. It sits above the ordinary misses of real stars and of the line-index estimate on the templates (partly measured; see [SPE-19](../../../../documentation/library_design/validation/spectroscopy.md#spe-19) and [SPE-22](../../../../documentation/library_design/validation/spectroscopy.md#spe-22)).

**Second-order figures.** The risk metric assumes that second-order light is at most 2% of the first-order brightness at half the wavelength. The 2% is the largest value seen when fitting stored spectra, so it is an upper bound and not a measured amount (partly measured; see [SPE-26](../../../../documentation/library_design/validation/spectroscopy.md#spe-26)). A wavelength is called risky when that 2% could add 10% of its own brightness, that is, when the star is at least 5 times brighter at half the wavelength. The 10% is about where an added signal starts to change a spectrum's shape visibly (design estimate; see [spectroscopy design estimates](../../../../documentation/library_design/validation/spectroscopy.md#design-estimates)). The two second-order metrics have no limit because neither figure is validated.

## Quality metrics

`assess_processing_quality.py` judges this stage's results on their own, before the catalog comparison, and returns a `StageQualityCheckpoint` for the `processing` stage. It reads the classification, the feature tests, the synthetic color, the emission lines and the second-order ratio, and changes none of them. For an unclassified spectrum the classification and color metrics have no value, and the checkpoint carries the `unclassified` flag.

| Field | Unit | Limit (status) | High or low means | Read by |
| --- | --- | --- | --- | --- |
| `classification_rms` | relative RMS | `NO_GOOD_MATCH_RMS` (0.15), lower is better (partly measured; see [SPE-16](../../../../documentation/library_design/validation/spectroscopy.md#spe-16)) | How far the best reference spectrum is from this spectrum. | The `spectral_classification` gate; reviewers |
| `rms_gap_to_second_best` | relative RMS | none (reported only) | How much closer the best reference is than the runner-up. Below `AMBIGUOUS_RMS_GAP` (0.02) the subtype is uncertain. That is common at this resolution, so this metric has no limit and fails nothing at this checkpoint or in any run gate. Checkpoint 3 gives the same gap a limit and raises its `subtype_ambiguous` flag when it is below `AMBIGUOUS_RMS_GAP` (see the [post-processing README](../post_processing/README.md)). | Reviewers |
| `rms_gap_to_next_class` | relative RMS | `AMBIGUOUS_RMS_GAP`, higher is better (measured; see [SPE-18](../../../../documentation/library_design/validation/spectroscopy.md#spe-18)) | The same gap to the best reference of another class letter. A small gap means the class is uncertain. | The `spectral_classification` gate |
| `synthetic_colour_measured` | flag | 1, higher is better | 1 when the pipeline measured a B-V color from the spectrum. | Reviewers |
| `synthetic_b_minus_v` | magnitude | none | The B-V color measured from the spectrum. | Reviewers |
| `significant_feature_count` | features | none | How many named features have a detected or possible verdict. Two names that share one dip count once. | Reviewers |
| `best_feature_p_value` | probability | none | The smallest feature p-value (the chance that noise like this spectrum's gives a feature this strong). Lower is stronger. | Reviewers |
| `inconclusive_feature_count` | features | none (reported only) | How many named features got no verdict: too few control windows (`MINIMUM_CONTROL_POSITIONS`; partly measured; see [SPE-24](../../../../documentation/library_design/validation/spectroscopy.md#spe-24)) to measure the noise, or a spectrum too faint beside the line to measure a depth. The note gives the split. Control windows are other positions along the spectrum where the feature detector runs the same dip test, to learn how strong a "feature" this spectrum's noise alone produces. Common on a thin spectrum. | The `feature_significance` gate; reviewers |
| `second_order_risky_fraction` | fraction | none | The share of samples where second-order light could add a tenth (10%) of the signal. | Reviewers |
| `second_order_max_blue_to_red_ratio` | ratio | none | The largest ratio of the brightness at half a wavelength to the brightness at that wavelength. | Reviewers |
| `emission_lines_detected` | lines | none | How many named emission lines or blends have a detected verdict. The `emission_line_source` flag marks two or more. | Reviewers |
| `ebv_used` | magnitude | none (reported only) | The color excess E(B-V) the pipeline removed from the spectrum before classifying. The note names the catalog and the conversion. No value when the star has no Gaia DR3 id or Gaia gives none. | Reviewers |
| `dereddening_type_shift_steps` | subtype steps | none (reported only) | How many steps on the O-to-M ladder the best type moved because of dereddening (ten steps to a letter class). A large shift means the observed color was mostly dust. No value without an E(B-V). | Reviewers |
| `index_vs_template_type_steps` | subtype steps | `DIFFERS_FROM_CATALOG_SUBTYPES` (20), lower is better (partly measured; see [SPE-19](../../../../documentation/library_design/validation/spectroscopy.md#spe-19)) | The distance between the type that the six line indices point to (see [Line-index cross-check](#line-index-cross-check)) and the template-fit type. 20 steps is the limit used for two types that disagree. | `slope_and_lines_disagree` flag |
| `median_equivalent_width_relative_error` | fraction | none | The median of the equivalent-width error over its size, for features with a detected or possible verdict. | Reviewers |
| `hbeta_equivalent_width_angstrom`, `halpha_equivalent_width_angstrom` | Å | none | The equivalent width of each Balmer line (positive for a dip). The note holds its error. | Reviewers |
| `best_template_reduced_chi_square` | reduced chi-square | none | The chi-square per degree of freedom of the best reference by RMS, using the per-sample errors. Near 1 means a fit within the noise. It decides nothing. | Reviewers |

The processing flags are `unclassified`, `emission_line_source`, `second_order_risk` and `slope_and_lines_disagree`. The last one marks a spectrum whose `index_vs_template_type_steps` is above its limit: the continuum slope and the line strengths point to different types.

The `processing_quality` run gate counts the spectra in which any of these metrics fails. The [pipeline README](../README.md) describes the checkpoint record and the run-level summary.

## Signal-to-noise at the classifying lines, and the class gap

**At the lines.** A subtype rests on a few lines and bands, so a whole-spectrum signal-to-noise says little about it. `line_window_signal_to_noise` in `spectral_line_indices.py` takes the signal-to-noise of the brightness summed over one resolution element (the width the instrument cannot resolve below) at each sample inside the core of each line index (H-beta, H-alpha, Mg b, Na D and the two TiO bands). It keeps the median per line, skips a line whose core touches an atmospheric band, and returns the median over the lines. It uses the measured line spread when there is one. The pipeline stores it as `snr_at_classifying_lines` in checkpoint 1. For each line it takes the stretch within 6 resolution elements of the line (`LOCAL_HALF_WIDTH_ELEMENTS`), leaves out the atmospheric bands, and reads `estimate_spectrum_signal_to_noise` on it. That puts the value on the scatter scale, the same scale as the class-gap table. The extractor's per-sample variance would read about five times higher. Higher means the lines are better measured (partly measured; see [SPE-30](../../../../documentation/library_design/validation/spectroscopy.md#spe-30)).

**Class gap against signal-to-noise.** `class_gap_calibration.py` degrades stored spectra of high signal-to-noise with white noise, classifies each copy with `classify_spectral_type`, and records the gap to the next class and to the second-best reference at each signal-to-noise. `class_gap_table` makes the table, `class_gap_for_snr` reads the stored one (`data/class_gap_against_snr_zwo_asi_533mm_pro.json`, one file for each camera; it returns `None` and a reason when the camera, definition version, ambiguity threshold or estimator does not match, or the file does not read), and `scripts/calibrate_class_gap_against_snr.py` rebuilds it. A level is reached where at least half of the cases (`REACHED_SHARE`) have a gap of at least `AMBIGUOUS_RMS_GAP` at that value and every higher one, on the grid 3, 5, 8, 12, 20 and 30 (`DEFAULT_SNR_GRID`; design estimate; see [SPE-D25](../../../../documentation/library_design/validation/spectroscopy.md#design-estimates)). When no value passes, the verdict is `CONFIDENCE_LIMITED`, "confidence-limited at this resolution": the classifier's own gap stays under the limit, which says nothing about whether the classes can be told apart. Each row also carries the share of copies that keep the spectrum's own undegraded class, and 16 to 84 percent intervals. The uncertainty comes from resampling star fields, not spectra. The noise is white, so the table says what noise alone does (partly measured; see [SPE-30](../../../../documentation/library_design/validation/spectroscopy.md#spe-30)).

**Where the label limits are stored.** Each feature and each emission line keeps its statistics and its label, but not the limit that made the label. The limits are the same for every entry in a spectrum. The pipeline and `scripts/recompute_spectral_analysis.py` store them once, as `detection_label_limits` on `SpectroscopyResult`, with the register id of each detector. Rows saved before this record existed load with it empty. No limit and no label changed.

## Files

- `spectrum_analysis.py` holds `analyze_spectrum`, which runs steps 1 to 7.
- `spectrum_signal.py` checks for a real signal.
- `emission_line_detector.py` finds emission lines.
- `spectral_feature_detector.py` tests named absorption features. Features that share a window share one set of control measurements, and the continuum fit calls the same least-squares routine as `numpy.polyfit` without its overhead, so the detector gives the same numbers in about 40% of the time.
- `detection_label_limits.py` builds `DetectionLabelLimits`, the limits behind the labels with their register entries, from the detectors' own constants: features (partly measured; see [SPE-24](../../../../documentation/library_design/validation/spectroscopy.md#spe-24)) and emission lines (partly measured; see [SPE-25](../../../../documentation/library_design/validation/spectroscopy.md#spe-25)).
- `star_reddening.py` and `interstellar_extinction.py` look up and remove interstellar reddening.
- `spectral_classifier.py` compares the spectrum with the reference spectra.
- `spectral_line_indices.py` estimates the type from six line depths and gives the signal-to-noise at those lines.
- `class_gap_calibration.py` builds and reads the class-gap table.
- `equivalent_width.py` measures equivalent widths and their errors.
- `synthetic_colour.py` measures the spectrum's own B-V color.
- `second_order_risk.py` flags possible second-order contamination.
- `assess_processing_quality.py` builds checkpoint 2.

For exact behavior, read the code.
