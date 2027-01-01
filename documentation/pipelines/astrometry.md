# Astrometry

Astrometry works out where an image points on the sky and which stars it contains. The pipeline finds the stars, matches their pattern to a star catalog, and saves the result as a [plate solution](../basics/sky_positions.md#plate-solving). It then names the stars, which gives a named star list for a stack. The [photometry](photometry.md) and [spectroscopy](spectroscopy.md) pipelines read these results, so astrometry runs first. This page explains the processing steps, the results, the desktop app controls and the quality checks of astrometry.

:::{figure} ../_static/diagrams/astrometry.svg
:alt: The seven steps of astrometry, from a stack to a plate solution and named stars stored in the library.
:width: 100%

The steps of astrometry, in order. A dashed box holds the detections and matches a step sets aside.
:::

## Process

:::{admonition} In Python
:class: python-call

- {py:attr}`astrometrics.processing.astrometry.run(stack) <astrometricslib.ProcessingPipelines.astrometry>` runs every step below. The stack is an entry of `target.stacks`.
:::

1. **Detect stars.** The pipeline subtracts the varying sky background and searches the image for star-shaped points of light. A second search recovers very bright, wide stars.

   :::{admonition} Tools used
   :class: tip
   - Sky background: [`photutils.background.Background2D`](https://photutils.readthedocs.io/en/stable/api/photutils.background.Background2D.html).
   - Star search: [`photutils.detection.DAOStarFinder`](https://photutils.readthedocs.io/en/stable/api/photutils.detection.DAOStarFinder.html).
   :::
2. **Remove non-stellar detections.** Galaxy cores and small knots can look like stars. The pipeline drops detections that do not fit the star shape of the image. It skips this step on spectrum stacks, where each star is a streak. A very bright star often does not fit the shape either, so once the image is solved, a detection that a bright catalog star sits on is put back.

   :::{admonition} Tools used
   :class: tip
   - Star shape model: [`photutils.psf.EPSFBuilder`](https://photutils.readthedocs.io/en/stable/api/photutils.psf.EPSFBuilder.html).
   - Fit of each detection: [`photutils.psf.PSFPhotometry`](https://photutils.readthedocs.io/en/stable/api/photutils.psf.PSFPhotometry.html).
   :::
3. **Solve the plate.** The solver returns the center, rotation and scale of the image. Siril solves on this computer when the image header holds a starting position, which the capture software records from the mount. Otherwise the online astrometry.net service is used.

   :::{admonition} Tools used
   :class: tip
   - Local solver: [Siril plate solving](https://siril.readthedocs.io/en/stable/astrometry/platesolving.html).
   - Online solver: [`astroquery.astrometry_net.AstrometryNet`](https://astroquery.readthedocs.io/en/latest/astrometry_net/astrometry_net.html), using the [astrometry.net](https://astrometry.net/use.html) service.
   :::

   :::{admonition} In Python
   :class: python-call

   - {py:attr}`astrometrics.processing.astrometry.solve("image.fits") <astrometricslib.ProcessingPipelines.astrometry>` solves one image file and returns its center and scale, without the other steps. It returns `None` when the image has too few stars.
   :::
4. **Prepare Gaia.** Gaia is a European Space Agency catalog of precise star positions. The app downloads the part of the catalog around a target when the target is added, so there is usually nothing to download later. If a part is still missing, the pipeline downloads it. If you have the [Gaia star catalog](../Installation.md#download-the-gaia-star-catalog) on your computer, the pipeline reads it first and downloads only fainter stars. It then moves each star to the date of the image, because stars shift slightly across the sky over the years (the star's proper motion). The proper motion is a catalog value. It is used to compare positions and to identify stars, never to place a measurement. Learn more: [*Astronomy 2e*, 17.4 Using Spectra to Measure Stellar Radius, Composition, and Motion](https://openstax.org/books/astronomy-2e/pages/17-4-using-spectra-to-measure-stellar-radius-composition-and-motion).

   :::{admonition} Tools used
   :class: tip
   - Catalog download: [`astroquery.gaia.Gaia`](https://astroquery.readthedocs.io/en/latest/gaia/gaia.html), using the [Gaia archive](https://gea.esac.esa.int/archive/documentation/).
   :::
5. **Measure the solution.** Each detection is matched to the nearest Gaia star. Poor matches, such as blends, are discarded. The average distance of the remaining matches measures the fit.

   :::{admonition} Tools used
   :class: tip
   - Nearest-star matching: [`astropy.coordinates.SkyCoord.match_to_catalog_sky`](https://docs.astropy.org/en/stable/api/astropy.coordinates.SkyCoord.html#astropy.coordinates.SkyCoord.match_to_catalog_sky).
   :::
6. **Name the stars.** Each detection is matched to SIMBAD, an online database of named objects, and then to Gaia. A star in neither catalog receives a name based on its position. SIMBAD is asked once for the field. When it does not answer in time, the run stops asking it, names the stars from Gaia alone and says so. By default the app does not ask SIMBAD during analysis. It names stars and objects from the offline star-name and galaxy catalogs and from SIMBAD answers it stored earlier, and the run notes that live SIMBAD is off. The Ask SIMBAD online setting turns the live question back on, and it stays on when the offline catalogs are not installed. Only the stars that were detected are stored. A catalog star that the image did not show is marked in the viewer but gets no record. The pipeline also looks for the galaxies, nebulae and named galaxy groups of the field. After the plate solve, the offline catalog lists each one whose center falls inside the picture; online SIMBAD adds galaxy groups only when its setting is on. The catalog only proposes candidates. Each one is tested in your own stack, and it counts as seen in three cases. Its outline holds light that stands clearly above empty sky patches measured the same way. Or it is small, and its outline holds more fuzzy detections than chance gives. Or it is larger than the frame and covers the frame's center, as M 31 does. A group counts when one of its members is seen, and its members count as galaxies. Objects that are not seen are not stored. Spectrum stacks are not searched. A galaxy that sits inside a larger galaxy keeps its own label. Learn more: [*Introductory Statistics 2e*, 9.4 Rare Events, the Sample, Decision and Conclusion](https://openstax.org/books/introductory-statistics-2e/pages/9-4-rare-events-the-sample-decision-and-conclusion). A very bright star is overexposed, so its image is a flat white patch with no clear middle. Such a patch gets the name of the bright catalog star that lies inside it, even when the star finder found nothing there.

   :::{admonition} Tools used
   :class: tip
   - Name lookup: [`astroquery.simbad.SimbadClass`](https://astroquery.readthedocs.io/en/latest/simbad/simbad.html), using the [SIMBAD database](https://simbad.cds.unistra.fr/guide/).
   :::
7. **Save the solution.** The solution is written into the image header.

## Results

- A plate solution, a list of detections for the stack, and a list of seen galaxies and nebulae. A detection holds the star name, the pixel position, the flux and, for monochrome frames, the width of the star (`fwhm`), measured with photutils. Color frames leave the width empty.
- For each detected star, the position that the app measured through the plate solution, stored with its error bar and its date. The catalog position, name, type and magnitude of the star are stored apart from it, as catalog values.
- Quality measurements and warning flags, including how far each measured position lies from its catalog position. The catalog position is first moved to the date of the image, so a star with a large proper motion does not look like a bad match.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.visualization.plot_astrometry(stack) <astrometricslib.Visualization.plot_astrometry>` draws the solved star field with its catalog stars.
- The [star identification notebook](../notebooks/astrometrics/user_guide/03_star_identification.ipynb) runs these calls on sample data.
:::

## In the desktop app

Open the Image Processing view. Analyze Target runs astrometry, photometry and spectroscopy, and the arrow menu of Analyze Target runs Astrometry alone. The Astrometry button shows or hides star names over the image. A circle marks a named star, a dashed circle marks a detection with no catalog star, and a cross marks a catalog star that the pipeline did not detect. Galaxies, nebulae and galaxy groups appear as light-green outlines with names.

## Quality checks

The pipeline checks that the image was solved, that stars were found, that enough stars match a catalog, that the solution fits its stars closely and that the catalog lookups worked. A failed check appears as a warning with the run summary. Flags note missing catalog data, stars fainter than the search reaches, and positions that could not be moved to the image date. An unreachable catalog is shown as a status, and the run uses stored answers.

## Summary

- Astrometry finds the stars in a stack and solves the plate to give the pointing of the image.
- The pipeline matches the stars to catalogs and names them. It stores the measured position of each detected star apart from the catalog values.
- Photometry and spectroscopy read these results, so astrometry runs first.

## Sections

- [Sky positions](../basics/sky_positions.md)
- [Stacking](stacking.md)
- [Photometry](photometry.md)
- [Spectroscopy](spectroscopy.md)
- [Asteroid detection](asteroid_detection.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Identifying stars](../tutorials/identifying_stars.md)
