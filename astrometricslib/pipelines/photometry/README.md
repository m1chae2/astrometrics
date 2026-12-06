# Photometry pipeline

The photometry pipeline measures how bright stars are in a series of frames and checks whether any of them change brightness over time. That second part is called *variability*, and a star that changes brightness in a real way is a *variable star*.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This document also defines each term the first time it appears.

## Terms used here

- **Frame.** One camera exposure file.
- **Session.** In this pipeline, a *session* is the frames of the target taken on one observing night (noon to noon, local time) with the same camera gain setting and offset. The offset is the camera's constant added to every pixel so that noise below zero is still recorded. A change of filter or exposure time does not start a new session (`pipelines/shared/target_sessions.py`).
- **Differential photometry.** *Photometry* is the measurement of a star's brightness. A single star's measured brightness changes from frame to frame for reasons that have nothing to do with the star: thin cloud, haze, small tracking errors. Those changes hit every star in the frame at once. *Differential photometry* divides each star's brightness by the brightness of other stars in the same frame, so the shared changes cancel and the star's own changes remain.
- **The comparison ensemble.** The stars used for that division form the *comparison ensemble* (or comparison set): up to 20 steady, well-measured stars per session. A star that SIMBAD, VSX or Gaia DR3 lists as variable is left out. The answers are read from the library's stored catalog answers before the choice, so a catalog outage does not let a known variable in, and the log gives the number left out by catalog. Their combined, weighted brightness is the yardstick for every other star.
- **The light curve.** A *light curve* is one star's brightness listed against time, one point per frame. Each point carries an error bar (its 1σ uncertainty, the size of the random scatter expected from one measurement to the next).
- **Variability indices.** A *variability index* is one number that summarizes how much a light curve wanders, compared with what noise alone would give. The pipeline uses three of them and flags a star only when all three agree.
- **Period search.** A *period search* looks for a pattern that repeats at a fixed interval, such as a pulsating star or the regular dip of an eclipse.
- **Plate-solved.** Matched to a star catalog, so each pixel has a known sky position.
- **Magnitude (mag).** The astronomers' logarithmic brightness scale, `-2.5 log10(flux)`. A larger magnitude is fainter, and a change of 0.01 mag is about 1% in brightness.
- **CV.** The *coefficient of variation*: a light curve's standard deviation divided by its mean.
- **MAD.** The *median absolute deviation*: the median distance of a set of values from their median, a measure of spread that a few wild values cannot inflate. 1.4826 times the MAD estimates the standard deviation for normally distributed data.
- **CV cutoff.** The fallback rule for fields too small for a noise model (fewer than 20 usable stars). A star is flagged when its CV is above the field's median CV plus 7.4 times the MAD of the field's CVs, and never below 0.02 (see [The CV-only flag on the library](#the-cv-only-flag-on-the-library)).
- **Noise model.** In this document, *noise model* always means the measured curve of how much scatter a constant star of each brightness shows in this field. The noise the camera's physics predicts for one measurement is the *predicted noise* (see [Uncertainties](#uncertainties)).
- **Variability score.** One number per star built from the three indices (see [Deciding which stars are variable](processing/README.md#deciding-which-stars-are-variable)). It is above 1 only when all three indices pass their thresholds.
- **Frame map.** The map from a frame's pixel positions to sky positions. Photometry builds it from the stack's sky map and registration record, and places every star through it (see [Frame maps](pre_processing/README.md#frame-maps)).
- **Star list.** The one list of stars that a run measures in every frame of every session. It comes from the stack's astrometry (see [Star list](pre_processing/README.md#star-list)).
- **Percentile.** The 95th percentile is the value that 95% of the measurements fall below.
- **ADU.** The *analog-to-digital unit*: one step of the stored pixel value.

## What the pipeline does, in order

**Why it is hard.** Faint stars are noisy, so a rule that simply picks the stars with the most scatter picks mostly faint stars. A field also holds hundreds or thousands of stars, so some constant stars will look variable by chance. The pipeline therefore compares each star with constant stars of the same brightness, and corrects its false-alarm chance for the number of stars tested.

1. **Collect the frames.** The pipeline looks at every frame taken of a target and groups them into sessions. It leaves out frames taken through a spectroscopy filter, since measuring a star's total brightness does not make sense on a dispersed spectrum image (a frame where each star is spread into a spectrum trail). It also leaves out the frames the stack set aside (clouded, trailed or off the field), which sit in an `_excluded` folder. Stacking's frame quality is the source of truth for what a bad frame is, so photometry never measures a raw frame a second time to judge it (`pre_processing/skip_set_aside_frames.py`). It moves no file. Each skipped frame and its reason is listed in the job's warnings, one warning for each night. A night where every frame is skipped is left out. Clouded frames used to remove the comparison stars of the whole night (see the note under [Change between sessions](#change-between-sessions)).
2. **Measure each star's brightness, frame by frame.** This step lives in `pre_processing/`.
   - *Find the stars.* Astrometry is the core layer: photometry reads its results and never runs it. Before the stage starts, the stage runner checks that the imaging stack's astrometry result is current and solved, and that the stack's star identification file is current. When it is not, photometry is skipped, not failed: `stages_skipped["photometry"]` gives the reason `needs astrometry on the current stack: <why>; run processing.astrometry.run(target, stack) first`. When the target has no stack, or `stack=` names a lone solved image that is no stack of the target, the reason is `needs a stack with current astrometry: <why>; run processing.astrometry.run(target, stack) on a stack first`. The job lists the reason as a warning (`photometry.notice_needs_astrometry`) and the log has one INFO line (`tasks.missing_astrometry_reason`). One star list serves the whole run: the stack's matched stars with their catalog names, plus the Gaia stars that lie on a frame but outside the stack's trimmed area (see [Star list](pre_processing/README.md#star-list); partly measured, see [PHO-28](../../../documentation/library_design/validation/photometry.md#pho-28)). Stars are placed from their sky positions, never from the stack's pixel numbers.
   - *Place each star in each frame.* Each frame gets its own sky map from the stack, not from a new plate solve (see [Frame maps](pre_processing/README.md#frame-maps)). The star's sky position, through the frame's map, gives its pixel position in that frame, so a drift, a turn or a change of scale of the field is followed. A frame with no map gets no measurements: it is left out, listed in the run's excluded frames with the reason, and the log carries a warning that the job lists. No other way places the stars. The first frame that has a map is the session's reference frame. When fewer than half of its 100 brightest detections lie on a listed star, the session's sky map is called wrong, the log carries a warning, and none of that session's stars are saved (design estimate; see [PHO-D40](../../../documentation/library_design/validation/photometry.md#design-estimates)).
   - *Measure the light.* It measures all the stars of a frame at once (`pre_processing/batch_aperture_photometry.py`; on an NVIDIA graphics card with CuPy installed, `gpu_aperture_photometry.py`). The numbers equal those of a one-star loop (partly measured; see [PHO-29](../../../documentation/library_design/validation/photometry.md#pho-29)). It re-centers each bright star on its own brightness-weighted centroid (the average pixel position, weighted by pixel brightness). A star that is too faint for its own centroid is measured at the position the frame's map gives. It measures how much light the star collected in a circle at that exact position (the aperture), and records that as one point in the star's brightness history. Each point also gets its 1σ uncertainty (see [Uncertainties](#uncertainties)). It flags the point as saturated when 0.1% or more of the aperture's pixels reach the camera's saturation level (see [Saturated points](#saturated-points)).
   - *Time-stamp the point.* The time of that point starts from the frame's `DATE-OBS` header (the capture time written into the image file). The pipeline converts it to the middle of the exposure in BJD_TDB, a time scale that removes the effect of Earth's motion around the Sun (see [Times](#times)). A frame with no readable `DATE-OBS` is rejected, not given the current time.
3. **Compare stars against each other.** A single star's raw brightness bounces around from frame to frame for reasons that have nothing to do with the star itself: clouds, changing air quality, small changes in tracking. To remove that noise, the pipeline picks one fixed group of up to 20 steady comparison stars per session. They are bright but not the very brightest, unsaturated in every frame, not listed as variable by a catalog, and checked for constancy. The pipeline builds a weighted average of their brightness for each frame and divides every star's brightness by it. It first adds the scintillation term to every point's error (see [Scintillation](#scintillation)), so the weights see it. It then drops any frame that still looks wrong after that correction: one whose signal is an outlier against the whole night and also against its neighbors in time, so a slow drift of the signal (a drift out of focus) keeps its frames and a cloud does not (partly measured; see [PHO-26](../../../documentation/library_design/validation/photometry.md#pho-26)). It does not fit a star's own brightness against airmass (how much atmosphere the light passed through; 1 straight overhead, larger toward the horizon). This step lives in `processing/` (`comparison_ensemble.py` chooses the group).
4. **Decide which stars are actually variable.** Once brightness is corrected, the pipeline fits the field's noise model. It then measures three indices per star:
   - excess scatter over the model (how many times noisier the star is than a constant star of the same brightness);
   - reduced chi-square against the star's errors (the average squared distance of the points from their mean, in units of their error bars; about 1 for a constant star);
   - the Stetson J index of correlated change (positive when neighboring points tend to move in the same direction, as they do in a real slow change).

   It combines the three into one variability score, which is above 1 only when all three pass their thresholds. It flags a star as a possible variable when its score is above 1 and its q-value is below 0.01. The q-value is the false discovery rate (FDR) at which the star would just be flagged: the expected share of false alarms among all stars flagged at that level (see [False-alarm probability](#false-alarm-probability)). This also lives in `processing/`, which gives the definitions and the thresholds. The score's AUC against catalog labels (the chance that a cataloged variable gets a higher score than an unlisted star; 0.5 is chance, 1 is perfect) is reported under [What the variable-star flag can see](#what-the-variable-star-flag-can-see).
5. **Look for repeating patterns.** A period is a repeating pattern in brightness over time, such as an eclipsing binary star (two stars that pass in front of each other) or a transiting planet (a planet that crosses its star's face). The pipeline searches for a period in only a few stars: the target's own star and the 10 brightest other stars with enough data points (`MAXIMUM_BRIGHTEST_STARS_FOR_PERIOD_SEARCH` in `batch.py`) (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)). Each search takes several seconds, so a field of thousands of stars cannot all be searched; any other star can be searched on request. The searches weight each point by its uncertainty and measure time in BJD_TDB days when the star has them. The stars are searched side by side on a few threads, and each search seeds its own random numbers, so the answers do not depend on which finishes first. This also lives in `processing/`.
6. **Judge how much to trust the results.** Two separate quality records run alongside the steps above. One records how good the raw data behind a star's brightness history was (`pre_processing/`). The other records how far each star's CV sits from the field's CV cutoff, and builds the run's gates (`post_processing/`). The [post-processing README](post_processing/README.md#two-rules-and-which-one-the-margin-describes) explains when that margin describes the actual variable-star decision.
7. **Combine sessions.** When a target has more than one session, the pipeline first puts every session on one brightness scale, then matches up the same stars between sessions and combines their brightness histories into one longer record (partly measured; see [PHO-14](../../../documentation/library_design/validation/photometry.md#pho-14)). Every session measures the same star list, so the sessions of a target share almost all their stars. The first part is the *tie to the field* (see [Change between sessions](#change-between-sessions)): each later session is multiplied by one factor found from the stars it shares with a reference session. The pipeline then measures how much each star's level differs between sessions, which can reveal slower changes that a single session would miss.

## Which light curves are saved

Every star of the stack's star list is measured, so that the sessions are tied through the stars they share. A light curve is saved only when its light-curve signal-to-noise reaches 250 in at least one exposure group of one session (`MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE`; measured, see [PHO-27](../../../documentation/library_design/validation/photometry.md#pho-27)). The floor was found on curves normalized with a stand-in for the comparison ensemble, and the entry says it will be rechecked on stored curves. The signal-to-noise of a group is the median of a star's flux over its flux error across the group's frames, times the square root of the frames that gave a usable point. The run's result counts the stars it measured (`starsFound`) and the stars it saved (`starsProcessed`); the difference is the measured stars that were not saved. A rerun replaces the target's saved light curves: the earlier light curves of stars that were not saved again are removed, and only database rows change. A group of 9 frames or fewer cannot be judged by the period search, so a star that reaches the floor only in such a group is saved and gets no search.

## Saturated points

A saturated point is a measurement in which the star's brightest pixels hit the camera's maximum value. The flux of such a point no longer follows the star's brightness. It reads too low, and it looks like a dip or a flat top. So the pipeline takes these points out of a star's light curve (`VariabilityAnalyzer._remove_saturated_points` in `processing/`). It does this before it normalizes the star and before any statistic or period search reads the light curve. The comparison stars were already chosen from stars that never saturate, so this affects the target star and the other stars of the field.

- Every list of the light curve loses the same points (times, fluxes, errors, airmasses, BJD_TDB times), so the lists stay lined up. The removed points are not kept in the lists.
- `saturatedPointsRemoved` counts the removed points for each star. When sessions are combined, the counts add up.
- A star saturated in every frame keeps its record, with no points and a `lightCurveWithheldReason` that says why. A star left with only a few points gets no scatter figure and no period verdict, as any short light curve does.
- The run logs one warning with the totals, so the job's warning list shows the removal. The run also stores two counts: `photometry.saturated_points_removed_count` and `photometry.stars_with_saturated_points_removed_count`.
- The star's `saturated_fraction` in its input quality counts the removed points against all the points it was measured at.

The flag level and the 0.1% share are design estimates, and the removal has no real-data check yet (see [PHO-D36](../../../documentation/library_design/validation/photometry.md#design-estimates)).

## Uncertainties

Every flux (the light a star delivered, after the sky is subtracted) comes with a 1σ uncertainty (one standard deviation), so a later step can weight a point by how well it was measured.

- `fluxErrors` goes with `fluxes`, in ADU per second. It is the CCD-equation error plus a scintillation term (see [Scintillation](#scintillation)).
- `fluxesNormalizedErrors` goes with `fluxesNormalized`. It has no unit. It combines the star's own error with the error of the comparison-star level it was divided by (`1 / sqrt(sum of weights)` for the weighted mean).
- `fluxesDetrendedErrors` goes with `fluxesDetrended`. It has no unit. `fluxesDetrended` equals `fluxesNormalized`, and its errors equal the normalized errors, unless the optional ensemble airmass correction is on (see [Airmass](processing/README.md#airmass)). The pipeline never fits a star's own flux against airmass.

### Where the error comes from

A camera's noise has a few known sources: the random arrival of light (photon or shot noise, which grows as the square root of the count), the electronics that read each pixel (read noise), and the sky glow under the star. The CCD equation (the noise budget of a camera sensor) adds them up. It gives the variance (the error squared) of the flux, in electrons:

`variance = F + n_pix (S + RN^2 + D) + (n_pix^2 / n_sky) (S + RN^2 + D)`

`F` is the star's net counts, `S` the sky counts per pixel, `RN` the read noise, `D` the dark current per pixel (signal the sensor makes by itself from heat), `n_pix` the number of pixels in the circle, and `n_sky` the number of pixels in the sky ring. All of these are in electrons except the pixel counts. The code converts the result back to ADU with the camera's gain (electrons per ADU) and divides by the exposure time, the same way it stores the flux. The code takes the dark current as zero, and the equation assumes the frame has had its bias level (the fixed offset the camera adds) removed.

### Faint stars

A star near the noise can measure at or below zero in a frame. The pipeline keeps that value, with its error, in every list and step:

- The raw `fluxes` and `fluxErrors` hold the measured number, which can be negative. The normalized and detrended fluxes are the same number divided by the comparison level, so they can be negative too.
- The mean, the coefficient of variation, the indices, the period and dip searches, the session merge and the plots use every finite point. A point at or below zero is never dropped. A star whose mean is not above zero has no coefficient of variation or indices, because both are fractions of the mean; that is a recorded absence, not a lost point.
- A magnitude is `-2.5 log10` of a flux, so it exists only for a flux above zero. The instrumental magnitude of a star comes from its mean raw flux, and is empty when that mean is not above zero. The magnitude error uses only the points above zero. The amplitude of a folded light curve leaves out the points at or below zero and reports how many usable points remained (see [target amplitude](processing/README.md#noise-model-schedule-and-target-amplitude)).
- A star near the frame edge has no measurement. Its flux and error are 0, and the comparison step treats it as missing, not as a measured zero.

### Gain and read noise

**Where the numbers come from.** The gain and read noise come from the camera's profile, then from the frame's `EGAIN` and `RDNOISE` header cards. The profile keeps one entry for each camera setting (gain setting, offset and binning) in its `sensor_noise` list (`models/camera_profile.py`), and a frame uses the entry for its own setting. One exception: a frame that is not cut off at zero may use the entry of the same gain setting and binning at the nearest other offset, because the offset changes neither gain nor read noise. The reference frame counts as not cut off when at most 20% of its pixels are exactly zero (`CLIPPED_FRAME_ZERO_FRACTION`; partly measured, see [STK-22](../../../documentation/library_design/validation/stacking.md#stk-22)), and the result says it used another offset (`DetectorNoise.offset_fallback_note`). The offset rule is a design estimate (see [STK-D27](../../../documentation/library_design/validation/stacking.md#design-estimates)). Any other frame whose setting has no entry gets nothing from the profile, and the result records why (`DetectorNoise.profile_gap_reason`). The code never uses the `GAIN` card, because many cameras write a gain setting there and not electrons per ADU.

**When nothing gives them.** The code assumes 1 electron per ADU and no read noise, and the light curve records that in `errorsAssumeUnitGain` and `errorsAssumeZeroReadNoise`. With a wrong gain the errors have the right shape but the wrong size. The `flux_uncertainty` gate reports the median error in magnitudes (`1.0857 x error / flux`; 1.0857 is 2.5 / ln 10, which turns a small fractional error into magnitudes) and whether the gain was assumed.

**The ASI 533MM Pro's numbers.** The shipped example config holds a gain of 0.783 e-/ADU and a read noise of 3.8 e- for gain setting 0, offset 10 and 1x1 binning (partly measured; see [PHO-03](../../../documentation/library_design/validation/photometry.md#pho-03)). The gain is in electrons per stored ADU. The sensor is 14-bit and the files are 16-bit in steps of 4, so it is a quarter of the datasheet's value in sensor ADU. A gain of 3.6 e-/ADU, a datasheet figure for the sensor's own 14-bit ADU, is wrong for these files and makes the error bars about 2 times too small.

**The Nikon D5300's numbers.** The shipped example config holds a gain of 0.237 e-/ADU and a read noise of 1.70 e- for ISO 800, offset 0 and 1x1 binning, in raw 14-bit ADU (measured; see [PHO-22](../../../documentation/library_design/validation/photometry.md#pho-22)). The library has no flat or bias frames at ISO 200, so that ISO has no entry, and a frame taken at it gets nothing from the profile.

**The 5 times limit.** `MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED` is set between clear and cloudy real fields (partly measured; see [PHO-02](../../../documentation/library_design/validation/photometry.md#pho-02)). A ratio far above it means patchy cloud or tracking loss, which dividing by the ensemble cannot remove. Before the scintillation term, the predicted errors of the bright comparison stars ran well below their scatter (a ratio of about 2 on the M 57 night). With the term the ratio sits near 1 for stars of every brightness on that night (see [Scintillation](#scintillation)). The limit of 5 was set on errors without the term, so it is still a loose limit.

### Scintillation

The CCD equation has no term for scintillation, the twinkling of a star in the moving air. For a bright star it is the largest noise, so the error was too small. On a real M 57 night the brightest unsaturated stars scattered about twice what their errors said, by 3 to 5 mmag.

Each session therefore adds one term to the error of every point, in quadrature (the square root of the sum of squares). The term is `k x Y x flux`. `Y` is Young's prediction for the frame, from the telescope's aperture, the exposure, the airmass and the site height (`scintillation_relative_noise` in `processing/noise_budget.py`). `k` is a number found for each session:

1. The pipeline chooses the session's comparison stars with the CCD-only errors.
2. It compares each comparison star with the weighted mean of the others in every frame. The scatter beyond what the CCD errors allow, fitted against `Y`, gives `k` (`processing/scintillation_term.py`). Points beyond 5 standard deviations are left out first.
3. It needs at least 5 comparison stars and 20 frames. It keeps `k` between 0.5 and 3. Outside that range the fit is more likely a cloud than the air, so the nearest end is used.
4. With too little data, `k` is 1.5, the factor that Osborn and others (2015) found between Young's formula and measured scintillation. With no known aperture, no term is added.
5. The term is added to every point's error. The comparison stars are then chosen and weighted again with the larger errors. This is one pass, so the final comparison set can differ a little from the one that measured `k`.

`k` takes in whatever else adds white scatter to bright stars, so it is the size of the whole excess and not only of the air. The configuration's site height is 0 when unknown, which makes Young's formula about 12% too large for each kilometer of the real height. The measured `k` absorbs this. The fallback factor does not, so a session on the fallback is slightly too noisy until the site height is set.

Each session keeps a record in `sessionScintillation`: Young's prediction, the `k` that was fitted and the one that was used, the term in millimagnitudes, the number of stars and frames, and why the value is not "measured" when it is not. The run stores `photometry.scintillation_coefficient`, `photometry.scintillation_term_median_mag` and `photometry.scintillation_not_measured_sessions_count`.

On the M 57 field the term brought the bright stars' errors to their measured scatter (a ratio of 1.0 for a 60 s session and 0.8 to 0.95 for a 30 s session on the fallback; partly measured; see [PHO-17](../../../documentation/library_design/validation/photometry.md#pho-17)). The minimums and the range are design estimates (see [PHO-D38](../../../documentation/library_design/validation/photometry.md#design-estimates)).

**Checked against Siril.** On one M 13 session, Siril's aperture photometry with the same circle, ring and gain gave the same fluxes and the same bright-star scatter, and the faint stars scattered about 16% more than their errors predict (partly measured; see [PHO-23](../../../documentation/library_design/validation/photometry.md#pho-23)). Siril's per-frame plate solutions place the stars where the earlier frame-to-frame drift tracking did, to a median of 0.06 pixels (partly measured; see [PHO-24](../../../documentation/library_design/validation/photometry.md#pho-24)). Photometry no longer plate-solves frames: the frame maps come from the stack, and a star's centroid agrees with its mapped position to a median of about 0.2 px (partly measured; see [PHO-31](../../../documentation/library_design/validation/photometry.md#pho-31)).

The noise-model record (`photometry.model_noise_*`) works out the sky term from the saved errors. It takes the scintillation term out first, so scintillation is counted once. The variability indices use the larger errors as the floor of the expected scatter, so a bright constant star is less likely to be flagged. The expected scatter is the larger of the field's noise curve and the star's errors, so nothing is counted twice.

A light curve stored without errors has empty error lists, and the searches then run without error weights (see [Looking for repeating patterns](processing/README.md#looking-for-repeating-patterns)).

## Times

`timestamps` keeps the moment the shutter opened, in UTC, as written in `DATE-OBS`. `timeBjdTdb` holds, for each timestamp, the middle of the exposure as a Julian Date (a running count of days) in BJD_TDB (Barycentric Julian Date in Barycentric Dynamical Time), in days.

**Why it matters.** Light from a star reaches Earth earlier or later depending on where Earth is in its orbit. BJD_TDB takes the time light would arrive at the center of mass of the solar system (the barycenter), so the date of an event does not depend on where Earth is in its orbit. The shift is up to about 8 min, and a 300 s exposure shifts the time by another 150 s. `pre_processing/observation_times.py` does the conversion with astropy.

The conversion needs two inputs:

- The sky position of the target: the target's own right ascension and declination (the sky's longitude and latitude), or, when the target has none, the reference point of the session's reference-frame plate solution. One position serves the whole field, which keeps the error under a few seconds for a field of about 1°.
- The observatory, from `latitude`, `longitude` and `elevation` in the `[Observatory.Location]` section of the configuration. Without them, the code takes the observer at Earth's center, which changes each time by under 25 ms, and `timeBasis` says so.

`timeBasis` is one of three sentences: `BJD_TDB, mid-exposure`, the same with "observer taken at Earth's center (no site configured)", or `UTC start, no BJD_TDB (target position unknown)`, where `timeBjdTdb` is empty. The `capture_timestamps` gate quotes the run's least exact basis. The period searches use `timeBjdTdb` when a star has one value per timestamp, and the UTC timestamps otherwise.

## Change between sessions

Within a session, a star's normalized flux is its flux divided by a weighted mean of the session's comparison stars, so it has no units (the exact definition is in [The signal and the normalized flux](processing/README.md#the-signal-and-the-normalized-flux)). The pipeline picks the comparison stars separately for each session, and each session keeps the same stars for every frame. Two sessions can therefore use different comparison stars, and a difference in a star's level between them can come from the comparison stars and not from the star.

**The tie to the field.** Before the sessions are joined, each session is put on the scale of one reference session (`session_tie.py`, called from `_match_and_merge_across_sessions` in `batch.py`). The reference session is the one with the most measured stars; when several tie, the earliest. For every other session the pipeline pairs its stars with the reference session's stars by sky position. A pair is a *tie star* when:

- both sessions have at least 5 normalized points for it and a median above zero (the same minimum the change search uses);
- no saturated point was removed from it in either session;
- no catalog lists it as variable;
- neither session flagged it as a possible variable.

The star's median normalized flux in the reference session, divided by its median in this session, is its ratio. When the two sessions share no comparison star, every constant star gives about the same ratio. The *tie factor* is the median of the ratios, found in their logarithms, with ratios beyond 3 robust standard deviations clipped and the median found again until none is clipped. The session's `fluxesNormalized`, `fluxesDetrended` and their errors are then multiplied by the factor (the errors too, so a point's signal-to-noise ratio does not change). The raw `fluxes` in ADU per second never change.

*Why this is safe for a real variable.* The factor is the middle of the ratios of hundreds of other stars (86 to 409 on M 57). One star that really faded cannot move that middle, and if its ratio is far from the rest it is clipped. So the star's own change stays in the joined record, and only the shared offset of the two comparison ensembles is removed. Scaling a session to one star's own median, by contrast, would remove its change, and the tie never does that.

*How sure the factor is.* The record keeps the number of tie stars, the robust spread of their ratios and the uncertainty of the factor (1.2533 times the spread over the square root of the number of stars). The change search adds that uncertainty, as a share of the level, to the expected error of the session's median. The uncertainty is not added to each point's error, because it is the same for every point of the session and so is not independent noise.

*When there are too few tie stars.* A session needs at least 20 tie stars (`MINIMUM_TIE_STARS`; design estimate, see [PHO-D37](../../../documentation/library_design/validation/photometry.md#design-estimates)). With fewer, or with no sky map for the session's reference frame, the session is left untied: its levels are joined as measured, its summary says `untied`, the run logs a warning with the reason (so the job lists it), and the change search skips the session, so no between-session amplitude is reported for it as if it were comparable. The pooled `coefficientOfVariation` of a star seen in an untied session still includes the difference between the two scales.

The merge across sessions (`batch.py`, `_merge_light_curves`) then rescales nothing. It joins the sessions in time order, for both `fluxesNormalized` and `fluxesDetrended`. The airmass detrend runs on one session at a time and keeps the session's mean level, so the joined detrended values keep each session's trend removal and each session's tied level. Every statistic of the joined record (`coefficientOfVariation`, `meanFlux`, the variability indices and the period searches) reads the tied values.

The merge joins `fluxErrors`, `fluxesNormalizedErrors`, `fluxesDetrendedErrors` and `timeBjdTdb` the same way. The merge drops an array that only one session has, because it cannot be paired with the merged timestamps. The merged flags say "assumed" if either session assumed.

The merge keeps the worst case of the crowding fields (`_merged_crowding`). A star crowded on any night stays `crowded`. `nearestNeighborDistancePx` and `nearestNeighborFluxRatio` come together from the night with the closest neighbor, so they still describe one neighbor. `maskedSkyFraction` is the largest of the nights. `crowded` is `null` only when no night recorded it.

**A session with no comparison stars.** When a session has fewer than two usable comparison stars, its light curves keep raw flux. Raw flux follows the sky's clearness and the airmass, so it cannot be joined with another night's normalized flux. The runner then drops that session's variable candidates. When another session was normalized, it also leaves the session out of the merge, so its stars are not saved by this run. When no session was normalized, the raw sessions are merged as before, but no change between sessions is searched for. Each such session is named in the `photometry.notice_session_without_comparison_stars` row, with the number of stars left after each rule of the choice (see [Quality outputs](#quality-outputs)). The usual cause is cloud that takes about half the stars from many frames, so no star has a flux in every frame.

The merge also records one `sessionSummaries` entry per session on the light curve.

| Field | Meaning |
| --- | --- |
| `sessionId` | The session the entry describes |
| `pointCount` | Usable (finite) normalized points in the session; a point at or below zero counts |
| `medianNormalizedFlux` | The star's median normalized flux in the session (no units) |
| `normalizedFluxScatter` | 1.4826 times the MAD of the star's normalized flux in the session (no units) |
| `comparisonStarCount` | The number of comparison stars per frame (the same for every frame) |
| `ensembleMedianFlux` | The median, over frames, of the comparison signal (ADU per second) |
| `comparisonStarIds` | The ids of the session's comparison stars |
| `comparisonScatterMag` | The scatter of the comparison stars' own normalized light curves, in magnitudes (median over the set of `2.5 log10(1 + CV)`) |
| `comparisonRejectedCount` | The candidates the constancy check dropped plus the stars left out for being listed as variable |
| `tieStatus` | `reference`, `tied` or `untied` (see the tie to the field above) |
| `tieFactor` | The factor the session's normalized levels were multiplied by (no units); `null` unless `tied` |
| `tieUncertainty` | The uncertainty of the factor as a share of the level (0.02 is 2%); `null` unless `tied` |

`medianNormalizedFlux` and `normalizedFluxScatter` are the values after the tie. The run's quality summary also keeps one `sessionTies` record per session: `sessionId`, `referenceSessionId`, `status`, `factor`, `uncertainty`, `spread`, `tieStarCount` and `reason`. The run stores `photometry.sessions_tied_count`, `photometry.sessions_untied_count` and the worst `photometry.session_tie_spread_worst_fraction`.

`identify_long_term_variable_candidates` (`processing/variability_analyzer.py`) reads these entries. It asks two questions: how big is the change between sessions, and is it bigger than the noise could explain? For a star with at least two tied (or reference) sessions of three or more points, it computes:

- the amplitude, `2.5 log10(highest session median / lowest session median)`, in magnitudes (`betweenSessionAmplitudeMag`);
- the significance, the difference of those two medians divided by their combined expected error (`betweenSessionSignificance`, no units). A significance of 3 means the difference is three times its expected error. The expected error of one median is `1.2533 x normalizedFluxScatter / sqrt(pointCount)`, added in quadrature to `tieUncertainty x medianNormalizedFlux` and to 0.5% of the level, the error a night adds that its scatter does not show (`BETWEEN_SESSION_SYSTEMATIC_FRACTION`, partly measured; see [PHO-D18](../../../documentation/library_design/validation/photometry.md#design-estimates)); 1.2533 is sqrt(pi / 2), the factor by which the median of normally distributed values is noisier than their mean.

It flags the star when the significance is above 3 and the amplitude is at least 0.02 mag or three times the widest session tie spread in magnitudes, whichever is larger (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)). A star the run could not re-center on its own centroid (its centroid lies past the shift limit, as a close pair's does) is not compared here: its level follows each night's seeing. It has no amplitude, and the run logs one warning with the count and the reason. This search does not change the within-session scatter (the coefficient of variation).

**How to read a flag.** A flag means that the star's level differs between sessions by more than its own scatter and the tie's uncertainty explain, after the field's shared offset was removed. A comparison star that itself changed between nights can still cause a flag, because the tie removes only the offset the stars share. Compare the amplitude with the amplitudes of the other stars in the field, and with the `comparisonStarIds` and `comparisonScatterMag` of each session, before treating a flag as a variable star.

## Known variables

Each variable candidate carries `knownVariability` and a one-sentence `knownVariabilityNote`, filled in from the saved catalog row by `post_processing/known_variability_labels.py`. They say whether SIMBAD, Gaia DR3 or VSX (whichever have been asked) already list the star as variable. (SIMBAD is a general star database, Gaia DR3 is the third data release of the Gaia satellite survey, and VSX is the International Variable Star Index.) A candidate the catalogs list is not a discovery. `unknown` means no catalog was asked about the star, which is not the same as `not_listed_as_variable`; the note names the catalogs that were consulted and the ones that were not.

## What the variable-star flag can see

The flag picks candidates with the noise model and the three indices described in [Deciding which stars are variable](processing/README.md#deciding-which-stars-are-variable). The score is checked on synthetic fields with known variables (partly measured; see [PHO-06](../../../documentation/library_design/validation/photometry.md#pho-06)) and on one real field (partly measured; see [PHO-08](../../../documentation/library_design/validation/photometry.md#pho-08)). The `variability_discrimination` gate fails a run whose AUC against catalog labels is below 0.7. No AUC against catalog labels for the score on the whole library is measured.

A star that changes brightness with the field's registration steps, that was saturated in more than 10% of its frames, or that lies near the frame edge is not judged. It keeps its light curve and indices, is never a candidate, and carries a `notJudgedReason` (see [Stars that are not judged](processing/README.md#stars-that-are-not-judged); partly measured, see [PHO-20](../../../documentation/library_design/validation/photometry.md#pho-20)).

Each light curve carries the indices as `instrumentalMag`, `rmsMag`, `excessScatter`, `reducedChiSquare`, `stetsonJ`, `variabilityScore`, `falseAlarmProbability` and `falseDiscoveryQValue`, and each variable candidate carries the last six.

### False-alarm probability

**What it answers.** The three thresholds say how a star compares with its field, not how likely it is that noise made it look variable. For each star the pipeline therefore also reports `falseAlarmProbability`, the false-alarm probability (FAP): the p-value of the chi-square test, the chance that a constant star would show at least its chi-square by noise alone (`false_alarm_probability`). The chance comes from the chi-square distribution (the spread of chi-square values that pure noise produces) with one less degree of freedom than the star has points. (The degrees of freedom are the number of independent residuals; fitting the mean uses up one.)

**Correcting the error bars first.** The pipeline first divides the star's reduced chi-square by the field's error scale, the field's median reduced chi-square and never less than 1 (`field_error_scale`), so a field with error bars that are too small is not flagged wholesale.

**Correcting for many stars.** A field holds many stars, so even at a 1% false-alarm chance per star, a few constant stars would pass by luck. The pipeline therefore turns the probabilities into `falseDiscoveryQValue` with the Benjamini and Hochberg (1995) step-up rule (`benjamini_hochberg`). This rule controls the false discovery rate (FDR): the expected share of false positives among the stars flagged. A candidate needs a q-value below `FALSE_DISCOVERY_LEVEL` (0.01) as well as a variability score above 1.

**Assumptions.** Both numbers assume noise that is independent from point to point. Slow systematics (red noise: errors that drift together over many points) make them too small, and no test measures how much. A tail below 2.2e-308 is reported as that value, never as 0 (`MINIMUM_PROBABILITY`).

**Status.** The probabilities are checked on constant synthetic fields (partly measured; see [PHO-07](../../../documentation/library_design/validation/photometry.md#pho-07)). The 0.01 level is a design estimate (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)).

### On real data

On a real field the score ranks the cataloged variables well below its synthetic performance, and the rule finds only the stronger variables (partly measured; see [PHO-08](../../../documentation/library_design/validation/photometry.md#pho-08)). Most cataloged variables there are small-amplitude or sit in the crowded core, so the limit is the detection threshold and not the statistic (partly measured; see [PHO-09](../../../documentation/library_design/validation/photometry.md#pho-09)). The rule is stricter than its 1% level suggests; whether to loosen it is a choice between missed signals and false flags.

The run's summary carries the fitted noise-model curve as `noiseModelCurve`.

### The CV-only flag on the library

The CV-only flag is the fallback rule: flag a star whose CV is above the field's median CV plus 7.4 MAD.

The multiplier was chosen to flag about the top 3% of stars. On the library, the CV separates cataloged variables from other stars no better than chance (an AUC against catalog labels near 0.5), and the cutoff flags a larger share than 3% (measured; see [PHO-10](../../../documentation/library_design/validation/photometry.md#pho-10)).

**What it means.** A CV-only flag is not evidence of the kind of variable the catalogs know; the gates `variability_discrimination` and `detectable_amplitude` say so for each run. Raising the multiplier trims the false flags but does not change this: the scatter of the photometry, not the multiplier, is the limit.

### Period searches

Period searches use a family-wise correction: each false-alarm probability is adjusted for every search made on the target (see `processing/family_wise_correction.py`), so trying many stars and many periods does not inflate the chance of a false detection. They measure that probability against shuffled copies of the light curve that keep correlated noise (see `processing/periodicity_search.py`). A point shuffle moves single points at random, which breaks up any slow drift; a block shuffle moves runs of neighboring points together, which keeps it. The searches use the block shuffle, because a point shuffle calls pure red noise significant almost every time (partly measured; see [PHO-11](../../../documentation/library_design/validation/photometry.md#pho-11)). How often the searches call white noise a detection, and which injected signals they find, is in the register (partly measured; see [PHO-12](../../../documentation/library_design/validation/photometry.md#pho-12)). A search stops as soon as its probability is certain to be above the "possible" cutoff, so a light curve that shows nothing costs a few dozen shuffles, not 300; the verdict, period and (for results under the cutoff) probability do not change (design estimate; see [PHO-D21](../../../documentation/library_design/validation/photometry.md#design-estimates)). The step reports "Searching star k of N" to the log and the job's progress, and a cancel stops it between stars. A star whose light curve has too few finite points gets an `insufficient_data` result with a note that says how many points were usable, not a warning. The details are in [Looking for repeating patterns](processing/README.md#looking-for-repeating-patterns).

## How a period verdict is reached

A cycle or dip search reports a verdict (`detected`, `possible`, `not_detected`, `insufficient_data`). Three things can change it after the search itself:

1. **The family-wise correction.** The false-alarm probability is adjusted for every search made on the target (see [Period searches](#period-searches)).
2. **The held-out and alias checks** (`processing/period_checks.py`), made on each `detected` or `possible` result. An alias is a false period that the gaps in the observing schedule (for example, observing only at night) can produce next to the real one.
   - For a cycle: the check leaves out each night in turn, finds the period again from the other nights, and requires the result to predict the left-out night better than the same curve placed at a random phase does (the phase is the position within one cycle, from 0 to 1). More than half the testable nights must agree.
   - For aliases: observing once a night puts echoes of every signal at the best frequency plus and minus the schedule's own repeat frequency (about one cycle a day). An echo whose power is 90% or more of the best peak's means the period cannot be told from its alias. The 90% is a design estimate (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)).
   - For a dip: the check predicts the dips from the other nights and requires them to be seen in the left-out ones.
3. **The rule for combining them.** A failed check lowers the verdict one level (`detected` to `possible`, `possible` to `not_detected`), once per failed check, and the verdict before any lowering is kept in `uncorrectedVerdict`. A check that could not run (fewer than three nights, or no night with enough measurements) lowers nothing and sets `unconfirmed`. The result then reads as "possible, not yet confirmed on held-out data" and not as a clean pass. Each check's own answer is in `verdictChecks`.

## Settings

- **Star list and frame maps.** The faint limit and edge margin of the Gaia stars outside the stack's area, the star counts of the star-match fit, the signal-to-noise below which a star is not re-centered, and the memory of one batch are tuned values (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)). The limits of the star-match fit itself are measured (measured; see [PHO-30](../../../documentation/library_design/validation/photometry.md#pho-30)).
- **Faintest saved curve.** `MINIMUM_LIGHT_CURVE_SIGNAL_TO_NOISE` is 250 (measured; see [PHO-27](../../../documentation/library_design/validation/photometry.md#pho-27)).
- **Comparison stars.** The selection is checked only on synthetic sessions with known truth (partly measured; see [PHO-01](../../../documentation/library_design/validation/photometry.md#pho-01)). No real field has checked the following settings (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)):
  - the brightness band for comparison candidates (ranked by brightness, the brightest 2% are skipped and the band reaches down to the brightest 30%);
  - the minimum of 5 and the cap of 20 comparison stars;
  - the 3σ consistency limit;
  - the rule that a frame takes part in choosing the comparison set when it has at least nine tenths of the typical number of measured stars (`MINIMUM_USABLE_FRAME_FRACTION`); a frame below it is listed in a warning, is still normalized with the comparison stars measured in it, and stays in the light curves.
- **Comparison pool.** A comparison candidate needs a median signal-to-noise of at least 50 and a flux in at least 95% of the usable frames (measured; see [PHO-21](../../../documentation/library_design/validation/photometry.md#pho-21)). A flux below zero is kept, not set to zero (see [Faint stars](#faint-stars)).
- **Where they are set.** The cap and the optional ensemble airmass correction are arguments of `VariabilityAnalyzer`; no configuration file sets them.
- **Camera numbers.** The gain and read noise come from the camera profile or the frame header (see [Gain and read noise](#gain-and-read-noise)).
- **Observatory location.** `latitude`, `longitude` and `elevation` in `[Observatory.Location]` set the observer for BJD_TDB (see [Times](#times)).
- **Other limits.** The stage READMEs give each stage's limits with their status: [pre-processing](pre_processing/README.md#settings), [processing](processing/README.md#settings) and [post-processing](post_processing/README.md#settings).

## Quality outputs

A *gate* is a yes-or-no entry on a whole run, as opposed to the quality records kept for each star. Gates catch problems that affect every star at once, such as a poor plate solution or a poor comparison set.

Besides each star's own quality records, a run keeps one record per run-level gate in the summary's `gates` (built in `post_processing/record_quality.py`). Each gate is `passed`, `failed` or `not_checked`; a gate that could not look is never recorded as passed. The tests in `test/post_processing/test_record_quality.py` give every gate input that must fail it.

| Gate | Fails when | Not checked when |
| --- | --- | --- |
| `ensemble_frame_rejection` | At least five frames were rejected as outliers and they are at least a quarter of all frames | Fewer than five frames |
| `capture_timestamps` | A frame has no usable capture time: none on record, or its `DATE-OBS` header is missing or unreadable (the detail lists the first three reasons) | Never. The detail also names the time scale of the light curves (see [Times](#times)) |
| `session_content` | A session produced no light curves | The run had no sessions |
| `session_plate_solve` | A session has no sky map for cross-session matching (its reference frame has none, or its map was called wrong) | There is only one session |
| `photometry_work` | The run found nothing to do (the reason is given) | Never |
| `comparison_ensemble` | A session's comparison set has fewer than five stars, or the number of comparison stars differs from one frame of a session to another (the set must be fixed), or the comparison stars' own light curves scatter more than 5 times what their errors predict (`MAXIMUM_ENSEMBLE_SCATTER_OVER_PREDICTED`; the measured value is then the ratio). The detail on a pass gives the set sizes, says each set is the same in every frame, and quotes the ensemble scatter in magnitudes next to the scatter the errors predict | No session was normalized |
| `registration_corner_displacement` | Either limit is passed: a corner moves far beyond the shift of the field (a turned or rescaled field), or too many refused centroids (see [The registration drift gate](#the-registration-drift-gate)) | No session has a per-star summary |
| `scatter_population` | Never | Fewer than 10 stars have a measured scatter, or fewer than 20 can be used to fit the noise model, so the CV cutoff stands in for the noise model. A pass quotes the number of stars the model was fitted from |
| `variability_discrimination` | Among the field's stars with a light curve, the variability score of those the catalogs list as variable does not rank above that of the others with an AUC against catalog labels of at least 0.7 (`MINIMUM_DISCRIMINATION_AUC`), also checked against the chance level at the 5% level | Fewer than 10 cataloged variables or 30 unlisted stars in the field |
| `detectable_amplitude` | The gate estimates the smallest variable this run could flag, and fails when that estimate is above 0.3 mag peak to peak (`MAXIMUM_DETECTABLE_AMPLITUDE_MAG`). The estimate is for a sinusoid on a star of median brightness. With a noise model, it is the model's scatter there times `2 sqrt(2) sqrt(1.5^2 - 1)`. Without one, it is the sinusoid whose scatter equals the CV cutoff (see the note below the table) | The run has no noise model and no cutoff |
| `flux_uncertainty` | Never. It passes with the median per-point error in magnitudes as its measured value | No light curve carries errors, or the camera's gain is unknown and the errors assume 1 electron per ADU (the detail still quotes the median error) |

`registration_corner_displacement` and `comparison_ensemble` report a lost-tracking session and a thin or unstable comparison set at the level of the run.

**Notices.** Three warnings that are not gates are stored as notice rows (failed rows with a limit of zero, see `pipelines/shared/quality/notices.py`), so `Jobs.query(detail="warnings")` lists them with the failed gates. Each is stored only when it happened.

| Notice | Value | Reason |
| --- | --- | --- |
| `photometry.notice_session_without_comparison_stars` | Sessions without comparison stars | Each session and why; the action says whether it was left out of the merge |
| `photometry.notice_logged_warnings` | Different warnings the run logged | Each warning's module, first text and count |
| `photometry.notice_needs_astrometry` | 1: the stage was skipped | `needs astrometry on the current stack: <why>; run processing.astrometry.run(target, stack) first`, or `needs a stack with current astrometry: <why>; ...` when there is no stack |

The third row is stored by the stage runner (`tasks.report_needs_astrometry`) when it skips the stage, so the run itself never starts. The second row is filled by `run_warnings.collect_logged_warnings`, which listens to the job's log while `run` works. It keeps warnings such as a catalog server that did not answer, a camera profile with no gain for the frames' settings, and a period search that failed. A warning that has its own notice row is logged with `SESSION_NOTICE_LOG_EXTRA` and skipped. Warnings logged inside the frame-measuring worker processes do not reach it.

**Gate limits.** The 10-star limit for `scatter_population`, the 0.7 floor of `variability_discrimination` and the 0.3 mag limit of `detectable_amplitude` are design estimates (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)). The 7.4 multiplier in the CV cutoff has no measured false-alarm rate, but its behavior on the library is measured (measured; see [PHO-10](../../../documentation/library_design/validation/photometry.md#pho-10)).

**The `detectable_amplitude` estimate.** A sinusoid of half-height `a` adds a scatter of `a / sqrt(2)` (its root-mean-square value), and independent scatters add in quadrature (as the square root of the sum of squares). The candidate rule needs a star's total scatter to reach 1.5 times the noise model's scatter `s`, so `a / sqrt(2) = s sqrt(1.5^2 - 1)`, and the peak-to-peak size `2a` is `2 sqrt(2) sqrt(1.5^2 - 1) s`. A real star also has to pass the other two indices, so it needs slightly more.

**Two different numbers.** The 0.3 mag limit is a design estimate, not a measurement. Pulsating, rotating and young variable stars mostly change by less than about 0.3 mag, while eclipsing binaries, Cepheids, RR Lyrae stars and Miras change by more, so a run that cannot see 0.3 mag is blind to most variables. It is a pass-or-fail line for the run's computed estimate. The size of signal the rule actually finds on real light curves is a separate number (partly measured; see [PHO-09](../../../documentation/library_design/validation/photometry.md#pho-09)).

### The registration drift gate

Registration is the mapping of each frame onto the first one, here by the frames' sky maps from the stack. This gate checks that the mapping is good enough for the apertures to sit on the stars.

**What it checks.** The gate fails when either of two limits is passed:

1. The 95th percentile, over the frames, of how far a corner of the frame moves beyond the shift of its middle exceeds 1 pixel (`MAXIMUM_CORNER_DISPLACEMENT_PX`). The frame's solution follows that rotation, so the apertures follow the stars, but a star lands on different pixels in each frame and the flat-field error adds scatter. (A flat field is the correction for the uneven sensitivity of the sensor's pixels; its small leftover error differs from pixel to pixel.)
2. More than 20% of the star measurements kept the solution's position because the star's own centroid was refused (`MAXIMUM_CENTROID_FALLBACK_FRACTION`).

**What it reports.** The detail reports the field's offset from the first frame, the corner displacement, the median and 95th-percentile per-star offset, the fallback share and the worst frame. The per-star offset is reported, not judged, because centroid noise on faint and crowded stars dominates it. With several sessions, the gate reports the worst one. The field's offset is not judged: the solutions place every star wherever the field went. The measured value is the corner displacement for limit 1 and the fallback share (0 to 1) for limit 2. The stored metric is `photometry.gate_registration_corner_displacement`; the older `photometry.gate_registration_drift` rows (the largest offset, limit 20 px) are history and are no longer written.

**Status.** The two limits are design estimates, not set from a measured false-positive rate (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)). The gate's values on real fields are in the register (partly measured; see [PHO-04](../../../documentation/library_design/validation/photometry.md#pho-04)).

### Per-star metrics

| Field | Unit | Limit (status) | High or low means | Read by |
| --- | --- | --- | --- | --- |
| `excessScatter` | none | 1.5 (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)) | High: more scatter than a constant star of the same brightness | `variabilityScore` |
| `reducedChiSquare` | none | Field median plus 2.326 robust standard deviations, in `log10` (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)) | High: points sit farther from their mean than their error bars allow | `variabilityScore`, `falseAlarmProbability` |
| `stetsonJ` | none | Field median plus 2.326 robust standard deviations (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)) | Positive: neighboring points move together, as in a slow change | `variabilityScore` (as a veto) |
| `variabilityScore` | none | Above 1 when all three indices pass | High: a stronger candidate | Candidate rule; `variability_discrimination` gate |
| `falseAlarmProbability` | none (probability) | None on its own | Low: noise alone is unlikely to give this chi-square | `falseDiscoveryQValue` |
| `falseDiscoveryQValue` | none | Below 0.01 (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)) | Low: the star stays flagged at a strict FDR | Candidate rule |
| `coefficientOfVariation` | none | CV cutoff: field median plus 7.4 MAD, at least 0.02 (measured; see [PHO-10](../../../documentation/library_design/validation/photometry.md#pho-10)) | High: more scatter relative to the mean | CV-only fallback rule; post-processing margin |
| `betweenSessionAmplitudeMag` | mag | At least 0.02 (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)) | High: a larger level change between sessions | `identify_long_term_variable_candidates` |
| `betweenSessionSignificance` | none | Above 3 (design estimate; see [photometry design estimates](../../../documentation/library_design/validation/photometry.md#design-estimates)) | High: the level change is large next to its expected error | `identify_long_term_variable_candidates` |

## Catalog zero point

The *catalog zero point* of a frame ties the camera's counts to the catalog's brightness scale. For each star it is the catalog magnitude plus `2.5 log10` of the star's flux in ADU per second. Cloud dims every star together, so the zero point of a cloudy frame falls. The pipeline stores one for every frame it measures. It finds them before any frame is rejected as an outlier, so a cloudy frame keeps a low value.

- **One catalog band per session.** The band is Gaia G whenever at least 10 stars carry it, else SIMBAD V. The two are never mixed.
- **A differential value.** One fixed set of stars serves the whole session. The frame's value is the session level plus the frame's median departure of those stars from their own session medians. Its uncertainty is the frame-to-frame precision.
- **A separate star-sample error.** The error of the absolute level from the star sample is stored as its own metric in the same band.
- **A color slope for SIMBAD V sessions only,** when enough stars have a B-V color.
- **No correction terms.** The value has no airmass, color or aperture-correction term, and only stars near the center of the frame count because the frames are not flat-fielded.
- **Airmass and the night's spread are not stored.** The observatory side (`wayfindinglib`) computes them when it reads the zero points.

These are measurements only. They do not call a night photometric. They are exploratory (partly measured; see [PHO-15](../../../documentation/library_design/validation/photometry.md#pho-15) and [PHO-16](../../../documentation/library_design/validation/photometry.md#pho-16)). The method is in [processing/README.md](processing/README.md#catalog-zero-point).

## Where each piece lives

- `star_inspection.py` holds `measure_star_profile`, the owner of `quality.blocks.measure_profile`. It reads this pipeline's photometry circle, sky ring and crowding limits, finds neighbor stars with the astrometry run's finder and measures one star with `shared/quality/star_profile.py`, adding the stacking stage's limit for a trailed frame.
- `metrics.py` is where this pipeline declares its quality metrics for the metric registry (the scintillation metrics are described under [Scintillation](#scintillation)). It declares 27 run-level metrics: 12 counts, 4 measurements (the median light-curve scatter, the worst comparison-scatter ratio, the worst corner displacement and the worst centroid fallback share) and the 11 gates as self-checks. Per-star results, the two period checks and the noise-model curve stay where they are. It also declares 5 catalog zero point metrics (the zero point and its star-sample error for each of the two bands, and the color slope) (see [Catalog zero point](#catalog-zero-point)). `post_processing/record_quality.py` stores them next to the summary after the gates are recorded, when the caller gives a measurement time. See [shared quality](../shared/quality/README.md).
- [`pre_processing/`](pre_processing/README.md) turns a raw frame into one brightness measurement per star, and judges how good that raw measurement was.
- [`processing/`](processing/README.md) compares stars against each other, decides which ones are variable, and searches for repeating patterns.
- [`post_processing/`](post_processing/README.md) judges how much to trust a variability result and builds the run's gates and stores the run's quality measurements.
- `runner.py` and `batch.py` run the steps above in order, for one target, and combine the results.
- The [photometry review guide](../../../documentation/library_design/pipelines/photometry.md) summarizes the pipeline for reviewers.

## Limits

- **Between-session changes.** No run gate checks the between-session amplitude. The `detectable_amplitude` gate describes only the within-session cutoff, so a run can pass it and still be unable to see a small change between sessions.
- **Red noise.** The false-alarm probability and the q-value assume noise that is independent from point to point. Slow systematics make them too small, and no test measures how much.
- **The CV-only flag.** On the library the CV separates cataloged variables from other stars no better than chance (measured; see [PHO-10](../../../documentation/library_design/validation/photometry.md#pho-10)).
- **Real fields.** The thresholds are checked on synthetic fields and one real field only (partly measured; see [PHO-08](../../../documentation/library_design/validation/photometry.md#pho-08)).
- **Frames with no map.** A frame the registration record lacks is fitted by matching its stars with the stack's. The fit is refused when it fails a limit, and the frame is left out (none of the 12 M 27 frames checked; measured; see [PHO-30](../../../documentation/library_design/validation/photometry.md#pho-30)).
- **Alias check.** The alias check is limited by the nights' length. A night of 4 h cannot resolve a frequency difference of one cycle a day, so the check names an alias as a rival only when it is nearly as strong as the best peak.

## Scope

The pipeline measures differential brightness of stars in the imaging frames of one target, finds variable-star candidates, and searches a few stars for periods. It leaves out frames taken through a spectroscopy filter and does not fit any star's own brightness against airmass.

For exact behavior, read the code.
