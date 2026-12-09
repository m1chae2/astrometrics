# Astrometry and plate solving pipeline review guide

*Version 1.2 · 2026-10-15 · Status: current*

## Abstract

This document reviews the plate solving and astrometric calibration pipeline (`astrometricslib.pipelines.astrometry`). It covers the header cards the pipeline reads, its detection and solving methods, the check of the solution against Gaia DR3, how stars are named, the run flow, the tuned limits, the fallback paths and the quality-summary fields.

Terms are defined in the [glossary](../../Glossary.md). This document also defines each term the first time it appears.

## 1. Overview and scientific objective

The [astrometry pipeline README](https://github.com/m1chae2/astrometrics/blob/main/astrometricslib/pipelines/astrometry/README.md) describes the code stage by stage.

**In plain words.** A telescope image shows stars, but it does not say where on the sky it points. This pipeline works that out. For every pixel it finds the matching sky direction, given as right ascension and declination (the sky's longitude and latitude). Finding this pixel-to-sky map is called a plate solve.

The image carries no labels, so the map must come from the stars themselves. The mount's reported pointing can be off, the optics bend the field slightly, and stars drift slowly across the sky over the years. The pipeline finds the stars in the image and matches their pattern against a star catalog. It then fine-tunes the map against Gaia DR3 (the third data release of the Gaia space mission, the most accurate star positions available).

The result is the map, written into the image file, a name for each star, and a quality summary that says how accurate the map is.

**Statement of need.** Astrometry (the measurement of star positions) finds the World Coordinate System (WCS) of an image. The WCS is the map from detector pixels $(x, y)$ to sky coordinates $(\alpha, \delta)$ in the International Celestial Reference System (ICRS, the standard sky coordinate frame). Photometry needs it to match stars across sessions. Spectroscopy needs it to name the stars whose spectra it extracts. Asteroid detection needs it to place every frame on the sky.

The diagram shows one run, top to bottom.

```mermaid
flowchart TD
    A["Image file (usually the target's stacked image)"] --> B["Find stars against the sky background"]
    B --> C["Gather scale and position hints (image file, then settings)"]
    C --> D{"At least 4 stars found?"}
    D -- no --> F["Use the sky map already in the file, if any"]
    D -- yes --> L{"A start position in the hints or header?"}
    L -- yes --> E["Siril reads the image file and the start position (the header focal length, then others)"]
    L -- no --> O["Online solver: the brightest 100 stars, then the whole image"]
    E -- "no solution" --> X["Solve failed: error with Siril's reason"]
    E -- solved --> G["Fine-tune the map against Gaia star positions"]
    O -- solved --> G
    G --> H["Name stars: SIMBAD, then Gaia, then sky position"]
    F --> H
    H --> I["Quality gates"]
    I --> J["Quality summary"]
```

Siril is the plate solver, run on this computer with its Gaia catalog. Astrometry.net, an open-source plate solver, is used only as an online service, for an image with no start position. SIMBAD is an online database of named stars and other objects. The fine-tuning step fits SIP distortion terms of order 2 (Section 3.3), and the quality summary is an `AstrometryQualitySummary` (Section 7).

## 2. Input requirements and FITS header specification

A FITS file (the standard file format for astronomy images) starts with a header: a list of named cards, each a keyword and a value, that describe the exposure. The table lists the cards this pipeline reads. The last column says what the pipeline does if a card is absent.

No card is strictly required: a missing card weakens a hint or a correction, and the run says so in its flags.

| FITS keyword | Requirement | Data type | Used for | When missing |
| --- | --- | --- | --- | --- |
| `DATE-OBS` | Recommended | `str` (ISO-8601, UTC) | Time the shutter opened. Used to move Gaia DR3 star positions from the catalog date to the image date (Eq. 3). | Gaia positions stay at the catalog date (epoch 2016.0) and the run records the `gaia_epoch_unknown` flag. |
| `FOCALLEN` | Recommended | `float` (mm) | Telescope focal length, used for the pixel-scale hint (Eq. 2). | The focal length set in the configuration. |
| `XPIXSZ` / `YPIXSZ` | Recommended | `float` (μm) | Pixel size after binning (binning joins neighboring sensor pixels into one), used as written. If the two values differ, they are averaged and the run records the `scale_hint_binning_mismatch` flag. | `PIXSIZE1` / `PIXSIZE2` times `XBINNING` / `YBINNING`. |
| `PIXSIZE1` / `PIXSIZE2` | Optional | `float` (μm) | Pixel size before binning; multiplied by the binning factor. | `PIXSCAL`. |
| `XBINNING` / `YBINNING` | Optional | `int` | Binning factor: how many sensor pixels are joined along each axis. Applied to `PIXSIZE1` / `PIXSIZE2`. | 1. |
| `PIXSCAL` | Optional | `float` (arcsec/px) | Pixel scale (the sky angle one pixel covers), read only when no pixel size is given. | No scale hint: the solver searches all scales. |
| `RA` / `DEC` (or `OBJCTRA` / `OBJCTDEC`) | Optional | `float` or sexagesimal `str` (base-60, such as hours, minutes, seconds) | Where the telescope pointed, as right ascension and declination (the sky's longitude and latitude). A search hint when the target record has no coordinates. | No position hint. |
| `OBJECT` | Optional | `str` | Target name, used for the extended-source hint (whether the target is spread out, like a galaxy, rather than a point). | Guessed from the file name. |

The pixel-scale hint is the scale from Eq. 2 with a window of ±5%. Siril does not use the window; it takes the focal length from `FOCALLEN`, and works one out from the window only when that card is missing. The online service takes the window as it is. With no focal length or no pixel size, no scale hint is sent.

## 3. Mathematical and algorithmic formulation

This section covers, in order: finding stars, estimating how much sky a pixel covers, solving and checking the map, moving catalog stars to the image date, naming stars, and judging the map's accuracy.

### 3.1 Point source detection

A point source is anything in the image that looks like a single star. To find them, the pipeline first estimates the sky background: the faint glow behind the stars. The background is a 2-D map (photutils `Background2D`, median estimator, 3σ clipping). Sigma clipping repeatedly drops pixels more than 3 standard deviations from the median, so stars do not inflate the sky estimate. A small image falls back to one sigma-clipped median.

The test below asks how many noise units a pixel stands above the local sky. A large value means a real source; a value near zero means only sky. A source is kept when its peak stands above the background $B_\text{sky}$ by the threshold $k$, where $\sigma_\text{bkg}$ is the noise of the background:

$$\frac{I(x, y) - B_\text{sky}(x, y)}{\sigma_\text{bkg}} \ge k = 5 \tag{1}$$

`DAOStarFinder` (a standard star finder from photutils) also checks shape. Sharpness compares a peak's height with its spread; roundness compares its width along the two axes, with 0 meaning round. It keeps sharpness in $[0.2, 1.0]$ and roundness in $[-0.6, +0.6]$, which rejects hot pixels (single pixels that always read high) and filament structure.

**The kernel width.** The finder looks for blobs of a set width, the kernel width. On a single-color (monochrome) frame that width is measured from the image. It is the spread (second moment) of all the light in a 30-pixel box around each of the 15 brightest sources. It is written as the FWHM (full width at half maximum, the width of a star's light profile at half its peak height) of a Gaussian with the same spread, which is 2.355 times its standard deviation. Because the box also holds faint wings and neighbors, this blob width reads about twice the star's fitted FWHM. It is used because it detects better than a kernel sized from the fitted FWHM: more catalog matches and a smaller residual (partly measured; see [AST-06](../validation/astrometry.md#ast-06)). It is never reported as a FWHM.

**Clean-up.** Detections closer than 1 kernel width are merged into one, at the position of the brighter. The finder already keeps its detections 2.5 kernel widths apart, so this only removes a star reported twice; merging over a wider distance joined separate stars. Color frames are averaged in 2×2 blocks before detection: color interpolation leaves clumps of noise that would otherwise be found as thousands of false stars.

**Second look.** A very bright, wide source (the zero order of a bright star in a spectral stack) can fail the roundness window at the frame's kernel width, because its flat top reads as lopsided. The finder looks again at twice the kernel width and adds the sources whose peak reaches 0.3 of the frame's brightest pixel (partly measured; see [AST-25](../validation/astrometry.md#ast-25)).

**Point-source test.** The finder reports galaxy cores and knots as stars, and its sharpness and roundness windows cannot tell them apart. After the merge, each detection is fitted with the image's own star shape. The shape is built from clean stars (bright, not saturated, far from any other detection) with photutils `EPSFBuilder`, one for each cell of a 3 by 3 grid, combined into a `GriddedPSFModel`. With too few clean stars in a cell, one shape serves the image; with too few for that, nothing is tested and every detection keeps a probability of 0.5. `IterativePSFPhotometry` gives each detection `qfit` (the fit residual relative to the flux) and `cfit` (the central-pixel residual relative to the flux). Each fit uses a local background (the median of a ring around the detection), and sources the residual still shows are fitted along with the detections but are not added to the star list, so the crowd's unresolved light and close neighbors do not make a star look extended. With the signal-to-noise ratio of an aperture, measured against a local background and noise, they give the probability that the detection is a point source (Bayes' rule, prior 0.5). What a star measures comes from the noise and the image's own clean stars; what a small galaxy measures comes from synthetic exponential disks made from the same star shape. A detection below a probability of 0.05 is dropped from the star list and kept, with its scores and reason, in the saved detection list. There is no signal-to-noise floor: a faint detection keeps a probability near 0.5. A saturated star is not tested. The frame measurement, the star-width measurement, stacking alignment, asteroid detection and live centering keep the raw finder (partly measured; see [AST-26](../validation/astrometry.md#ast-26)).

### 3.2 Pixel-scale hint

The pixel scale is the sky angle one pixel covers. A longer focal length or a smaller pixel gives a smaller (finer) scale. The solver runs much faster when it knows the scale in advance:

$$s = 206.265 \, \frac{p_\text{px}}{f_\text{tel}} \tag{2}$$

where $s$ is the scale in arcsec/pixel (1 arcsec is 1/3600 of a degree), $p_\text{px}$ the binned pixel size in μm and $f_\text{tel}$ the focal length in mm. The constant is the number of arcseconds in a radian (206,265) times $10^{-3}$, which turns μm over mm into the same unit.

### 3.3 Plate solve and the Gaia DR3 match

**Siril first, online for an image with no position.** An image with a start position (the hints or the header's `RA` and `DEC`) is solved by Siril alone, in a short Siril process of its own, with its Gaia catalog on the disk. A run is limited to 60 s. If Siril ran and found no match, it retries with other focal lengths, because camera programs often write a wrong one (a zoom lens's longest value, or a value that is too short). The retries use 0.8, 1.25, 0.64, 1.5625 times the header's focal length, in that order, shorter then longer, so the nearer guesses go first. The header's focal length and all the retries share one time limit, the one the caller allows, so the retries never add up to more than that. A Siril that cannot be started or that runs out of time ends the solve at once, with a reason that names the limit. No other solver is tried after Siril fails. An image with no start position, which Siril cannot solve, goes to the online Astrometry.net service in two ways, in order:

1. The online service is sent the brightest 100 of the pipeline's own detections.
2. As a last resort, the whole image is uploaded to the online service.

Siril reports its fit statistics; an online solve has none (Section 3.6).

**Why match to Gaia.** The solver fits only its own reference stars, so its solution can be a pixel or more off and still agree with itself. The pipeline therefore measures the solution against the field's Gaia DR3 stars (`gaia_match.py`). It never changes the solution. An earlier version also refit the solution to these stars; the solver study (AST-23) found that the refit never improved Siril's solution, so it was removed.

**How.** Each detection is matched to the nearest Gaia star within 4 star widths of the solution's position. Matches more than 3 robust standard deviations from the median distance are dropped, and this repeats (at most 5 times) until the set stops changing. A robust standard deviation is 1.4826 times the median absolute deviation, a measure of spread that a few wild points cannot inflate. The RMS distance of the stars that are left is the Gaia match RMS.

**When it is recorded.** The match needs at least 40 stars. With fewer, or with no Gaia stars cached for the field, no RMS is recorded and the flag `gaia_match_skipped` is set.

### 3.4 Proper motion epoch propagation

Stars move slowly across the sky; this drift is their proper motion. Gaia DR3 gives each position at one date, the epoch J2016.0. Before matching, each position is moved to the image time with astropy's `SkyCoord.apply_space_motion`. The move grows with the star's speed and with the years since 2016. To first order it is

$$\alpha(t) = \alpha_0 + \frac{\mu_{\alpha*} \, \Delta t}{\cos \delta_0}, \qquad
\delta(t) = \delta_0 + \mu_\delta \, \Delta t, \qquad \Delta t = t_\text{obs} - 2016.0 \tag{3}$$

where $\mu_{\alpha*}$ is Gaia's `pmra` (which already includes $\cos \delta$) and $\mu_\delta$ is `pmdec`. Both are in milliarcseconds per year and $\Delta t$ is in years, so each product is an angle in milliarcseconds. It is turned into degrees (1 degree is $3.6 \times 10^6$ milliarcseconds) before it is added to $\alpha_0$ or $\delta_0$.

### 3.5 Star naming

With a solution, each star is named from SIMBAD first, within 10 arcsec. Stars SIMBAD does not know are matched against a Gaia DR3 cone (all catalog stars within a circle around the field).

The cone's faint limit is set from the frame's magnitude zero point: the catalog magnitude a star of flux 1 would have. Each SIMBAD-named star with a catalog V magnitude gives $V + 2.5 \log_{10}(\text{flux})$, and the median over at least 5 stars is the frame's zero point. With it, the flux of the faintest detection gives the faintest magnitude the Gaia search needs. Stars neither catalog knows get a position-based name such as `FIELD_J123.4+45.6`.

A star that a catalog named keeps the catalog position when a later run only measures it: a measured center can be several arcseconds off, most of all for a saturated star (measured; see [AST-27](../validation/astrometry.md#ast-27)). Each run puts its job id on the stars before they are saved, so a stored row names the job that made it (measured; see [AST-28](../validation/astrometry.md#ast-28)).

Separations are great-circle distances (the shortest angle between two points on the sky) from `SkyCoord.separation`. The catalog match separation is the typical distance between a detected star and its catalog match:

$$\text{RMS}_\text{sep} = \sqrt{\frac{1}{N_\text{match}} \sum_{i=1}^{N_\text{match}} \Delta
\theta_i^2} \tag{4}$$

over the $N_\text{match}$ stars matched within the radius. RMS (root mean square) is the square root of the mean squared distance. It is a rough test, not a measure of the fit: wrong matches and SIMBAD's uneven position precision raise it, and the match radius caps it.

### 3.6 Residual gate

The residual $r$ (arcsec) is the map's typical position error. A position error matters in proportion to the size of a star in the image, so the gate divides it by the FWHM in arcsec. A ratio of 0.1 means the error is a tenth of the FWHM; above 0.5 the map is too loose:

$$\frac{r}{s \cdot \text{FWHM}} \le 0.5 \tag{5}$$

The residual is the first of these that was measured:

1. the RMS distance of the Gaia-matched stars under the plate solution, when the Gaia match ran (it does not depend on the solver's own fit);
2. the solver's own fit residual, which only a local solve reports;
3. the catalog match separation of Eq. 4.

The gate detail names the one used.

### 3.7 Notation

Symbols follow the architecture paper's [list of symbols](../Astrometrics_Library_Architecture.md#appendix-a-notation). The table lists only the symbols this guide adds.

| Symbol | Meaning | Unit |
| --- | --- | --- |
| $B_\text{sky}(x, y)$ | Background (sky) level at a pixel | ADU |
| $\sigma_\text{bkg}$ | Noise of the background | ADU |
| $k$ | Detection threshold, in units of the background noise | none |
| $s$ | Pixel scale | arcsec/px |
| $p_\text{px}$ | Pixel pitch (binned pixel size) | μm |
| $f_\text{tel}$ | Focal length of the telescope | mm |
| $\mu_{\alpha*}$, $\mu_\delta$ | Proper motion in right ascension (times cos δ) and in declination | mas/yr |
| $t_\text{obs}$ | Observation date | yr |
| $\Delta t$ | Elapsed time | yr |
| $\Delta \theta_i$ | Separation of star $i$ from its catalog match | arcsec |
| $N_\text{match}$ | Number of matched stars | stars |
| $r$ | Residual of the plate solution | arcsec |

## 4. Processing flow

`run_astrometry_analysis` (`runner.py`) runs `AstrometryPipelineAdapter` through `run_pipeline`. `run_pipeline` (`pipeline_base.py`) calls the adapter's four methods in order. It skips `run` only when `process_input` returns a `Result` with `has_work=False`. After `validate_output` it stores the quality summary on the target and records the run's provenance.

- **Stage 1 (`process_input`).** A no-op that returns an empty `Result`. `analyze_target` has already checked that an image path exists.
- **Stage 2 (`run`).** Runs `AstrometryPipeline.process` (detection, solve, Gaia match, header-WCS fallback; a header-only map is never written as a plate solution). It writes the solved WCS into the FITS header, fills in the target's RA/Dec when they were unset (from its SIMBAD position, with the solved image's center only as a marked, unverified fallback), and saves the stars to the shared catalog. On a stack, its last step names the stack's stars and saves the names for the viewers; an unchanged stack is skipped.
- **Stage 3 (`validate_output`).** Builds the `AstrometryQualitySummary`. The runner records `plate_solve`, then `astrometry_run_gates` adds the rest (5 run gates in all). The runner then stores the summary's numbers and the gates as quality measurements (`record_astrometry_quality`).
- **Stage 4 (`to_result_dict`).** Returns `context`, `stellar_objects`, `wcs` and `image_stats`.

### 4.1 Quality gates

A quality gate is an automatic test on a run. It passes, fails, or is "not checked" when the data it needs are missing. A failed gate is stored as a warning row, and the job's warnings list it so a person can look at it. The list below is read from the code when this guide is generated.

| Gate | Role | Defined in | What it checks |
| --- | --- | --- | --- |
| `plate_solve` | run gate | `post_processing/record_quality.py` | Fails when the image ends the run with no sky solution (pixel-to-sky map, or WCS), from the solver or from the image's own header. |
| `source_detection` | run gate | `post_processing/record_quality.py` | Fails when no star was detected. |
| `astrometric_residual` | run gate | `post_processing/record_quality.py` | Fails when the solution misses its stars by more than `MAXIMUM_RESIDUAL_FRACTION_OF_FWHM` of the FWHM (Eq. 5). Not checked when the residual (position error), pixel scale (sky angle per pixel) or FWHM is missing. |
| `catalog_matches` | run gate | `post_processing/record_quality.py` | Fails when fewer than `MINIMUM_MATCHED_STARS` stars were matched to a catalog. Not checked when the image was not solved. |
| `catalog_lookup` | run gate | `post_processing/record_quality.py` | Fails when the outside-service gateway paused a catalog (it pauses a host that keeps failing or answers too busy, and a paused catalog is answered from stored results) during the run, or when at least `MAXIMUM_FAILED_LOOKUP_FRACTION` of lookups failed. Not checked when no lookup was made. |

## 5. Tuned calibration parameters

These are the fixed limits and settings the pipeline uses. The live value is read from the code when this guide is generated. The status says how far real data back the value, with one of three labels:

- **Measured.** Chosen or confirmed from a measurement on real data.
- **Partly measured.** Backed by a measurement that is incomplete, such as synthetic (simulated) data only, one target or a small sample.
- **Design estimate.** Chosen by reasoning and not yet measured.

The labels are defined in the [validation register](../validation/index.md). Each label links to the register entry that holds the evidence: the data, the library calls, the result, and how to repeat the test on your own data. A design estimate links to the register's table of values not yet measured, which says how each one could be measured. The Notes column gives the reason for the value.

| Parameter | Live value | Status | Notes |
| --- | --- | --- | --- |
| `MAXIMUM_RESIDUAL_FRACTION_OF_FWHM` | `0.5` | Partly measured ([AST-04](../validation/astrometry.md#ast-04)) | Largest allowed residual (position error of the sky map), as a share of the FWHM. It is there to catch a failed solve, not to rank good ones. |
| `MINIMUM_MATCHED_STARS` (`record_quality`) | `20` | Partly measured ([AST-05](../validation/astrometry.md#ast-05)) | Fewest stars matched to a catalog for the residual to mean anything. |
| `MAXIMUM_FAILED_LOOKUP_FRACTION` | `0.5` | Design estimate ([astrometry design estimates](../validation/astrometry.md#design-estimates)) | Share of failed online catalog lookups at which `catalog_lookup` fails. |
| `CATALOG_MATCH_RADIUS_ARCSEC` | `10.0` arcsec | Design estimate ([astrometry design estimates](../validation/astrometry.md#design-estimates)) | Largest distance at which a detected star is paired with a SIMBAD or Gaia DR3 star. |
| `MAXIMUM_PLATE_SOLVE_SOURCES` | `100` | Design estimate ([astrometry design estimates](../validation/astrometry.md#design-estimates)) | How many of the brightest detected stars are sent to the online solver. |
| Solve minimum | 4 sources | Design estimate ([astrometry design estimates](../validation/astrometry.md#design-estimates)) | Fewest detections for a solve to be tried (`process_image`). |
| `FOCAL_LENGTH_RETRY_FACTORS` | `0.8, 1.25, 0.64, 1.5625` of the header's focal length | Partly measured ([AST-23](../validation/astrometry.md#ast-23)) | The focal lengths Siril retries with after the header's own, shorter and longer, in the order tried (Section 3.3). |
| `SOLVE_TIMEOUT_SECONDS` | `60` s | Partly measured ([AST-23](../validation/astrometry.md#ast-23)) | The longest one Siril run may take, and the time a whole solve gets when its caller names none (Section 3.3). |
| `SourceDetector` threshold | `5σ` | Design estimate ([astrometry design estimates](../validation/astrometry.md#design-estimates)) | How far a peak must stand above the sky, in standard deviations of the sky noise (Eq. 1). |
| `MINIMUM_MATCHED_STARS` (`gaia_match`) | `40` | Partly measured ([AST-02](../validation/astrometry.md#ast-02)) | Fewest Gaia-matched stars with which the solution's RMS distance to Gaia is recorded. With fewer, one or two wrong matches would dominate the RMS. |
| `GAIA_MATCH_RADIUS_PIXELS` | `4` star widths | Partly measured ([AST-02](../validation/astrometry.md#ast-02)) | How far from a detected star a Gaia star may sit and still be matched to it. |

## 6. Degraded states and fallback pathways

1. **Missing optical metadata.** `FOCALLEN` falls back to the configured focal length. Pixel size falls back from `XPIXSZ` to `PIXSIZE1` times `XBINNING`, then to `PIXSCAL`. With none of these, the solve runs with no scale hint.
2. **Too few detections (fewer than 4).** No solve is tried. A celestial WCS already in the image header is used instead. Without one, `plate_solve` fails.
3. **Solver failure.** A tried solve that finds no solution, with Siril or online, raises `PlateSolveFailedError`, whose message carries Siril's own reason. The reason is also logged as a warning. The adapter does not catch it, so the error reaches the caller: `validate_output` never runs, and no quality summary or gate is saved for that run.
4. **No Gaia stars.** The Gaia match is skipped with a flag, and the gate judges the next number. Without `DATE-OBS`, or with a cache that has no proper motions, Gaia positions stay at epoch 2016.0 with a flag.
5. **Catalog outages.** The outside-service gateway pauses a host that keeps failing or answers too busy, and the pause is shared by every process. A paused catalog is answered from stored results, with a warning. Unnamed stars keep position-based names, and `catalog_lookup` reports the outage.

## 7. Quality summary data models

Every run saves a quality summary: a record of what the run measured and how each quality gate came out. Section 7.1 lists the fields every pipeline shares. Section 7.2 lists the measurements that belong to this pipeline. The tables are read from the data models in the code.

### 7.1 Pipeline execution envelope (`AstrometryQualitySummary`)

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
| `astrometry_metrics` | `astrometricslib.models.quality.quality_summary.AstrometryPipelineQualityMetrics` | The astrometry measurements (Section 7.2). |

### 7.2 Domain scientific metrics schema (`AstrometryPipelineQualityMetrics`)

| Field name | Type | Description |
| --- | --- | --- |
| `catalog_matched_star_count` | `int` | Stars matched to a SIMBAD or Gaia DR3 entry. |
| `position_only_star_count` | `int` | Stars named only by their sky position. |
| `unresolved_star_count` | `int` | Stars with no catalog match whose sky position could not be worked out (as when the image has no pixel-to-sky map); not saved. |
| `sources_detected` | `int` | Number of star-like sources found above the sky background threshold. |
| `solve_attempted` | `bool` | Whether a plate solve (finding the pixel-to-sky map) was tried. |
| `plate_solve_succeeded` | `bool` | Whether the image ended the run with a WCS (pixel-to-sky map). |
| `simbad_matched_count` | `int` | Number of detected stars matched to an entry in SIMBAD (an online database of named objects). |
| `catalog_match_separation_rms_arcsec` | `float \| None` | Typical (RMS) distance, in arcsec, from each star to its nearest SIMBAD or Gaia DR3 catalog star. |
| `plate_solve_fit_residual_rms_arcsec` | `float \| None` | The plate solver's own measure of its fit error, in arcsec. |
| `plate_solve_matched_star_count` | `int \| None` | Number of stars the solver used to build the WCS (pixel-to-sky map). |
| `gaia_match_rms_arcsec` | `float \| None` | Typical (RMS) distance to Gaia DR3 stars under the plate solution. |
| `gaia_match_star_count` | `int \| None` | Stars used in the Gaia match. |
| `astrometry_flags` | `list[str]` | Warnings about conditions that limit the accuracy of the sky positions. |
| `extended_detections_dropped_count` | `int` | Quality metric attribute. |
| `point_source_warnings` | `list[str]` | Quality metric attribute. |
| `gaia_tiles_count` | `int` | Quality metric attribute. |
| `gaia_tiles_missing_count` | `int` | Quality metric attribute. |
| `plate_scale_arcsec_per_pixel` | `float \| None` | Pixel scale: the sky angle one pixel covers, in arcsec/pixel. |
| `star_fwhm_px` | `float \| None` | Median FWHM across the image, in pixels. |
| `remote_catalog_queries_attempted` | `int` | Number of online catalog requests started. |
| `remote_catalog_queries_failed` | `int` | Number of online catalog requests that timed out or failed. |
| `remote_catalog_circuit_breaker_tripped` | `bool` | True if repeated network failures switched off further online catalog requests. |
| `plate_solve_attempts` | `int` | Number of plate-solve tries. |
