# Photometry

Photometry measures how bright stars are. A star that changes in brightness may be a pulsating star, an eclipsing pair of stars or a star with a planet passing in front of it. The pipeline measures every star in each frame, removes changes that affect the whole frame, such as thin cloud, and flags stars that change more than noise explains. It produces a [light curve](../basics/brightness.md#light-curves) for each star that is bright enough. The stack needs a plate solution from [astrometry](astrometry.md). This page explains the processing steps, the results, the desktop app controls and the quality checks of photometry.

:::{figure} ../_static/diagrams/photometry.svg
:alt: The eight steps of photometry, from light frames, calibration frames and a plate-solved stack to light curves and variability results stored in the star record.
:width: 100%

The steps of photometry, in order. A dashed box holds the frames a step sets aside.
:::

## Process

:::{admonition} In Python
:class: python-call

- {py:attr}`astrometrics.processing.photometry.run(stack) <astrometricslib.ProcessingPipelines.photometry>` runs every step below. The stack is an entry of `target.stacks`.
:::

1. **Group frames by night.** The frames of one night with the same camera settings are measured together. Frames set aside by stacking are skipped.
2. **Locate the stars in each frame.** The stack supplies the star list and the plate solution. The pipeline finds each star in each frame from the record of how the stack lined up the frames, so that drift and field rotation are followed.

   :::{admonition} Tools used
   :class: tip
   - Star positions in each frame: [`photutils.centroids.centroid_sources`](https://photutils.readthedocs.io/en/stable/api/photutils.centroids.centroid_sources.html) with the [`photutils.centroids.centroid_com`](https://photutils.readthedocs.io/en/stable/api/photutils.centroids.centroid_com.html) method.
   - Pixel-to-sky fit: [`astropy.wcs.utils.fit_wcs_from_points`](https://docs.astropy.org/en/stable/api/astropy.wcs.utils.fit_wcs_from_points.html).
   :::
3. **Calibrate each frame.** The camera adds a fixed offset (the bias) and a dark signal from its own warmth to every pixel, and the telescope dims the corners of the picture (vignetting). The pipeline subtracts the dark frame, or the bias frame when no dark frame fits, and divides by the flat field. It picks the frames by the same rules as [stacking](stacking.md). A flat taken with another telescope is not used. When a frame has no matching flat or dark, the pipeline measures it without and the job says so. A flat cannot be checked for how the camera was turned, so take new flats after turning or cleaning the camera. Learn more: [*Astronomy 2e*, 6.3 Visible-Light Detectors and Instruments](https://openstax.org/books/astronomy-2e/pages/6-3-visible-light-detectors-and-instruments).

   :::{admonition} Tools used
   :class: tip
   - Master calibration frames: Siril's `stack` and `calibrate` commands.
   :::
4. **Measure the brightness.** Aperture photometry adds up the light inside a small circle around the star and subtracts the sky level measured in a ring around it. Each measurement receives an error estimate, made from the particles of light (photons) of the star and the sky, the dark signal and the noise of reading out the camera. It leaves out the noise of the calibration frames themselves, which is the same in every frame that uses them. A point where the star reached the saturation level of the camera in the raw frame is kept and flagged, and later steps leave it out. The magnitude of a point is instrumental: it comes from the star's own light and is not tied to a catalog scale. Learn more: [*Astronomy 2e*, 17.1 The Brightness of Stars](https://openstax.org/books/astronomy-2e/pages/17-1-the-brightness-of-stars).

   :::{admonition} Tools used
   :class: tip
   - Aperture and sky ring: [`photutils.aperture.CircularAperture`](https://photutils.readthedocs.io/en/stable/api/photutils.aperture.CircularAperture.html) and [`photutils.aperture.CircularAnnulus`](https://photutils.readthedocs.io/en/stable/api/photutils.aperture.CircularAnnulus.html).
   :::
5. **Convert the times.** Each time is converted to BJD_TDB, the barycentric Julian date in the TDB time scale. It removes the shift in timing caused by the motion of Earth around the Sun.

   :::{admonition} Tools used
   :class: tip
   - Barycentric time: [`astropy.time.Time.light_travel_time`](https://docs.astropy.org/en/stable/api/astropy.time.Time.html#astropy.time.Time.light_travel_time).
   :::
6. **Normalize the frames.** The pipeline chooses comparison stars in the field that are bright, never saturated, a point of light in the stacked image and not listed as variable in a catalog, and divides each star by their combined brightness in the same frame. Cloud and haze affect all stars alike and cancel out. Outlier frames are dropped. Learn more: [*Introductory Statistics 2e*, 12.6 Outliers](https://openstax.org/books/introductory-statistics-2e/pages/12-6-outliers).

   :::{admonition} Tools used
   :class: tip
   - Outlier frames: [`astropy.stats.sigma_clip`](https://docs.astropy.org/en/stable/api/astropy.stats.sigma_clip.html).
   :::
7. **Test for variability.** The pipeline compares the scatter of each star with that of constant stars of the same brightness. This is done separately for each setup (telescope, camera and filter), because setups differ in noise. Each test gives a chance of noise, and a second value that corrects it for the many stars tested in the field, the false-discovery value. A star that changes more than noise explains, by both values, becomes a candidate. Learn more: [*Introductory Statistics 2e*, 9.1 Null and Alternative Hypotheses](https://openstax.org/books/introductory-statistics-2e/pages/9-1-null-and-alternative-hypotheses) and [*Introductory Statistics 2e*, 11.1 Facts About the Chi-Square Distribution](https://openstax.org/books/introductory-statistics-2e/pages/11-1-facts-about-the-chi-square-distribution).

   :::{admonition} Tools used
   :class: tip
   - Chance of scatter by noise: [`scipy.stats.chi2`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.chi2.html).
   :::
8. **Join nights and search for periods.** The pipeline scales the nights of one setup onto one another, so that slow changes can be seen. For the target star and the brightest other stars, it then searches for a repeating rise and fall and for a repeating dip. Each search result carries the same field-wide correction as the variability test, because many searches are made. The stars that two nights share show how to scale one onto the other. A night that cannot be scaled stays out of the joined curve of relative brightness. So does a night without a flat field, because the dimming in the corners cannot be removed by one scale for the whole night; such a night is not compared with the others. The offsets between different setups are not measured yet, so the setups stay separate. Learn more: [*Principles of Data Science*, 5.1 Introduction to Time Series Analysis](https://openstax.org/books/principles-data-science/pages/5-1-introduction-to-time-series-analysis) and [*Astronomy 2e*, 19.3 Variable Stars: One Key to Cosmic Distances](https://openstax.org/books/astronomy-2e/pages/19-3-variable-stars-one-key-to-cosmic-distances).

   :::{admonition} Tools used
   :class: tip
   - Repeating rise and fall: [`astropy.timeseries.LombScargle`](https://docs.astropy.org/en/stable/api/astropy.timeseries.LombScargle.html).
   - Repeating dip: [`astropy.timeseries.BoxLeastSquares`](https://docs.astropy.org/en/stable/api/astropy.timeseries.BoxLeastSquares.html).
   :::

   :::{admonition} In Python
   :class: python-call

   - {py:meth}`astrometrics.stars.query(target=target, variable=True) <astrometricslib.StellarCatalog.query>` lists the stars in which a search found a repeating change.
   :::

A light curve is saved only for a star with a high enough signal-to-noise ratio, the star signal compared with the noise. Each point is kept with the frame, night, setup and filter it came from, so a light curve is never rebuilt from a summary. A rerun replaces only the points of the frames it measures, so points from another camera or filter stay. When light curves still hold points from an older version of the method, the job says how many. A run with nothing new to do is skipped.

## Results

- A light curve for each saved star, with one point for each frame. A point holds the flux, the flux relative to the comparison stars, the instrumental magnitude, the airmass (how much air the light crossed) and a saturation flag. Each value has an error bar (1σ).
- A variability result for each setup and filter, with the chance of noise, the false-discovery value and the period search results. It shows how a star changes, not its catalog magnitude.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.stars.get(star_id) <astrometricslib.StellarCatalog.get>` returns a star with its light curve. `star.light_curve["time"]` and `star.light_curve["flux"]` are columns of the table, and `star.variability` lists the results of the setups.
- {py:meth}`astrometrics.visualization.plot_photometry(stack, star=star) <astrometricslib.Visualization.plot_photometry>` plots the light curve.
- The [light curve notebook](../notebooks/astrometrics/user_guide/04_variable_star_light_curve.ipynb) runs these calls on sample data.
:::

## In the desktop app

Open the Image Processing view and click Analyze Target. The arrow menu of Analyze Target runs Photometry alone on the final stack. Then open the Astronomy Manager, select a star with a P badge, and read the Photometry panel. For a star with no period search, click Run period analysis in the Brightness section of the Stellar Analysis panel. The Period row then gives the period of any regular pattern found. The Dips row gives how often the star dims. When a period is found, Cycles observed says how many cycles the light curve covers, and when a dip is found, Dip depth, Dip length and Dips seen describe it.

## Quality checks

The pipeline checks that the comparison stars scatter as little as predicted, that enough of them were found, that every frame has a usable time and position, that the run can detect variables of useful size, and that each period it found repeats often enough. A failed check appears as a warning in the run summary. If a list of known variable stars cannot be reached, the run carries on without it, and the job notes which catalog was missing. A star of the target that lies in the field but gets no light curve is listed in the job's warnings with the reason (for example, too bright and saturated, too faint, or never found in the stack).

## Summary

- Photometry measures the brightness of every star in each frame and builds a light curve for each star that is bright enough.
- The pipeline removes whole-frame changes such as cloud and flags stars that change more than noise explains.
- Variability is tested for each setup, and both the variability test and the period searches are corrected for the number of stars tested.
- Period searches look for repeating rises, falls and dips in the light curves.

## Sections

- [Brightness and variable stars](../basics/brightness.md)
- [Stacking](stacking.md)
- [Astrometry](astrometry.md)
- [Spectroscopy](spectroscopy.md)
- [Asteroid detection](asteroid_detection.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Measuring a variable star](../tutorials/measuring_a_variable_star.md)
