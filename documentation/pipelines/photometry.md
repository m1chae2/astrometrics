# Photometry

Photometry measures how bright stars are. A star whose brightness changes over time may be a variable star, a pulsating star, or a star with a planet passing in front of it. The pipeline measures every star in each frame of a target, removes changes that affect the whole frame, such as thin cloud, and flags stars that change more than noise explains. It produces a light curve, which is brightness plotted against time, for each star that is bright enough.

## Process

:::{admonition} In Python
:class: python-call

{py:attr}`astrometrics.processing.photometry.run(target, stack) <astrometricslib.ProcessingPipelines.photometry>` runs every step below. The stack is an entry of `target.stacks` and must have been through astrometry.
:::

1. **Group frames into sessions.** A session is the frames of one target taken on one night with the same camera settings. Each session is processed separately and joined at the end. Frames that stacking set aside are skipped.
2. **Locate the stars in each frame.** The stack supplies the star list and the plate solution, which maps pixels to sky positions. The pipeline uses the registration record of the stack to find each star in each frame, so that drift and field rotation are followed.

   :::{admonition} Tools used
   :class: tip
   - Star positions in each frame: [`photutils.centroids.centroid_sources`](https://photutils.readthedocs.io/en/stable/api/photutils.centroids.centroid_sources.html) with the [`photutils.centroids.centroid_com`](https://photutils.readthedocs.io/en/stable/api/photutils.centroids.centroid_com.html) method.
   - Pixel-to-sky fit: [`astropy.wcs.utils.fit_wcs_from_points`](https://docs.astropy.org/en/stable/api/astropy.wcs.utils.fit_wcs_from_points.html).
   :::
3. **Measure the brightness.** Aperture photometry adds up the light inside a small circle around the star and subtracts the sky level measured in a ring around it. Each measurement receives an error estimate from the camera noise and from the twinkling of bright stars. Points where the star saturated the camera are flagged.

   :::{admonition} Tools used
   :class: tip
   - Aperture and sky ring: [`photutils.aperture.CircularAperture`](https://photutils.readthedocs.io/en/stable/api/photutils.aperture.CircularAperture.html) and [`photutils.aperture.CircularAnnulus`](https://photutils.readthedocs.io/en/stable/api/photutils.aperture.CircularAnnulus.html). The batched path is the app's own implementation of the "exact" aperture method from photutils.
   :::
4. **Convert the times.** Each time is converted to BJD_TDB, a time scale that removes the shift caused by the motion of Earth around the Sun.

   :::{admonition} Tools used
   :class: tip
   - Barycentric time: [`astropy.time.Time.light_travel_time`](https://docs.astropy.org/en/stable/api/astropy.time.Time.html#astropy.time.Time.light_travel_time).
   :::
5. **Normalize the frames.** The pipeline chooses steady comparison stars in the field. It divides each star by the combined brightness of these stars in the same frame. Cloud, haze and tracking loss affect all stars alike and cancel out. Frames that remain outliers are dropped.

   :::{admonition} Tools used
   :class: tip
   - Outlier frames: [`astropy.stats.sigma_clip`](https://docs.astropy.org/en/stable/api/astropy.stats.sigma_clip.html).
   :::
6. **Test for variability.** The pipeline compares the scatter of each star with the scatter of constant stars of the same brightness in the field. A star whose changes are larger than noise explains becomes a candidate.

   :::{admonition} Tools used
   :class: tip
   - Chance of scatter by noise: [`scipy.stats.chi2`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.chi2.html).
   :::
7. **Search for periods and join sessions.** For the target star and the brightest other stars, the pipeline searches for a repeating rise and fall and for a repeating dip. It then scales the sessions onto one another, so that changes slower than one night can be seen.

   :::{admonition} Tools used
   :class: tip
   - Repeating rise and fall: [`astropy.timeseries.LombScargle`](https://docs.astropy.org/en/stable/api/astropy.timeseries.LombScargle.html).
   - Repeating dip: [`astropy.timeseries.BoxLeastSquares`](https://docs.astropy.org/en/stable/api/astropy.timeseries.BoxLeastSquares.html).
   :::

   :::{admonition} In Python
   :class: python-call

   {py:meth}`astrometrics.stars.measure_periodicity(star) <astrometricslib.StellarCatalog.measure_periodicity>` repeats the period search on one star and does not save the result.
   :::

A light curve is saved only for a star with a high enough signal-to-noise ratio, which compares the star signal with the noise. A rerun replaces the earlier light curves of the target.

## Results

- A light curve for each saved star, with variability measures and period search results.
- Warnings that list skipped frames and skipped stages.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.stars.get(star_id, include=["light_curves"]) <astrometricslib.StellarCatalog.get>` returns a star with its light curve points.
- {py:meth}`astrometrics.visualization.plot_photometry(target, star=star) <astrometricslib.Visualization.plot_photometry>` plots the light curve.
- The [light curve notebook](../notebooks/astrometrics/user_guide/04_variable_star_light_curve.ipynb) runs these calls on sample data.
:::

In the desktop app, open the Image Processing view and click Analyze Target. Its arrow menu runs Photometry alone, using the ticked frames or, with none ticked, the final stack. Photometry needs a plate solution that is current for the stack, so run [astrometry](astrometry.md) first. Then open the Astronomy Manager, select the target and a star with a P badge, and read the Photometry panel. After a period search, a Repeating Patterns section gives the period and the chance that noise alone produced it. The Stellar Analysis panel has a Run period analysis button.

## Quality checks

The pipeline checks that the comparison stars scatter as little as their error estimates predict, that enough comparison stars were found, that every frame has a usable time and position, and that the run can detect variables of useful size. A failed check appears as a warning in the run summary. A failure of the last check means that the run cannot see small variations, not that the light curves are wrong.

## Related pages

- [Brightness](../basics/brightness.md)
- [Stacking](stacking.md)
- [Astrometry](astrometry.md)
- [Spectroscopy](spectroscopy.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Measuring a variable star](../tutorials/measuring_a_variable_star.md)
