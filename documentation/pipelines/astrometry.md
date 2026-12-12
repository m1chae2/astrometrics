# Astrometry

Astrometry works out where an image points on the sky and which stars it contains. The pipeline finds the stars in an image, matches their pattern to a star catalog, and saves the result as a plate solution, a mapping from pixel positions to sky positions. It then names the stars. It produces the plate solution and a list of named stars for a stack.

The [photometry](photometry.md) and [spectroscopy](spectroscopy.md) pipelines read these results, so astrometry runs first.

## Process

:::{admonition} In Python
:class: python-call

{py:attr}`astrometrics.processing.astrometry.run(target, stack) <astrometricslib.ProcessingPipelines.astrometry>` runs every step below on a stack, an entry of `target.stacks`.
:::

1. **Detect stars.** The pipeline subtracts the varying sky background and searches the image for star-shaped points of light. A second search recovers very bright, wide stars.

   :::{admonition} Tools used
   :class: tip
   - Sky background: [`photutils.background.Background2D`](https://photutils.readthedocs.io/en/stable/api/photutils.background.Background2D.html).
   - Star search: [`photutils.detection.DAOStarFinder`](https://photutils.readthedocs.io/en/stable/api/photutils.detection.DAOStarFinder.html).
   :::
2. **Remove non-stellar detections.** Galaxy cores and small knots can look like stars. The pipeline compares each detection with the star shape of the image and drops those that do not fit. Dropped detections are listed with the reason.

   :::{admonition} Tools used
   :class: tip
   - Star shape model: [`photutils.psf.EPSFBuilder`](https://photutils.readthedocs.io/en/stable/api/photutils.psf.EPSFBuilder.html).
   - Fit of each detection: [`photutils.psf.IterativePSFPhotometry`](https://photutils.readthedocs.io/en/stable/api/photutils.psf.IterativePSFPhotometry.html).
   :::
3. **Solve the plate.** Plate solving matches the pattern of detected stars to a reference catalog. It returns the center, rotation and scale of the image. The local solver in Siril is used when a starting position is known. Otherwise the online astrometry.net service is used.

   :::{admonition} Tools used
   :class: tip
   - Local solver: [Siril plate solving](https://siril.readthedocs.io/en/stable/astrometry/platesolving.html).
   - Online solver: [`astroquery.astrometry_net.AstrometryNet`](https://astroquery.readthedocs.io/en/latest/astrometry_net/astrometry_net.html), using the [astrometry.net](https://astrometry.net/use.html) service.
   :::

   :::{admonition} In Python
   :class: python-call

   {py:attr}`astrometrics.processing.astrometry.solve("image.fits") <astrometricslib.ProcessingPipelines.astrometry>` solves one image file and returns its center and scale, without the other steps. It returns `None` when the image has too few stars.
   :::
4. **Prepare Gaia.** Gaia is a European Space Agency catalog of precise star positions. The pipeline downloads the sky tiles that cover the image if they are not stored. It then moves each star to the date of the image, because stars drift slowly across the sky.

   :::{admonition} Tools used
   :class: tip
   - Catalog download: [`astroquery.gaia.Gaia`](https://astroquery.readthedocs.io/en/latest/gaia/gaia.html), using the [Gaia archive](https://gea.esac.esa.int/archive/documentation/).
   :::
5. **Measure the solution.** Each detection is matched to the nearest Gaia star. Poor matches, such as blends, are discarded, and the average distance of the remaining matches measures how well the solution fits.

   :::{admonition} Tools used
   :class: tip
   - Nearest-star matching: [`astropy.coordinates.SkyCoord.match_to_catalog_sky`](https://docs.astropy.org/en/stable/api/astropy.coordinates.SkyCoord.html#astropy.coordinates.SkyCoord.match_to_catalog_sky).
   :::
6. **Name the stars.** Each detection is matched to SIMBAD, an online database of named objects, and then to Gaia. A star in neither catalog receives a name based on its position. The pipeline also looks up the type and size of the target.

   :::{admonition} Tools used
   :class: tip
   - Name lookup: [`astroquery.simbad.SimbadClass`](https://astroquery.readthedocs.io/en/latest/simbad/simbad.html), using the [SIMBAD database](https://simbad.cds.unistra.fr/guide/).
   :::
7. **Save the solution.** The solution is written into the image header, and the quality measurements are stored.

## Results

- A plate solution and a named star list for the stack.
- Quality measurements and warning flags for the run.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.visualization.plot_astrometry(target) <astrometricslib.Visualization.plot_astrometry>` draws the solved star field with its catalog stars.
- The [star identification notebook](../notebooks/astrometrics/user_guide/03_star_identification.ipynb) runs these calls on sample data.
:::

In the desktop app, open the Image Processing view. The Astrometry button shows or hides star names over the image. The first click names the stars and, if the stack has no solution, solves it first. A circle marks a named star. A dashed circle marks a detection with no catalog star. A cross marks a catalog star that the pipeline did not detect. Click a star to open its profile. Analyze Target runs astrometry, photometry and spectroscopy, and its arrow menu runs Astrometry alone. In the Observatory Manager, Start Alignment centers the selected target by plate solving.

## Quality checks

The pipeline checks that the image was solved, that stars were found, that enough stars match a catalog, and that the solution fits its stars closely. It also checks that the catalog lookups worked. A failed check appears as a warning with the run summary. Flags note missing Gaia tiles, stars fainter than the catalog search reaches, and positions that could not be moved to the image date. An unreachable catalog is shown as a status, and the run uses stored answers.

## Related pages

- [Sky positions](../basics/sky_positions.md)
- [Stacking](stacking.md)
- [Photometry](photometry.md)
- [Spectroscopy](spectroscopy.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Identifying stars](../tutorials/identifying_stars.md)
