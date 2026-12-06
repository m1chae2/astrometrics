# Differential photometry and light curve pipeline review guide

*Version 1.2 · 2026-10-15 · Status: current*

## Abstract

This document reviews the differential aperture photometry, ensemble normalization, variability and period-search pipeline (`astrometricslib.pipelines.photometry`).

Terms are defined in the [glossary](../../Glossary.md). This document also defines each term the first time it appears.

## 1. Overview and scientific objective

The [photometry pipeline README](https://github.com/m1chae2/astrometrics/blob/main/astrometricslib/pipelines/photometry/README.md) describes the code stage by stage.

**In plain words.** This pipeline measures how the brightness of each star in a field changes over a night or over many nights, and picks out the stars whose changes are real. A plot of a star's brightness against time is its light curve.

The difficulty is that the air changes too. Thin cloud, haze and a star sinking toward the horizon dim every star at once, often by more than the real changes. The main idea is to compare each star with a set of steady stars in the same image, the comparison stars. The shared dimming cancels in the ratio. Statistical tests then separate real variation from noise, and a period search looks for patterns that repeat.

The result is a light curve for every star, a list of candidate variable stars, any periods found, and a quality summary.

**Statement of need.** Time-domain photometry (brightness measurement repeated over time) measures how a star's brightness changes. It finds pulsating, eclipsing and rotating variables and planet transits (the small dip when a planet crosses its star). From the ground, cloud, haze and airmass (how much atmosphere the light passed through; 1 straight overhead) change every star's flux together. Differential photometry removes that shared change by dividing each star by an ensemble (a combined set) of constant comparison stars in the same frames.

A session here is the frames of one night (noon to noon) taken with the same gain setting and offset; the run uses only the frames of the requested filter. Each session has a reference frame: the first frame that has a sky map. The run's one star list comes from the stack's astrometry, not from a frame.

The diagram shows one run, top to bottom.

```mermaid
flowchart TD
    A["Frames in the requested filter (spectral frames left out)"] --> B["Group into observing sessions"]
    B --> C["Per run: one star list from the stack's astrometry, a sky map for every frame"]
    C --> D["Per frame: read capture time, place stars by the frame's map, find centers"]
    D --> E["Sum each star's light in a circle, subtract sky, estimate the error"]
    E --> F["Convert times to a common solar-system clock"]
    F --> G["Divide by a fixed set of steady comparison stars"]
    G --> H["Model the noise and score each star's variability"]
    H --> I["Pick variable candidates, limiting false positives"]
    I --> J["Merge sessions (two or more)"]
    J --> K["Label known variables from catalogs"]
    K --> L["Search for periods and test for false alarms"]
    L --> M["Quality gates"]
    M --> N["Quality summary"]
```

Section 3 gives the details: the solar-system clock is $\text{BJD}_\text{TDB}$ (Section 3.1), the error estimate is the CCD equation (Section 3.2), and the candidate tests are the chi-square, Stetson J, excess-scatter and q-value tests (Section 3.4). The quality summary is a `PhotometryQualitySummary` (Section 7).

## 2. Input requirements and FITS header specification

A FITS file (the standard file format for astronomy images) starts with a header: a list of named cards, each a keyword and a value, that describe the exposure. The table lists the cards this pipeline reads. The last column says what the pipeline does if a card is absent.

The filter comes from each frame's record, and the observatory site comes from the configuration. The target's sky position comes from the target record.

| FITS keyword | Requirement | Data type | Used for | When missing |
| --- | --- | --- | --- | --- |
| `DATE-OBS` | Mandatory (per frame) | `str` (ISO-8601, UTC) | Time the shutter opened. Turned into the light-curve time, mid-exposure BJD_TDB (a time measured at the solar system's center of mass; Section 3.1). | That frame alone is rejected with a reason; `capture_timestamps` fails. |
| `EXPTIME` (or `EXPOSURE`) | Recommended | `float` (s) | Exposure length. Gives the mid-exposure time and turns counts into flux per second. | 1.0 s is assumed. |
| `EGAIN` | Optional | `float` (e-/ADU) | Gain (e-/ADU): electrons per ADU (analog-to-digital unit, one camera count). Used for the flux errors when the camera profile has none. `GAIN`, the camera's gain setting, is a different number and is never read. | 1 e-/ADU is assumed; `flux_uncertainty` is not checked. |
| `RDNOISE` | Optional | `float` (e-) | Read noise (electronic noise added each time the sensor is read out). Used for the flux errors when the camera profile has none. | 0 e- is assumed. |
| `AIRMASS` (or `CENTAIRM`, `AIRM`, or altitude `CENTALT`, `ALTITUDE`, `ALT`) | Optional | `float` | Airmass (how much atmosphere the light passed through; 1 straight overhead). Used only by the optional ensemble airmass correction, which is off by default: the median trend of the comparison stars' normalized flux against airmass is removed from every star. No star's own flux is fitted against airmass. | 1.0. |

## 3. Mathematical and algorithmic formulation

This section follows a measurement from the time stamp, through the brightness of each star and its division by the comparison stars, to the tests that call a star variable and the search for a period.

### 3.1 Capture Time ($\text{BJD}_\text{TDB}$)

Earth moves around the Sun, so light from a star reaches Earth up to about 8 min earlier or later than it reaches the Sun. Times are therefore moved to the solar system's center of mass (the barycenter), where this effect vanishes.

`DATE-OBS` is the shutter-open time in UTC. The pipeline adds half the exposure, converts UTC to TDB (Barycentric Dynamical Time, a uniform time scale for the solar system), and adds the light-travel time to the solar-system barycenter for the target's direction (up to ±499 s). The result is the mid-exposure Barycentric Julian Date, $\text{BJD}_\text{TDB}$ (a day count measured at the barycenter).

With no site configured, the observer is placed at Earth's center. With no target position, no barycentric time can be computed, and the times stay as the UTC exposure-start times (not mid-exposure). The `capture_timestamps` gate quotes which time basis was used.

### 3.2 Centroid and aperture photometry

**Placing each star.** One star list serves every session. It holds the stack's matched stars, named by the stack's astrometry, and the Gaia stars that lie on a frame but outside the stack's trimmed area. Each frame gets its own sky map from the stack: the stack's registration record carries the frame's pixels onto the stack's sky map, and a frame the record lacks is fitted by matching its stars with the stack's. A star's sky position, through the frame's map, gives its pixel position in that frame. The star is then re-centered on its centroid (the brightness-weighted center of its light), unless it is too faint for a centroid. When the centroid is not trustworthy, the map's position is kept and the reason is recorded. A frame with no map is left out, with the reason, and no other way places the stars. Apertures are never rounded to whole pixels. All the stars of a frame are measured at once, on the CPU or on a graphics card, with the numbers of a loop that measures one star at a time.

**Measuring its light.** Aperture photometry sums the light inside a circle (the aperture) and subtracts the sky that falls in the same circle. The radius is a fixed 4 pixels for every star, not scaled to the star's width. The net flux is

$$F_\text{net} = \sum_{q \in \text{ap}} I_q - n_\text{pix} \bar{B} \tag{1}$$

where $I_q$ is the value of pixel $q$ in ADU (analog-to-digital units, raw camera counts), $n_\text{pix}$ the number of pixels in the circle, and $\bar{B}$ the median of a sky ring (annulus) from 7 to 12 pixels. Divided by the exposure, it becomes a flux in ADU per second.

**Its error.** The CCD equation adds up every noise source in electrons: the star's own photon noise, the sky, the read noise and the dark current. A large error compared with $F_\text{net}$ means a noisy measurement. In the symbols of the architecture paper's Equation (11), the 1σ error (one standard deviation) in ADU is $\sigma_{\text{ap}} / G$, where

$$\sigma_{\text{ap}}^2 = S_\star + n_\text{pix}\left(s_\text{sky} + \sigma_\text{rd}^2 + D\right)
  + \frac{n_\text{pix}^2}{n_\text{sky}}\left(s_\text{sky} + \sigma_\text{rd}^2 + D\right) \tag{2}$$

Here $G$ is the gain in electrons per ADU, $S_\star = G F_\text{net}$ the star's net counts, and $s_\text{sky} = G \bar{B}$ the sky per pixel, all in electrons. $\sigma_\text{rd}$ is the read noise (the electronic noise of reading the sensor). $D$ is the dark current per pixel (a signal the sensor builds up from heat); no source records it, so it is taken as zero. $n_\text{sky}$ is the number of sky pixels. The last term is the error of the sky level itself. This predicted noise is compared later with the scatter the light curves actually show (Section 3.4).

### 3.3 Differential ensemble normalization

**Choosing the comparison stars.** A fixed comparison set is chosen per session. Candidates are measured, unsaturated (not clipped at the sensor's maximum) and positive in every usable frame and not listed as variable. The brightest 2% are skipped, and the band reaches the brightest 30%. Candidates that scatter more than their errors allow are then dropped one at a time, worst first. Dropping stops when no candidate is out of line, or when only 5 remain. At most 20 are kept.

**The ensemble signal.** The symbols follow the architecture paper: $i$ is a star, $c$ a comparison star and $t$ the time of a frame. Each comparison star's flux is divided by its own mean over the session, so a ratio of 1 means "normal". The ensemble signal $L_\text{ens}(t)$ is the weighted average of those ratios in the frame at time $t$, scaled back to flux units by the mean of the comparison stars' session means. The average is inverse-variance weighted: each star counts in proportion to one over its squared fractional error, so precise stars count more than noisy ones. This is Equation (12) of the paper:

$$L_\text{ens}(t) = \bar{\mu}\,\frac{\sum_c w_c(t) \, F_c(t) / \mu_c}{\sum_c w_c(t)}, \qquad
w_c(t) = \frac{1}{\epsilon_c(t)^2}, \qquad
\sigma_\text{ens}(t) = \frac{\bar{\mu}}{\sqrt{\sum_c w_c(t)}} \tag{3}$$

Here $F_c(t)$ is the comparison star's flux (ADU per second), $\mu_c$ its session mean, $\bar{\mu}$ the mean of the $\mu_c$, and $\epsilon_c(t) = \sigma_{F,c}(t) / \mu_c$ its fractional error in that frame. $\sigma_\text{ens}(t)$ is the error of the signal, in ADU per second. $L_\text{ens}(t)$ is the flux of an "average comparison star" at time $t$: if the sky dims every star by 10% in one frame, it drops by 10% too.

**Normalizing a star.** A star's normalized flux is $\hat{F}_i(t) = F_i(t) / L_\text{ens}(t)$. A star as bright as the average comparison star has a normalized flux near 1. A comparison star is divided by the signal built from the other members only (leave one out), so its own changes never enter its divisor. The error combines the star's own error $\sigma_{F,i}(t)$ and the signal's error; either one being large makes the result noisy:

$$e_i(t) = \sqrt{\left(\frac{\sigma_{F,i}(t)}{L_\text{ens}(t)}\right)^2
  + \left(\frac{F_i(t) \, \sigma_\text{ens}(t)}{L_\text{ens}(t)^2}\right)^2} \tag{4}$$

Normalization needs at least 2 comparison stars. With fewer, the raw light curves are kept.

### 3.4 Variability indices and candidate rule

**Why several tests.** Every light curve scatters a little from noise alone. A variable star scatters more than its error bars allow, and its changes are smooth from one point to the next. Three indices each catch one of these signs.

**Units.** The indices are computed on each star's normalized fluxes $\hat{F}_i(t)$ (Section 3.3). Scatter is quoted in magnitudes (a logarithmic scale where a larger number means fainter; 1 mag is a factor of about 2.5). A fractional scatter $s_\text{frac}$ is $1.0857\,s_\text{frac}$ magnitudes, where $1.0857 = 2.5 / \ln 10$. A star's brightness is its instrumental magnitude $m_\text{inst} = -2.5 \log_{10} \bar{F}_\star$, with $\bar{F}_\star$ its mean raw flux in ADU per second: a magnitude on the camera's own scale, not calibrated to a catalog.

**The noise model.** A noise model gives the scatter a constant star of instrumental magnitude $m_\text{inst}$ shows in this field, $\sigma_\text{model}(m_\text{inst})$. It is the median measured scatter in brightness bins, so it includes noise the CCD equation leaves out (centroid jitter, flat-field errors). It needs at least 20 stars.

**The three indices.** In each, $\hat{F}_j$ is point $j$ of one star's light curve, $e_j$ its error, $\bar{F}_w$ the error-weighted mean of the points and $n_\text{pts}$ the number of points, as in the paper's Equation (13). When a star's errors are smaller than the noise model's scatter, they are scaled up to it, so a constant star gives the values below.

The reduced chi-square $\chi^2_\nu$ asks whether the points scatter more than their error bars allow. A value near 1 means noise only; well above 1 means extra variation:

$$\chi^2_\nu = \frac{1}{n_\text{pts}-1}\sum_{j=1}^{n_\text{pts}}
  \left(\frac{\hat{F}_j - \bar{F}_w}{e_j}\right)^2 \tag{5}$$

The Stetson J index asks whether neighboring points in time stray to the same side of the mean together. Noise gives $J$ near 0; a smooth real change gives a clearly positive $J$:

$$\delta_j = \sqrt{\frac{n_\text{pts}}{n_\text{pts}-1}}\,\frac{\hat{F}_j - \bar{F}_w}{e_j},
\qquad J = \frac{1}{n_\text{pts}-1}\sum_{j=1}^{n_\text{pts}-1}\operatorname{sgn}(P_j)
\sqrt{|P_j|}, \qquad P_j = \delta_j \, \delta_{j+1} \tag{6}$$

The excess scatter $E_\sigma$ compares the star's measured scatter (in magnitudes) with what the noise model expects for a star of its brightness. 1 means typical; 2 means twice the usual scatter:

$$E_\sigma = \frac{\sigma_\text{obs}}{\sigma_\text{model}(m_\text{inst})} \tag{7}$$

Eq. 6 is the single-band Stetson J (all points in one filter; Stetson also defines a version that pairs points taken in two filters), with consecutive pairs and unit weights (Stetson 1996, PASP 108, 851).

**Thresholds and score.** The thresholds on $\chi^2_\nu$ and $J$ are the field median plus 2.326 robust standard deviations. A robust standard deviation is 1.4826 times the median absolute deviation (MAD), a spread measure that a few variable stars barely move. For normal data it equals the standard deviation. 2.326 is the one-sided 99% point of a normal distribution, so a constant star clears a threshold by chance about 1% of the time. For $\chi^2_\nu$ the threshold is set on its logarithm, because its spread grows with its level. The threshold on $E_\sigma$ is fixed at 1.5.

The ranking score divides each index by its threshold, so a score above 1 means the star clears its tests. Without a high $J$, the score is capped at 1, so it cannot pass:

$$S_\text{rank} = \begin{cases}\min\left(\chi^2_\nu / \chi^2_\text{thr},\; E_\sigma /
E_{\sigma,\text{thr}}\right) & J > J_\text{thr}\\
\min\left(\chi^2_\nu / \chi^2_\text{thr},\; E_\sigma / E_{\sigma,\text{thr}},\; 1\right) & \text{otherwise}
\end{cases} \tag{8}$$

**Limiting false positives.** Testing thousands of stars makes some pass by chance. A star is a candidate when $S_\text{rank} > 1$ and its q-value is below 0.01. The chi-square false-alarm probability is the chance that noise alone gives a $\chi^2$ this large (the upper tail of the chi-square distribution with $n_\text{pts} - 1$ degrees of freedom). The Benjamini–Hochberg method turns these probabilities into q-values that control the false discovery rate (FDR): the expected share of false positives among the stars flagged. A q-value of 0.05 means about 1 in 20 such picks is expected to be noise.

**Small fields.** A field too small for a noise model falls back to a cutoff on the coefficient of variation (CV, standard deviation over mean). The cutoff is the typical CV plus a multiple of its spread, and never below 2%:

$$\text{CV}_\text{cut} = \max\left(0.02,\;
  \text{median}(\text{CV}) + 7.4 \times \text{MAD}(\text{CV})\right) \tag{9}$$

where MAD is the unscaled median absolute deviation (the median distance of the values from their median). 7.4 unscaled MADs are about 5.0 robust standard deviations (7.4 / 1.4826).

### 3.5 Period search

**Methods.** The target's star and the brightest stars are searched with a Lomb-Scargle periodogram and box least squares. Lomb-Scargle fits sine waves of many trial periods to unevenly spaced data and finds smooth cycles. Box least squares fits a flat-bottomed dip that repeats, and finds eclipses and transits.

**False alarms.** The false-alarm probability (FAP) $p$ is the share of block-shuffled copies of the light curve (the data cut into blocks and put back in random order, which destroys any real period) that do as well.

**The verdict ladder.** Each search result gets one verdict. From strongest to weakest:

1. "detected": FAP at most 0.01, with enough repeats (cycles, or dips) seen;
2. "possible": FAP at most 0.05 (a dip search also needs at least two dips);
3. "not detected".

A light curve too short to search gets "insufficient data" instead.

**Many searches.** Searching many stars raises the chance that one passes by luck. For $N_s$ independent searches, the chance that at least one reaches probability $p$ by luck is the family-wise false-alarm probability (Equation (15) of the architecture paper)

$$p_\text{corr} = 1 - (1 - p)^{N_s} \tag{10}$$

The Šidák correction holds that family-wise rate at the verdict limit $p_\text{lim}$ (0.01 for "detected"). Each search's $p$ is turned into $p_\text{corr}$ and judged against $p_\text{lim}$. That is the same as asking each search for $p \le 1 - (1 - p_\text{lim})^{1/N_s}$ (`family_wise_correction.py`). The correction can only lower a verdict.

**Enough shuffles.** A shuffle test with $N_\text{sh}$ copies cannot report a probability below about $1/(N_\text{sh}+1)$. With many searches, that floor can sit above the corrected limit, so no verdict could pass. Searches that need it are run again with more copies, up to 5000.

**Period checks.** Two period checks (Section 4.1) then test each "detected" or "possible" result. Each failed check lowers the verdict one step on the ladder. A check that could not run lowers nothing and marks the result "unconfirmed".

### 3.6 Cross-session merge and labels

With two or more sessions, each star's light curves are matched by sky position and merged (`batch.py`). Every session measures the same star list, so the sessions share almost all their stars. Each session keeps its own normalized level. Stars whose level changes between sessions become long-term candidates. Candidates are then labeled from SIMBAD (a database of named objects), Gaia DR3 (the Gaia space mission's third catalog) and VSX (the International Variable Star Index) as listed, not listed, or unknown (`known_variability_labels.py`).

### 3.7 Notation

Symbols follow the architecture paper's [list of symbols](../Astrometrics_Library_Architecture.md#appendix-a-notation). The table lists only the symbols this guide adds.

| Symbol | Meaning | Unit |
| --- | --- | --- |
| $F_\text{net}$ | Sky-subtracted aperture sum | ADU |
| $I_q$ | Value of pixel $q$ | ADU |
| $\bar{B}$ | Sky level per pixel, the median of the sky ring | ADU/px |
| $G$ | Gain | e⁻/ADU |
| $\sigma_{F,i}(t)$, $\sigma_{F,c}(t)$ | Uncertainty of the raw brightness of star $i$ and of comparison star $c$ | ADU/s |
| $\sigma_\text{ens}(t)$ | Uncertainty of the ensemble signal | ADU/s |
| $e_i(t)$ | Uncertainty of the normalized brightness of star $i$ | none |
| $s_\text{frac}$ | Fractional scatter | none |
| $m_\text{inst}$ | Instrumental magnitude | mag |
| $\bar{F}_\star$ | Mean raw brightness of a star | ADU/s |
| $\sigma_\text{model}(m_\text{inst})$ | Scatter of a constant star in the field's noise model | mag |
| $\sigma_\text{obs}$ | Measured scatter of a star | mag |
| $\delta_j$, $P_j$ | Normalized residual of point $j$, and the product of neighboring residuals | none |
| $J$, $J_\text{thr}$ | Stetson J index, and its threshold | none |
| $E_\sigma$, $E_{\sigma,\text{thr}}$ | Excess scatter, and its threshold | none |
| $\chi^2$, $\chi^2_\text{thr}$ | Chi-square, and the threshold on reduced chi-square | none |
| $S_\text{rank}$ | Ranking score of a candidate | none |
| $p_\text{lim}$ | Verdict limit on the corrected false-alarm probability | none |

## 4. Processing flow

`run_photometry_analysis` (`runner.py`) runs `PhotometryPipelineAdapter` through `run_pipeline`. `run_pipeline` (`pipeline_base.py`) calls the adapter's four methods in order. It skips `run` only when `process_input` returns a `Result` with `has_work=False`. After `validate_output` it stores the quality summary on the target and records the run's provenance.

- **Stage 1 (`process_input`).** Keeps frames in the requested filter, leaves out spectral frames, and groups frames with a capture time into sessions. With no frame or no session it returns `has_work=False`, and `photometry_work` fails.
- **Stage 2 (`run`).** Reads the stack's star identification and registration, makes the run's star list and a sky map for every frame, and measures the frames of all sessions with one pool of workers (or the graphics card). It builds one `VariabilityAnalyzer` per session, merges sessions, labels candidates, saves the stars that reach the light-curve floor (a rerun replaces the target's light curves), and runs the period search in a step whose failure cannot cost the light curves. A stack with no current identification is skipped before the stage starts.
- **Stage 3 (`validate_output`).** Fits the run's noise model and records the run gates from `photometry_run_gates`. The period checks were already recorded on each period result in stage 2. The package defines 12 run gates + 2 period checks. It then stores the run's counts, four run measurements and the gates as quality measurements next to the summary (`record_photometry_quality`).
- **Stage 4 (`to_result_dict`).** Returns run counts, the rejected frames, the short-term and long-term variable candidates and the cross-session match count.

### 4.1 Quality gates

A quality gate is an automatic test on a run. It passes, fails, or is "not checked" when the data it needs are missing. A failed gate is stored as a warning row, and the job's warnings list it so a person can look at it. The list below is read from the code when this guide is generated.

Run gates are recorded on the quality summary. Period checks are recorded on each period result.

| Gate | Role | Defined in | What it checks |
| --- | --- | --- | --- |
| `ensemble_frame_rejection` | run gate | `post_processing/record_quality.py` | Fails when at least `MINIMUM_ENSEMBLE_REJECTION_COUNT_TO_FLAG` frames and at least `MINIMUM_ENSEMBLE_REJECTION_FRACTION_TO_FLAG` of the frames were rejected as ensemble outliers (frames whose comparison-star level is out of line with the rest). |
| `capture_timestamps` | run gate | `post_processing/record_quality.py` | Fails when any frame was left out for a missing or unreadable capture time. The detail names the time basis of the light curves (Section 3.1). |
| `session_content` | run gate | `post_processing/record_quality.py` | Fails when a session produced no light curves. |
| `session_plate_solve` | run gate | `post_processing/record_quality.py` | Fails when a session has no sky map (pixel-to-sky map) for matching stars across sessions: its reference frame has none from the stack, or its map was called wrong. Not checked for a single session. |
| `photometry_work` | run gate | `post_processing/record_quality.py` | Fails when stage 1 found nothing to measure (no frame in the filter, or no frame with a capture time). |
| `comparison_ensemble` | run gate | `post_processing/record_quality.py` | Fails when a session has fewer than `MINIMUM_COMPARISON_STARS` comparison stars, a set that changes between frames, or comparison stars that scatter more than `MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED` times their predicted error. |
| `registration_corner_displacement` | run gate | `post_processing/record_quality.py` | Fails when a corner of the frame moves by more than `MAXIMUM_CORNER_DISPLACEMENT_PX` beyond that shift (95th percentile; a turned or rescaled field), or when more than `MAXIMUM_CENTROID_FALLBACK_FRACTION` of centroids (brightness-weighted star centers) were untrustworthy and fell back to the position the frame's plate solution gives. |
| `scatter_population` | run gate | `post_processing/record_quality.py` | Not checked when too few stars have a measured scatter, or too few to fit the noise model (expected scatter against brightness), so the variable-candidate cutoff is not reliable. |
| `variability_discrimination` | run gate | `post_processing/record_quality.py` | Fails when the variability score does not rank cataloged variables above unlisted stars (AUC against catalog labels: the chance that a random cataloged variable scores above a random unlisted star). Not checked with too few of either. |
| `detectable_amplitude` | run gate | `post_processing/record_quality.py` | Fails when a sinusoidal variable would need more than `MAXIMUM_DETECTABLE_AMPLITUDE_MAG` peak to peak to clear the run's noise, so the run is blind to smaller variables. |
| `flux_uncertainty` | run gate | `post_processing/record_quality.py` | Cannot fail. Reports the median per-point error. Not checked when the errors assumed a gain of 1 e-/ADU (electrons per camera count), because the camera's gain was unknown. |
| `target_crowding` | run gate | `post_processing/record_quality.py` | Fails when a neighbor with at least `CROWDING_NEIGHBOR_PEAK_FRACTION` of the target star's peak lies within the aperture radius plus `CROWDING_MARGIN_PX`, so the target's light curve may carry the neighbor's light. Not checked without a single target star. |
| `holdout_nights` | period check | `processing/period_checks.py` | Period check. Leaves each night out in turn and asks whether the period found from the other nights predicts it. A failure lowers the period verdict one level. |
| `alias_ambiguity` | period check | `processing/period_checks.py` | Period check. Fails when an alias of the best period (a false period created by observing only at night, once a day) is nearly as strong as the best peak. A failure lowers the period verdict one level. |

## 5. Tuned calibration parameters

These are the fixed limits and settings the pipeline uses. The live value is read from the code when this guide is generated. The status says how far real data back the value, with one of three labels:

- **Measured.** Chosen or confirmed from a measurement on real data.
- **Partly measured.** Backed by a measurement that is incomplete, such as synthetic (simulated) data only, one target or a small sample.
- **Design estimate.** Chosen by reasoning and not yet measured.

The labels are defined in the [validation register](../validation/index.md). Each label links to the register entry that holds the evidence: the data, the library calls, the result, and how to repeat the test on your own data. A design estimate links to the register's table of values not yet measured, which says how each one could be measured. The Notes column gives the reason for the value.

| Parameter | Live value | Status | Notes |
| --- | --- | --- | --- |
| `MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE` | `250` | Measured ([PHO-27](../validation/photometry.md#pho-27)) | Faintest light curve that is saved: the median of a star's flux over its flux error, times the square root of its usable frames, in at least one exposure group. Every star of the list is measured; only the stars at the floor are saved. |
| `MINIMUM_ENSEMBLE_REJECTION_FRACTION_TO_FLAG` | `0.25` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Share of frames rejected as ensemble outliers (frames whose comparison-star level is out of line with the rest) that fails the gate. |
| `MINIMUM_ENSEMBLE_REJECTION_COUNT_TO_FLAG` | `5` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Fewest rejected frames that can fail the gate, so one frame of a short run cannot. |
| Aperture radius | `4` px | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Radius of the circle in which a star's light is summed. Default of `measure_aperture_photometry`. It is fixed, not scaled to each star's width. |
| Sky annulus radii | `7` to `12` px | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Inner and outer radius of the sky ring (annulus) around each star, where the sky level is measured. |
| `MINIMUM_COMPARISON_STARS` | `5` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Comparison-star vetting stops at this size; fewer fails `comparison_ensemble`. Related entry: [PHO-01](../validation/photometry.md#pho-01). |
| `DEFAULT_MAXIMUM_COMPARISON_STARS` | `20` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Most comparison stars kept in the set. More stars lower the ensemble noise, but the extra ones are fainter, so the benefit shrinks quickly. Related entry: [PHO-01](../validation/photometry.md#pho-01). |
| `MINIMUM_STARS_FOR_NOISE_MODEL` | `20` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Fewest stars for a noise model (expected scatter against brightness): two brightness bins of 10 stars. With fewer, the CV cutoff (Eq. 9) picks candidates. Related entry: [PHO-06](../validation/photometry.md#pho-06). |
| `FALSE_DISCOVERY_LEVEL` | `0.01` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Largest Benjamini–Hochberg q-value a candidate may have (Section 3.4). The level journals usually ask for. Related entry: [PHO-07](../validation/photometry.md#pho-07). |
| `EXCESS_SCATTER_THRESHOLD` | `1.5` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Fixed threshold on the excess scatter (Eq. 7). A 50% excess, which the ordinary spread of a constant star's scatter (10 to 20% for 25 to 50 points) rarely reaches. Related entry: [PHO-06](../validation/photometry.md#pho-06). |
| `CALIBRATION_SIGMAS` | `2.326` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Robust standard deviations above the field median for the chi-square and J thresholds: the one-sided 99% point of a normal distribution. Related entry: [PHO-06](../validation/photometry.md#pho-06). |
| `DEFAULT_VARIABILITY_SIGMA_THRESHOLD` | `7.4` | Measured ([PHO-10](../validation/photometry.md#pho-10)) | Multiplier of the unscaled MAD in the CV cutoff (Eq. 9), about 5.0 robust standard deviations. Chosen to flag about the top 3% of stars. |
| `MAXIMUM_DETECTABLE_AMPLITUDE_MAG` | `0.3` mag | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | If the smallest detectable peak-to-peak amplitude (in magnitudes, a logarithmic brightness scale) is larger, the run is called blind to most variables. Most pulsating and rotating variables change by less than this. Related entry: [PHO-09](../validation/photometry.md#pho-09). |
| `MAXIMUM_CORNER_DISPLACEMENT_PX` | `1.0` px | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Largest shift of an image corner beyond the shift of the field's middle, from a turn or a change of scale between frames (95th percentile). Related entry: [PHO-04](../validation/photometry.md#pho-04). |
| `MAXIMUM_CENTROID_FALLBACK_FRACTION` | `0.2` | Design estimate ([photometry design estimates](../validation/photometry.md#design-estimates)) | Largest share of star measurements that may keep the frame map's position because the star's own centroid was refused. Related entry: [PHO-04](../validation/photometry.md#pho-04). |
| `MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED` | `5.0` | Partly measured ([PHO-02](../validation/photometry.md#pho-02)) | Largest ratio of the comparison stars' measured scatter to the scatter their error bars predict. Set between clear nights and a cloudy one. |

## 6. Degraded states and fallback pathways

1. **Sparse fields.** Below 20 usable stars there is no noise model. Candidates come from the CV cutoff of Eq. 9, and `scatter_population` is not checked. Below 10 stars with a scatter, the cutoff itself is called unreliable.
2. **Few comparison stars.** With fewer than 2, raw light curves are kept. With fewer than 5, `comparison_ensemble` fails.
3. **Missing or bad `DATE-OBS`.** Only that frame is rejected, with a reason. It is never given the computer's clock time instead.
4. **No site configured.** BJD_TDB is computed with the observer at Earth's center, and the time basis says so.
5. **Unknown gain.** Errors assume 1 e-/ADU. The fluxes do not change, but `flux_uncertainty` is not checked.
6. **Noisy runs.** `detectable_amplitude` reports how large a variable must be to clear the noise. A run that needs more than 0.3 mag is blind to most variables.

## 7. Quality summary data models

Every run saves a quality summary: a record of what the run measured and how each quality gate came out. Section 7.1 lists the fields every pipeline shares. Section 7.2 lists the measurements that belong to this pipeline. The tables are read from the data models in the code.

### 7.1 Pipeline execution envelope (`PhotometryQualitySummary`)

| Field name | Type | Description |
| --- | --- | --- |
| `pipeline_name` | `str` | Which pipeline made this summary (for example astrometry or photometry). |
| `pipeline_version` | `str` | Version number of the pipeline's processing rules. |
| `target_id` | `str` | Identifier of the target (the sky object being studied). |
| `target_session_ids` | `list[str]` | Identifiers of the observing sessions (usually one night each) used in the run. |
| `target_session_breakdown` | `list[astrometricslib.models.quality.quality_summary.TargetSessionContribution]` | For each session, how many frames it had and how many the run used. |
| `upstream_quality_summary_reference` | `str \| None` | Name of the pipeline that had to run first, if any. |
| `resolved_parameters` | `dict[str, Any]` | The settings the run actually used, after defaults were filled in. |
| `camera_profile` | `astrometricslib.models.applied_camera_profile.AppliedCameraProfile \| None` | The camera settings applied, such as the gain (e-/ADU) and the level at which pixels clip. |
| `quality_processing_applied` | `bool` | Whether the quality gates were run. |
| `gates` | `list[astrometricslib.models.quality.gate_result.GateResult]` | Every quality gate result: passed, failed or not checked. |
| `created_at` | `datetime.datetime` | Time the quality summary was made, in UTC. |
| `provenance_activity_id` | `str \| None` | Identifier of this run in the provenance record (the IVOA-standard log of which run made which data). |
| `upstream_entity_id` | `str \| None` | Identifier of the exact database record this run read as its input. |
| `photometry_metrics` | `astrometricslib.models.quality.quality_summary.PhotometryPipelineQualityMetrics` | The photometry measurements (Section 7.2). |

### 7.2 Domain scientific metrics schema (`PhotometryPipelineQualityMetrics`)

| Field name | Type | Description |
| --- | --- | --- |
| `catalog_matched_star_count` | `int` | Stars matched to a SIMBAD or Gaia DR3 entry. |
| `position_only_star_count` | `int` | Stars named only by their sky position. |
| `unresolved_star_count` | `int` | Stars with no catalog match whose sky position could not be worked out (as when the image has no pixel-to-sky map); not saved. |
| `stars_processed` | `int` | Number of stars whose light curves were saved: those that reach the light-curve signal-to-noise floor in at least one exposure group. |
| `stars_found` | `int` | Number of stars the run measured: the stack's named stars and the Gaia stars outside its area, counted once for the target. |
| `frames_processed` | `int` | Number of calibrated frames measured. |
| `rejected_frames` | `list[astrometricslib.models.quality.quality_summary.ExcludedFrame]` | Frames rejected because their comparison-star level was out of line with the rest. |
| `frame_ensemble_composition` | `list[astrometricslib.models.quality.quality_summary.FrameEnsembleComposition]` | For each frame, which comparison stars were used. |
| `variable_candidate_count` | `int` | Number of stars flagged as short-term variable candidates. |
| `light_curve_scatter_rms_mag` | `float \| None` | Median scatter (RMS, in magnitudes) of the light curves of non-variable field stars. |
| `cross_session_match_count` | `int` | Number of stars matched across sessions from different nights. |
| `noise_model_curve` | `list[astrometricslib.models.quality.quality_summary.NoiseModelPoint]` | The noise model: typical measured scatter (RMS) against instrumental magnitude (-2.5 log10 of the mean raw flux in ADU per second), in brightness bins. |
| `sessions_missing_wcs` | `list[str]` | Sessions with no plate-solved WCS (pixel-to-sky map). |
| `session_ties` | `list[astrometricslib.models.quality.quality_summary.SessionTieRecord]` | Quality metric attribute. |
| `session_scintillation` | `list[astrometricslib.models.quality.quality_summary.SessionScintillationRecord]` | Quality metric attribute. |
| `long_term_variable_candidate_count` | `int` | Number of stars flagged as long-term variable candidates. |
| `astrometry_identified_star_count` | `int` | Stars of the run's list that SIMBAD named (the stack's astrometry did the naming). 0 when SIMBAD could not be asked. |
| `sessions_with_reused_header_wcs` | `list[str]` | Sessions whose sky map came from the stack's solution (every session of a run). |
| `sessions_with_replaced_header_wcs` | `list[str]` | Sessions whose WCS (pixel-to-sky map) was worked out again. |
