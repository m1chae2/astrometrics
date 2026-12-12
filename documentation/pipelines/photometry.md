# Photometry

The photometry pipeline measures the brightness of every star in each frame of a target, removes changes that affect the whole frame, and flags stars whose brightness changes more than noise explains. It stores one light curve (brightness against time) for each star that passes a signal-to-noise floor, and it searches a few stars for repeating patterns. It runs on a plate-solved stack, after the [astrometry](astrometry.md) pipeline.

## Inputs

- **Frames.** Every light frame of the target taken through a non-spectroscopy filter. Frames that [stacking](stacking.md) set aside (clouded, trailed or off the field) are skipped, because stacking is the source of truth for what a bad frame is.
- **A stack with current astrometry.** The stack supplies the plate solution (the match of pixels to sky positions), the star identifications and the registration record (the move of each frame onto the stack). Photometry reads these results and never runs astrometry. When the solution is missing or older than the stack, the stage is skipped and the job lists the reason as a warning.
- **Camera profile.** The gain (electrons per stored ADU, the step of a pixel value) and read noise for the frame's camera setting, which turn counts into honest error bars. Without them the code assumes unit gain and zero read noise and records that.
- **Catalogs.** SIMBAD, VSX and Gaia DR3 answers already stored in the library, used to leave known variables out of the comparison set and to label candidates.
- **Settings.** The observatory location (for time correction) and the telescope aperture (for the scintillation term).

## Stages

1. **Group frames into sessions.** A session is the frames of one target on one night with the same camera gain and offset. Each session is processed separately and joined at the end (`astrometricslib/pipelines/shared/target_sessions.py`).
2. **Build the star list and the frame maps** (`astrometricslib/pipelines/photometry/pre_processing/`). One list of stars serves the whole run: the stack's identified stars plus Gaia stars that lie on single frames outside the stack's trimmed area. Each frame gets its own sky map composed from the stack's registration record, or fitted by matching stars when the record lacks the frame. Stars are placed through these maps, so drift and field rotation are followed. A frame with no map is left out and listed with the reason.
3. **Measure each star in each frame** (same folder). Aperture photometry sums the pixels inside a small circle at the star's position and subtracts the sky level measured in a ring around it. Bright stars are first re-centered on their brightness-weighted centroid. All stars of a frame are measured together (on an NVIDIA card when CuPy is installed). Each flux, in ADU per second, gets a 1σ uncertainty from the CCD noise equation (photon, read, dark and sky noise) plus a scintillation term for the twinkling of bright stars. A point is flagged saturated when 0.1% or more of the aperture's pixels reach the camera's saturation level.
4. **Convert the times** (same folder). Each point's time is the middle of the exposure in BJD_TDB, a time scale that removes the shift caused by Earth's motion around the Sun. A frame without a readable `DATE-OBS` header is rejected.
5. **Choose comparison stars** (`astrometricslib/pipelines/photometry/processing/`). Each session fixes up to 20 steady stars: bright but not the brightest, never saturated, not listed as variable by a catalog, and consistent with each other. Saturated points are removed from every light curve before the next step.
6. **Normalize by the comparison ensemble.** Differential photometry divides each star by the error-weighted mean of the comparison stars in the same frame. Thin cloud, haze and tracking loss affect all stars alike and cancel. Frames that stay outliers against the whole night and against their neighbors in time are dropped. No star's own flux is fitted against airmass, because that fit would remove part of a transit or a pulsation.
7. **Test for variability.** The pipeline fits a noise model: the measured scatter of constant stars at each brightness in this field. It computes three indices for each star: excess scatter over the model, reduced chi-square against the star's error bars, and the Stetson J index (positive when neighboring points move in the same direction). A star is a candidate when all three pass thresholds taken from the field and its false-discovery q-value (the false-alarm rate corrected for the number of stars tested) is below 0.01. Fields with fewer than 20 usable stars use a fallback: a cutoff on the coefficient of variation (standard deviation over mean).
8. **Search for periods.** For the target star and the 10 brightest other stars, a Lomb-Scargle periodogram looks for a smooth repeating rise and fall, and Box Least Squares looks for a repeating box-shaped dip. Each result carries a false-alarm probability from noise-only shuffles of the same data.
9. **Join sessions** (same folder). Each later session is scaled onto the reference session using stars the sessions share, excluding variables and saturated stars. The pipeline then compares each star's level between sessions to find changes too slow for one night.
10. **Record quality** (`astrometricslib/pipelines/photometry/post_processing/`). The stage records each star's margin over the CV cutoff, labels candidates as listed or not listed as variable, and builds the run's gates.

A light curve is saved only when its signal-to-noise reaches 250 in at least one exposure group of one session. A rerun replaces the target's earlier light curves.

## Outputs

- **`StellarObject` light curves.** Each saved star carries its fluxes, errors, normalized and detrended fluxes, times (`timestamps`, `timeBjdTdb`), saturated-point counts, variability indices (`excessScatter`, `reducedChiSquare`, `stetsonJ`), `variabilityScore`, `falseDiscoveryQValue`, per-session summaries and between-session amplitude. Read them through `astrometrics.stars` with `include=["light_curves"]`.
- **Period results.** The cycle and dip searches store a period, a verdict (detected, possible, not detected or insufficient data) and a false-alarm probability on the star.
- **`ProcessTargetResult`.** The run returns it, and its `quality` is the analyzed stack's `stack.quality`, which keeps the photometry summary beside the astrometry summary.
- **Run record.** The job lists warnings, and the run stores quality measurements, gates and the fitted noise curve (`noiseModelCurve`).

## Quality checks

- **Error realism.** The comparison stars' scatter should match their predicted errors. A ratio above 5 fails the `comparison_ensemble` gate and points to patchy cloud or lost tracking.
- **Comparison set.** A session needs at least five comparison stars, and the set must be the same in every frame. Fewer stars leave the session unnormalized.
- **Registration.** The `registration_corner_displacement` gate fails when a frame's corner moves far beyond the field's shift (a turned or rescaled field) or when too many centroids are refused.
- **Time basis.** The `capture_timestamps` gate fails for a frame without a usable capture time and states whether times are BJD_TDB or UTC only.
- **Candidate ranking.** The `variability_discrimination` gate checks whether the score ranks catalog-listed variables above other stars (an AUC of at least 0.7). The `detectable_amplitude` gate fails when the smallest variable the run could flag exceeds 0.3 mag peak to peak. A failure means the run cannot see most variables, not that its light curves are wrong.

Each limit's status (Measured, Partly measured, Design estimate) is listed on the [parameters](../api/parameters.md) page. For how to read a result, see [quality checks](../introduction/judging_quality.md).

## Running it

**In the desktop app.** In the Image Processing view, click Analyze Target. Its arrow menu runs Photometry alone, using the ticked frames or, with none ticked, the final stack. Open the Astronomy Manager, select the target and a star with a P badge, and read the Photometry panel. After a period search, a Repeating Patterns section gives the period and its chance of noise. The Stellar Analysis panel has a Run period analysis button. See the [User Manual](../user_interface/user_guides/User_Manual.md) and the [processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md).

**In Python.**

```python
from astrometricslib import Astrometrics, get_configuration

astrometrics = Astrometrics(get_configuration())
target = astrometrics.targets.get("M 13")
stack = target.stacks[0]

astrometrics.processing.astrometry.run(target, stack)
result = astrometrics.processing.photometry.run(target, stack)

star = astrometrics.stars.get("V0335 Cyg", include=["light_curves"])
search = astrometrics.stars.measure_periodicity(star)
astrometrics.visualization.plot_photometry(target, star)
```

## Related pages

- [Stacking](stacking.md)
- [Astrometry](astrometry.md)
- [Spectroscopy](spectroscopy.md)
- [Quality checks](../introduction/judging_quality.md)
