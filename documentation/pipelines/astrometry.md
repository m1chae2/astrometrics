# Astrometry

The astrometry pipeline works out where an image points on the sky and which stars it contains. It produces a plate solution (the pixel-to-sky mapping saved in the image header) and a named list of the stars in a stack. It runs first among the analysis pipelines, because [photometry](photometry.md) and [spectroscopy](spectroscopy.md) read its solution and its star names. In the app it runs from Analyze Target or from the Astrometry overlay.

## Inputs

- A stack, or any FITS image, chosen by the caller. The pipeline reads the image pixels and the header: pixel size, focal length, binning, aperture, exposure and the observation date (`DATE-OBS`).
- A starting position and pixel scale for the solver. The scale is computed from the header's pixel size and focal length, with a margin of 5 percent either way.
- Gaia DR3, the European Space Agency's catalog of precise star positions, held as a local cache of sky tiles. Missing tiles are downloaded.
- SIMBAD, an online database of named objects, which supplies common names, object types and the type and size of the target.
- The camera profile, which gives the depth of the Gaia search (see stage 5).
- Settings under `[Processing.Astrometry]`, such as `maximum_identified_stars`, which limits how many of the brightest stars one image identifies.

## Stages

1. **Detect stars** (`astrometricslib/pipelines/astrometry/pre_processing/`). The finder subtracts a map of the varying sky background, then slides a star-shaped template over the image to find points of light. A second search at twice the template width recovers very bright, wide stars that the first search rejects. Detections that overlap are merged. The finder sizes its template from the blob width, the spread of the light around the brightest sources, which gives more catalog matches than sizing it from the star width.
2. **Test for point sources** (`astrometricslib/pipelines/astrometry/processing/`). Galaxy cores and knots look like stars to the finder. The pipeline builds the image's own star shape from clean stars, fits each detection with it, and converts the fit quality into a probability that the detection is a point source. Detections below a probability of 0.05 are dropped and listed with the reason. A color frame and a saturated star are not tested.
3. **Plate solve** (`processing/`). Plate solving matches the pattern of detected stars to a reference catalog and returns the center, rotation and pixel scale as a World Coordinate System (WCS). An image with a starting position is solved by the local solver in Siril. An image without one goes to the online astrometry.net service. At least 4 detections are needed.
4. **Fill the Gaia tiles** (`processing/`). The pipeline lists every sky tile under the image corners and downloads those the cache lacks, asking the ESA archive first and VizieR second. A tile is used only when it is complete to the search depth, because a missing faint star could let a neighbor take its identity.
5. **Move Gaia to the image date** (`processing/`). Gaia positions refer to the year 2016.0. The pipeline applies each star's proper motion (its yearly drift across the sky) to reach the date of the image. The search depth is predicted from the aperture, camera sensitivity, read noise, pixel scale and exposure.
6. **Measure the solution against Gaia** (`processing/`). Each detection is matched to the nearest Gaia star. Matches far from the median distance, such as blends and wrong matches, are removed by sigma clipping, which repeats until the set is stable. The root mean square (RMS) distance of the rest measures the solution independently of the solver's own fit. The pipeline does not change the solution. With fewer than 40 matches no RMS is recorded.
7. **Name the stars** (`processing/`). Each detection is placed on the sky through the full solution, including distortion terms, and matched to the nearest catalog entry within 10 arcsec. SIMBAD is checked first because it carries common names. Gaia is checked second. A star in neither catalog receives a position-only id. A star that Gaia lists is saved under its Gaia number, with its SIMBAD name as the display name. Where two entries are too close to separate, the brighter one is chosen. A target that is a galaxy, nebula or cluster also gets a region hint for later measurements.
8. **Record quality** (`astrometricslib/pipelines/astrometry/post_processing/`). Each match keeps its catalog, its distance and a flag for a crowded pick. The run builds five pass/fail gates, counts the clipped pixels at the target in each raw frame, and computes the residual that noise alone should leave. The stage also writes the solution into the image header and fills in a target position that is empty.

The `utilities/` folder holds a batch tool that fills the Gaia cache for every target before parallel processing, so that worker processes do not all query the online catalog at once.

## Outputs

- `PlateSolution`: center (`ra_deg`, `dec_deg`), `pixel_scale_arcsec`, `rotation_deg`, image size and the mapping as header cards in `wcs_header`.
- `target.stacks[i].wcs` and `target.stacks[i].field_stars`: the solution and the named stars of one stack. The names are also saved as `<stack>_identification.json`, with a small `<stack>_labels.json` beside it.
- `stack.quality.astrometry`: the run summary, which includes the gates, the residuals and `astrometry_flags`.
- `ProcessTargetResult`: the return value of a run, with the astrometry result under `results["astrometry"]`.
- Quality measurements stored for each run, readable through `astrometrics.quality.records`.

The star catalog keeps only stars that have a light curve or a spectrum. Astrometry updates the names and positions of stars already saved and does not create records.

## Quality checks

- **Gates.** `plate_solve` fails when the image is not solved. `source_detection` fails when no star is found. `catalog_matches` fails when fewer than 20 stars match a catalog. `astrometric_residual` fails when the solution misses its stars by more than half a star's width. `catalog_lookup` fails when half or more of the lookups fail or the service gateway paused a catalog. A check that could not look is `not_checked`, never passed.
- **Residuals.** The gate uses the Gaia match RMS first, then the solver's own fit residual, then the catalog match separation. The last is the RMS distance from each detection to its catalog star and cannot exceed the 10 arcsec match radius.
- **Flags.** `gaia_tiles_missing` means some tiles were not available and the stars there keep position-only names. `gaia_depth_exceeded` means the image shows stars fainter than the search depth. `gaia_proper_motion_unknown` and `gaia_epoch_unknown` mean positions could not be moved to the image date. `gaia_match_skipped` means no Gaia RMS was measured. `extended_detections_dropped` records that the point-source test removed detections.
- **Unreachable services.** An unreachable catalog is a status, not an error. The run falls back to stored answers and says so in the summary.

The status of each limit (Measured, Partly measured, Design estimate) is listed on the [parameters](../api/parameters.md) page.

## Running it

In the app, open the Image Processing view. The Astrometry button shows or hides star names over the image. The first click names the stars of the stack as a job and plate solves the stack first if it has no solution. A circle marks a named star, a dashed circle marks a detection with no catalog star, and a cross marks a catalog star the finder missed. Clicking a star opens its profile. Analyze Target runs astrometry, photometry and spectroscopy, and its arrow menu runs Astrometry alone. In the Observatory Manager, Start Alignment centers the selected target by plate solving.

In Python:

```python
from astrometricslib import Astrometrics, get_configuration

astrometrics = Astrometrics(get_configuration())
target = astrometrics.targets.get("M 13")
stack = target.stacks[0]

result = astrometrics.processing.astrometry.run(target, stack)
print(result.results["astrometry"].get("wcs") is not None)

solution = astrometrics.processing.astrometry.solve("/path/to/image.fits")
print(solution.ra_deg, solution.dec_deg, solution.pixel_scale_arcsec)
```

`run` skips a stack on which nothing has changed unless `force=True` is given. `solve` returns `None` when the image cannot be solved and writes nothing.

## Related pages

- [Stacking](stacking.md)
- [Photometry](photometry.md)
- [Quality checks](../introduction/judging_quality.md)
- [User manual](../user_interface/user_guides/User_Manual.md)
