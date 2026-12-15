# Astrometry processing

This stage takes the star-like points that pre-processing found and turns them into named, identified stars with known sky positions. This is where the pipeline moves from points in an image to specific stars that it can look up.

Terms are defined in the [glossary](../../../../documentation/Glossary.md). This document also defines each term the first time it appears.

## What this stage does, in order

These terms appear throughout:

- *Plate solving* is working out where in the sky an image points, and how it is turned and scaled, by matching its pattern of stars to a reference star catalog.
- *SIMBAD* is an online database of named astronomical objects. *Gaia* is the European Space Agency's star-mapping satellite, whose catalog lists precise positions for over a billion stars.
- *Magnitude* is the astronomer's brightness scale, where larger numbers are fainter.
- *Proper motion* is a star's slow drift across the sky, per year. An *epoch* is the date a catalog position refers to.

The steps are:

1. Solve the field. Using the brightest detected points, the pipeline works out exactly where in the sky the image is pointing and how it is oriented. This is called plate solving. If the pipeline detects fewer than 4 points, it skips plate solving for this image. An image with a start position is solved by Siril on this computer. An image with no start position goes to the online solver. If Siril fails, the error carries Siril's reason (partly measured).
    - The pipeline gives the solver a pixel scale range (how much sky one pixel covers) computed from the header's pixel size and the focal length, from 5% below to 5% above that value (design estimate).
    - The pixel size is `XPIXSZ`, which already includes binning (combining neighboring pixels into one). Only when `XPIXSZ` is missing does the pipeline use `PIXSIZE1` (the camera's own unbinned pixel size) times `XBINNING`.
    - When the solver reports how well its fit matched its reference stars, the pipeline keeps the fit residual and the matched-star count. The fit residual is the typical leftover distance between fitted and reference star positions, in arcsec (1/3600°). The quality gate reads them.
2. Look up each star. Once the pipeline knows the image's sky position, it can translate every detected point into a real sky coordinate. It then checks each one against star catalogs in a fixed order:
    - First, it checks SIMBAD for a known, named star at that position. A matched star is stored at the catalog's position, not the position measured on the image.
    - If SIMBAD has no match, it checks the Gaia catalog instead. Before naming, the pipeline fills every Gaia sky tile under the image's corners to a depth predicted from the equipment, and matches only against tiles that are complete to that depth (see the [astrometry README](../README.md#gaia-positions-proper-motion-and-search-depth)). Before it matches, the pipeline moves each Gaia position from epoch 2016.0 to the image's `DATE-OBS` (the observation date in the FITS image header) using the star's proper motion.
    - If neither catalog has a match, it gives the star a name based on its coordinates, so the star still has a stable, permanent identity.
3. Name no star without a solution. An image that cannot be plate solved gets no catalog names: its detections keep their `Star_<n>` ids. In particular the position the mount reported never names a star, because the mount can be minutes of arc (sixtieths of a degree) off and the nearest catalog entry is then often the wrong star. A spectral stack (a stacked image taken through a grating, which spreads each star into a spectrum trail of colors) is read with the solution of the target's normal stack or its own (see [the spectroscopy README](../../spectroscopy/README.md)). The earlier rule that named the center star from the mount's position, and its three limits, were retired (the evidence was partly measured).
4. Handle crowded stars. When two catalog entries sit close enough together that the image cannot tell them apart (within 3 arcsec), the pipeline picks the brighter of the two rather than choosing at random (partly measured).
5. Record the match separation and the flags. Each catalog match stores its distance from the detected star. The RMS (root mean square: square each distance, average, take the root) of those distances is the catalog match separation, a rough check that is separate from the solver's fit residual. The pipeline also records flags when Gaia tiles under the image were missing, when the image shows stars fainter than the Gaia depth, when proper motions or the observation date were missing, or when `XBINNING` and `YBINNING` differ. The [astrometry README](../README.md#gaia-positions-proper-motion-and-search-depth) explains each flag.
6. Limit how many stars are identified. Catalog lookups take time, so a caller can limit the pipeline to identifying only the brightest handful of stars rather than every one detected.

Plate solving has to happen before catalog lookup, because a catalog can only be searched once the pipeline knows which part of the sky it is looking at. Within catalog lookup, the pipeline checks SIMBAD before Gaia because SIMBAD carries a star's common name, which is more useful to a person reading the results than a catalog ID alone.

## Settings

| Setting | Default | Effect |
| --- | --- | --- |
| `maximum_identified_stars` in `[Processing.Astrometry]` | 500 (design estimate) | Limits how many of the brightest stars the stage identifies in one image. It does not limit the stack's identification file, which photometry reads for its star list |
| Gaia search and match constants | See the [astrometry README](../README.md#settings) | Set the depth of the Gaia search and the rules for the Gaia match |

## Quality metrics

| Field | Unit | Limit (status) | High or low means | Read by |
| --- | --- | --- | --- | --- |
| `plate_solve_fit_residual_rms_arcsec` | arcsec | Half a star's width (partly measured) | The solver's own RMS fit residual. High means a poor fit | The `astrometric_residual` gate |
| `plate_solve_matched_star_count` | Stars | None | How many stars the solver matched | The `astrometric_residual` gate |
| `catalog_match_separation_rms_arcsec` | arcsec | Within the 10 arcsec match radius (design estimate) | The RMS distance from each detected star to its catalog match. High means wrong matches | The `astrometric_residual` gate, as a fallback |
| `astrometry_flags` | Flag strings | None | Soft warnings about the Gaia search, the observation date or the binning cards | People reading the summary |

## Files

- `star_identifier.py`: `StarIdentifier`, which runs detection, plate solving and naming for one image (`process_image`) and holds the run's results and flags. It builds on three layers, each in its own module, and each may use the layers below it:
  - `gaia_field_matching.py` (lowest): the run's state, the projection of stars onto the sky, and the Gaia naming. Gaia positions are moved to the image's date first. Its check of the Gaia query depth estimates the faintest detected star's G magnitude from the stars Gaia matched only, because a SIMBAD match carries a V magnitude.
  - `simbad_matching.py`: the SIMBAD region query and naming, the rule for a star beside a brighter entry it cannot be told apart from, and `identify_stars_with_wcs`, which names stars SIMBAD first, then Gaia, then by position.
  - `plate_solution_steps.py`: the scale hints for the solver and the Gaia match of the solution.
- `star_detection.py`: `find_unique_stars` (detection without duplicates, on a block-averaged copy of a color frame) and the estimate of the faintest detected magnitude.
- `gaia_tile_queries.py`: downloads Gaia tiles (VizieR, then the ESA archive) and keeps each run's tallies of lookups and failures.
- `catalog_matching.py`: the matching step `StarIdentifier` and `stack_identification.py` share. `pixels_to_sky` places detections on the sky through the full plate solution, distortion terms (SIP) included, and `nearest_catalog_entries` gives each one's nearest SIMBAD or Gaia star and its distance. Both then name a SIMBAD star with `catalog_star_identity.name_simbad_star` and a Gaia star as `Gaia DR3 <number>` (`utilities/gaia_record_ids.py`), so an image and the library give a star the same name and id.
- `gaia_match.py`: the Gaia match: the RMS distance of the detected stars to the Gaia stars under the solved sky map (the sky map is not changed), and `record_plate_scale`.
- `gaia_depth.py`: predicts how faint a Gaia query must go, from the equipment (aperture, camera sensitivity and read noise, pixel scale, sky rate and exposure); `predict_gaia_depth_from_header` reads these from a FITS header. It finds the Gaia magnitude where a star's light in a circle one star width in radius is 11.6 times the noise in that circle, adds 1 magnitude and stops at G 21. When an input is missing, it returns the offline default depth and says why (partly measured).
- `stack_identification.py`: names every detection of an imaging stack as the last step of an astrometry run: the stack's plate solution (the run's own, else reused when `PLTSOLVD`, else solved and saved), its saved detections, the Gaia tiles under it and, when online, SIMBAD's most familiar name (`catalog_star_identity.most_familiar_name`). Each named star carries `library_id`, the id the library saves its record under (SIMBAD's record id, else `Gaia DR3 <number>`), so the viewer and `visualization.plot_image` find the record without guessing; a file saved before this field existed gets it when read. It also lists the Gaia stars one magnitude brighter than the predicted limit that have no detection. Rows SIMBAD returns for one Gaia star are joined, so a star always gets the same name; its other SIMBAD names become aliases of the star's saved record when the library already has one (no record is created). The result is saved as `<stack>_identification.json`, with a small `<stack>_labels.json` of the matched stars beside it. When the stack's saved solution was not refit to Gaia, it refits the solution to the Gaia stars it has just filled and saves the accepted refit with the stack (`_refit_and_save_solution`; see the [astrometry README](../README.md#measuring-the-solution-against-gaia)).
- `field_objects.py`: tests which SIMBAD galaxies, nebulae and groups a stack shows (seen when the surface brightness inside the outline is above the sky, or, for a small object, when it holds more extended detections than chance; both results are kept) and gives their outlines in pixels.
- `gaia_field_stars.py`: lists the Gaia cache tiles under an image, downloads the missing ones (a tile at the row limit as its four children) and reads the stars of the complete ones.

## Detections for the viewer

`detections.py` has `measure_detections_in_file(path)`, the code behind `quality.blocks.measure_stars(path)`. It reads one image and calls `find_unique_stars` in `star_detection.py`, the function `StarIdentifier.detect_stars` calls, with a `SourceDetector` built with `keep_close_pairs`. The viewer and the star naming (`stack_identification.py`) therefore keep close pairs (`VIEWING_SEPARATION_KERNEL_WIDTHS`, Measured), while the run's own list for plate solving still drops the fainter star of a close pair. A color frame is searched on a block-averaged copy, and each star's position is scaled back to full size once (design estimate). Saved lists carry the finder's settings, including every value of the point-source test, so an older list is found again, and a list saved with the wrong color positions or before the test is measured again (the file version was raised to 5). The file also lists the detections the test dropped, with their scores and the reason. The function then measures the image's own star width (`measure_fwhm_from_data`, put on the one star-width scale) in a parameter context of its own, and gives the photometry circle radius (`APERTURE_RADIUS_PX`) for that width, so the circle fits this image whichever setup is active. It stores nothing but the saved list.

`point_source_test.py` tells stars from galaxy cores and knots. `find_unique_stars` calls `score_point_sources` once, after the merge of double reports, and drops every detection whose probability of being a point source is below 0.05 (`POINT_SOURCE_DROP_PROBABILITY`). The test builds the image's own star shape from clean stars (photutils `EPSFBuilder`, one shape per cell of a 3 by 3 grid, else one shape, else no test), fits every detection with it (`PSFPhotometry`) and turns `qfit`, `cfit` and the signal-to-noise ratio into a probability with Bayes' rule. The star case comes from the noise and the image's own clean stars. The extended case is a fixed number of synthetic exponential disks made from the same star shape. Neither needs a simulation on the image, and the test takes seconds to about a minute on a 3000 by 3000 image, mostly the star-shape build (partly measured). The shape builds and the long lists of fits run in several processes (`workers_per_job` in `[Processing.Parallelism]`, "auto" by default, 1 for none); the numbers do not depend on the count. A saturated star is not tested. A caller that needs the raw finder (frame measurement, star widths, stacking alignment, asteroid detection, live centering, the small box of `find_star_centers`) passes `test_point_sources=False` or does not call `find_unique_stars`. The result of the last call is on `detector.last_point_source_report`; `StarIdentifier` turns it into the flags `extended_detections_dropped` and `point_source_test_limited` and the two notices of the run's job warnings. A color frame is not tested, because the Nikon D5300 is not validated.

For exact behavior, read the code.
