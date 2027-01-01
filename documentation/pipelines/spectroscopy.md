# Spectroscopy

A [spectrum](../basics/spectra.md) is starlight spread into its colors. The spectroscopy pipeline turns an image taken through a [grating](../basics/spectra.md#grating) into a calibrated spectrum for every star in the field. It then suggests a spectral type (a letter class for the temperature of a star), tests for dark and bright features, and compares the result with star catalogs. The resolution is low, so the pipeline recovers the broad shape of a spectrum and its strongest features, not fine detail. The analysis of each spectrum uses no catalog value. A catalog only places the dots and, at the end, serves as a check. This page explains the processing steps, the results, the desktop app controls and the quality checks of spectroscopy.

:::{figure} ../_static/diagrams/spectroscopy.svg
:alt: The seven steps of spectroscopy, from a spectral stack and a solved normal stack to a calibrated spectrum, a type or a redshift, and the line tests, stored in the star record.
:width: 100%

The steps of spectroscopy, in order. A dashed box holds the spectra a step sets aside.
:::

## Process

:::{admonition} In Python
:class: python-call

- {py:attr}`astrometrics.processing.spectroscopy.run(stack) <astrometricslib.ProcessingPipelines.spectroscopy>` runs every step below. The stack is a spectral stack, an entry of `target.stacks`.
- {py:meth}`astrometrics.targets.frames.query(target, filter="SPEC") <astrometricslib.TargetFrames.query>` returns the frames to pass to {py:meth}`astrometrics.processing.stacking.run <astrometricslib.StackingPipeline.run>`, which builds the spectral stack.
:::

1. **Prepare inputs.** The pipeline needs a stack of frames taken through the grating and a normal stack of the same field, taken without the grating and solved by the [astrometry](astrometry.md) pipeline. Without that solution the pipeline is skipped and reports the reason. Learn more: [*Astronomy 2e*, 5.3 Spectroscopy in Astronomy](https://openstax.org/books/astronomy-2e/pages/5-3-spectroscopy-in-astronomy).
2. **Find each star.** The plate solution of a normal stack is shifted onto the spectral stack. The stars that [astrometry](astrometry.md) detected on the normal stack are placed at their zero orders, the point images of the stars that the grating does not bend. Only their positions are used, and a star is kept when a spectrum trail is present. A bright star that astrometry did not detect, such as a saturated one, is not placed. Learn more: [*University Physics Volume 3*, 4.4 Diffraction Gratings](https://openstax.org/books/university-physics-volume-3/pages/4-4-diffraction-gratings) and [*Introductory Statistics 2e*, 12.3 The Regression Equation](https://openstax.org/books/introductory-statistics-2e/pages/12-3-the-regression-equation).

   :::{admonition} Tools used
   :class: tip
   - Plate solution fit: [`astropy.wcs.utils.fit_wcs_from_points`](https://docs.astropy.org/en/stable/api/astropy.wcs.utils.fit_wcs_from_points.html).
   :::
3. **Extract the spectrum.** The pipeline adds up the light across each spectrum trail at every step along its length and subtracts the sky on both sides. A trail much wider than the trails of the other stars marks an extended object. Its width is measured from the image, not looked up in a catalog.

   **3a. Extended object.** For the target, such as a nebula, the pipeline looks far to each side of the trail, so a nebula tens of pixels across is measured to its edge, and it ignores the trails of other stars that cross the strip. The object is then read through a box about as wide as the object, and the sky is measured beside that box.

   **3b. Star.** The light across the trail is added up and the sky beside it is removed. A spectrum with a weak signal is set aside, except the spectrum of the target star.

4. **Assign wavelengths.** Distance from the zero order is converted to wavelength, the color of the light. A saturated or crowded zero order is found a pixel or two off, and that shifts every wavelength of the spectrum by the same amount. This shift is the wavelength zero point. The pipeline measures it from each star's own spectrum: it slides the spectrum against reference spectra until the lines line up, and cross-checks the result with a few known lines. It removes the shift only when the two agree. When a star's own shift cannot be used, for example because its hydrogen lines are in emission, the pipeline applies the shift measured on the other stars of the same image, if enough of them have one. The scale of the wavelengths (the distance from grating to sensor) is fitted once for each camera. Corrections for the bending of light by the atmosphere are applied first. Learn more: [*University Physics Volume 3*, 4.4 Diffraction Gratings](https://openstax.org/books/university-physics-volume-3/pages/4-4-diffraction-gratings), [*University Physics Volume 3*, 1.3 Refraction](https://openstax.org/books/university-physics-volume-3/pages/1-3-refraction) and [*Introductory Statistics 2e*, 12.6 Outliers](https://openstax.org/books/introductory-statistics-2e/pages/12-6-outliers).

   :::{admonition} Tools used
   :class: tip
   - Atmospheric refraction: [`astropy.coordinates.AltAz`](https://docs.astropy.org/en/stable/api/astropy.coordinates.AltAz.html) and [ERFA](https://github.com/liberfa/erfa), the astronomy routines behind Astropy.
   - Outlier rejection: [`astropy.stats.sigma_clip`](https://docs.astropy.org/en/stable/api/astropy.stats.sigma_clip.html).
   :::
5. **Remove instrument effects.** The pipeline divides out the color response of the sensor and optics. It is measured for each camera on many stars of known type, not on Vega alone, and is built again when the equipment changes or enough new stars have been measured. The pipeline then corrects for the difference in the dimming by the atmosphere between this frame and the standard. Oxygen and water in the air add dark bands near 6900, 7200 and 7600 Å. The pipeline leaves these bands in the spectrum, so a dip there usually comes from the air and not from the star.
6. **Test for features.** An absorption feature is a dip in the spectrum, and an emission feature is a bright peak. For each named line the pipeline measures the depth as a fraction of the continuum (between 0 and 1) with a 68% range, the equivalent width with its error bar, and the significance in σ. It also gives the chance of noise: how often noise in this spectrum would give a feature this strong, found by running the same test at many other places in the same spectrum. The cut-offs for detected and possible come from how often the same test finds a dip in places with no lines. They are measured again for each setup (camera, grating and telescope) on the stored spectra, and standard values are used until then. The verdict is detected, possible, not seen or not measurable, the last when the spectrum next to the line is too faint to read or the depth falls outside 0 to 100%. A bright peak counts as emission only when it is clearly taller than both its own uncertainty and the up-and-down scatter of the spectrum around it, and when its middle lies close enough to the line's wavelength. The test reads only the part of the spectrum that the plot shows, so a line in the blue edge where the instrument's response is not known is not covered. For a nebula, glowing gas can reach the star's reading box from the sky. An emission line is refused as nebula light when the sky band on either side of the trail shows the same line. Learn more: [*Astronomy 2e*, 5.3 Spectroscopy in Astronomy](https://openstax.org/books/astronomy-2e/pages/5-3-spectroscopy-in-astronomy), [*Introductory Statistics 2e*, 9.1 Null and Alternative Hypotheses](https://openstax.org/books/introductory-statistics-2e/pages/9-1-null-and-alternative-hypotheses) and [*University Physics Volume 3*, 5.7 Doppler Effect for Light](https://openstax.org/books/university-physics-volume-3/pages/5-7-doppler-effect-for-light).

   **6a. Star.** The G band, which comes from the CH molecule, is not listed for O, B and A stars: those atmospheres are hot enough to break CH apart, so a dip there is the wing of the nearby H-gamma line, not the G band. Each line is listed once for a star. The emission-line test also looks at hydrogen, so for a star it adds a row only for a line that has no row of its own, such as one the sky bands also show.

   The coolest stars hold titanium oxide, a molecule that takes away a broad band of red light near 6231 Å. The band is much wider than a line, so the pipeline compares its mean brightness with the light in two windows beside it. The band is found when it is clearly deeper than in a hot star. Learn more: [*Astronomy 2e*, 17.3 The Spectra of Stars (and Brown Dwarfs)](https://openstax.org/books/astronomy-2e/pages/17-3-the-spectra-of-stars-and-brown-dwarfs).

   **6b. Emission-line star.** A bright hydrogen line counts as emission only when a second, separate fit also finds it, and the spectral type then ends in e. Such a star is an emission-line star, such as a Be star. The gas around it makes it look cooler, so its likely range reaches one class hotter and it gets no class probability.

   **6c. Glowing gas.** A spectrum made mostly of emission lines is glowing gas, such as a nebula, and gets no star type. A nebula keeps every row of its lines. A bright star whose only emission lines are hydrogen lines stays a star, because a nebula also shines in lines of other atoms. For glowing gas the pipeline measures the redshift: how far all its lines have moved from where they sit at rest. It measures this on the wavelengths set by the zero order alone, or corrected only by the shift of the other stars, because the star's own zero-point step would slide the lines back to rest. The redshift is stored with its error bar. A shift too small to tell from zero is kept as an upper limit, because the uncertain zero-order position hides small shifts.

   :::{admonition} Tools used
   :class: tip
   - Emission feature fit: [`scipy.optimize.nnls`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.nnls.html).
   - Redshift: [`specutils.analysis.template_correlate`](https://specutils.readthedocs.io/en/stable/api/specutils.analysis.template_correlate.html).
   :::
7. **Classify and compare.** The spectrum is matched against reference spectra of known star types. The match stops at 7600 Å, because beyond that the signal is weak and light from a second order of the grating mixes in. The type is the class letter only, because that is the precision the data supports. The type comes with a likely range, the span of types that probably holds the true type, and a class probability, the chance that the class letter is right. How well each reference fits sets both. They were checked against stars of known type: the range held the catalog type about as often as it claims, and a higher class probability meant the letter was right more often. A type M is doubtful when the spectrum clearly lacks the titanium oxide band that M stars show. The type stays, but it gets no class probability, and a note with the type gives the reason. The type is measured on the spectrum as observed, with the dust in front of the star not removed, so a star behind dust looks cooler than it is. The pipeline reports no reddening of its own, because the values it measured did not agree with the catalog values. Then a quality check compares the result with the catalog type and color. A difference from the catalog is noted and does not change the result. The record keeps the best-matching reference, and the main-sequence reference nearest the catalog type when there is one (a catalog giant gets the dwarf of the same temperature), scaled to the spectrum so the app can draw them over it. Stars with spectra are saved to the star catalog. Learn more: [*Astronomy 2e*, 17.3 The Spectra of Stars (and Brown Dwarfs)](https://openstax.org/books/astronomy-2e/pages/17-3-the-spectra-of-stars-and-brown-dwarfs).

The pipeline does not measure radial velocities, the speeds of stars toward or away from us. A star at 30 km/s shifts the H-alpha line by only 0.65 Å, far less than the blur of a spectrum, which is tens of Å.

## Results

- A calibrated spectrum for each star, with an error bar (1σ) on every sample.
- A spectral type, with its likely range and class probability.
- A table of the lines tested, with depth, equivalent width, significance, chance of noise and verdict.
- Quality results, including the comparison with the catalog type and color.

A star can have several spectra, one for each spectral stack. The best one is the spectrum with the highest signal-to-noise ratio, the star signal compared with the noise.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.stars.get("star id") <astrometricslib.StellarCatalog.get>` reads a star. `star.spectrum` is its best spectrum, and `star.spectra` lists all of them.
- `star.spectrum.classification.spectral_type` gives the type, and `star.spectrum.data.wavelength` and `star.spectrum.data.flux` give the spectrum.
- `star.spectrum.features` is the table of lines.
- {py:meth}`astrometrics.visualization.plot_spectroscopy(stack, star=star) <astrometricslib.Visualization.plot_spectroscopy>` draws the spectral stack beside the spectrum.
- The [spectrum notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb) runs these calls on sample data.
:::

## In the desktop app

Open the Image Processing view and click Analyze Target. When the target has frames taken through the grating, the pipeline runs on them. The arrow menu of Analyze Target runs Spectroscopy alone. In the Astronomy Manager, a star marked S has a spectrum. The Spectrum panel plots light against wavelength with the features marked. The star summary card shows the catalog type and the type measured from the spectrum as two separate chips. The Stellar Analysis panel gives the star class letter in its Probable type row, with the Range and Confidence of the type below it, and the Catalog row gives the type the catalog lists. Its Emission Features and Absorption Features sections have one row for each bright or dark line the spectrum shows, with the height or depth of the line. A line the sky bands also show reads Nebula light.

## Quality checks

Each star carries checks on the frame and after each major step, such as brightness of the zero order, signal strength, agreement of the wavelength scale, and how clearly one reference type beats the others. The run lists each check as passed, failed or not checked, and names the spectra that are faint, match no reference well or fit two types almost equally. A spectrum with weak signal is dropped, except for the target star. The comparison with the catalog is a quality check: a disagreement can mean that light from a bright neighbor overlapped the spectrum trail. If an outside catalog cannot be reached, such as Gaia for its dust reddening, the run carries on without it, and the job notes which catalog was missing.

## How accurate it is

Two comparisons show how far to trust the results: one with made-up stars, whose spectra are known exactly, and one with about 400 real stars, whose types are published. The [pipeline validation notebook](../notebooks/astrometrics/user_guide/07_pipeline_validation.ipynb) shows the made-up stars step by step.

- **Error bars (made-up stars).** For a typical star they match the real scatter to within about 10%. In the blue part of bright stars they can be up to 30% too small, so a very faint line there needs a second look.
- **Line widths (made-up stars).** A dark line reads about a fifth less than was put in, because its far wings reach outside the part the pipeline measures. With noise, 9 of 10 widths were within two error bars of what a picture without noise gives. Without noise, 14 of 18 hydrogen lines of A stars came within 10% of it.
- **Line widths (real stars).** For 86 B, A and F stars, the hydrogen widths scatter by 4 to 5 Å around the published ones. H-alpha and H-beta read about 4 Å low, and H-gamma shows no such shift. H-alpha still reads bright in a few more stars than noise alone explains.
- **Spectral class (real stars).** The class letter was right for about half of the stars and one letter off for a third. For one star in ten it was further off. Clean spectra do better: above a signal-to-noise ratio of 100, nearly all were within one letter. Hot B stars often appear cooler than they are, and G stars often appear as K. Over all the stars, class accuracy did not change when the stored blur was narrowed to 46 Å. The same share had the right letter, about 54%.

## Summary

- The spectroscopy pipeline turns an image taken through a grating into a calibrated spectrum for every star in the field.
- It suggests a spectral type, tests absorption and emission features and compares the result with catalogs as a quality check.
- The analysis uses no catalog value, and radial velocities are out of reach at this resolution.
- The low resolution limits the result to the broad shape of a spectrum and its strongest features.

## Sections

- [Spectra](../basics/spectra.md)
- [Stacking](stacking.md)
- [Astrometry](astrometry.md)
- [Photometry](photometry.md)
- [Asteroid detection](asteroid_detection.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Recording a spectrum](../tutorials/recording_a_spectrum.md)
