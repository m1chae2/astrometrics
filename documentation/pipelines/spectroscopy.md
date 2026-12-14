# Spectroscopy

A [spectrum](../basics/spectra.md) is starlight spread into its colors. The spectroscopy pipeline turns an image taken through a [grating](../basics/spectra.md#grating) into a calibrated spectrum for every star in the field. It then suggests a spectral type (a letter class for the temperature of a star), finds dark and bright features, and compares the result with star catalogs. The resolution is low, so the pipeline recovers the broad shape of a spectrum and its strongest features, not fine detail. This page explains the processing steps, the results, the desktop app controls and the quality checks of spectroscopy.

## Process

:::{admonition} In Python
:class: python-call

- {py:attr}`astrometrics.processing.spectroscopy.run(target, stack) <astrometricslib.ProcessingPipelines.spectroscopy>` runs every step below. The stack is a spectral stack, an entry of `target.stacks`.
- {py:meth}`astrometrics.targets.frames.query(target, filter_name="SPEC") <astrometricslib.TargetFrames.query>` returns the frames to pass to {py:meth}`astrometrics.processing.stacking.run <astrometricslib.StackingPipeline.run>`, which builds the spectral stack.
:::

1. **Prepare inputs.** The pipeline needs a stack of frames taken through the grating and a normal stack of the same field, taken without the grating and solved by the [astrometry](astrometry.md) pipeline. Without that solution the pipeline is skipped and reports the reason.
2. **Find each star.** The plate solution of a normal stack is shifted onto the spectral stack. Each catalog star is placed at its zero order, the point image of the star that the grating does not bend, and kept when a spectrum trail is present.

   :::{admonition} Tools used
   :class: tip
   - Plate solution fit: [`astropy.wcs.utils.fit_wcs_from_points`](https://docs.astropy.org/en/stable/api/astropy.wcs.utils.fit_wcs_from_points.html).
   :::
3. **Extract the spectrum.** The pipeline adds up the light across each spectrum trail at every step along its length and subtracts the sky on both sides.
4. **Assign wavelengths.** Distance from the zero order is converted to wavelength, the color of the light. Corrections for the bending of light by the atmosphere and a check against known features fix small errors.

   :::{admonition} Tools used
   :class: tip
   - Atmospheric refraction: [`astropy.coordinates.AltAz`](https://docs.astropy.org/en/stable/api/astropy.coordinates.AltAz.html).
   - Outlier rejection: [`astropy.stats.sigma_clip`](https://docs.astropy.org/en/stable/api/astropy.stats.sigma_clip.html).
   :::
5. **Remove instrument effects.** The pipeline divides out the color response of the sensor and optics, measured on Vega, a star whose true spectrum is known. It also corrects for dimming by the atmosphere.
6. **Find features.** Absorption features are dips in the spectrum, and emission features are bright peaks. Each dip and each peak receives a significance score, the chance that noise alone would produce it. A bright hydrogen line counts as emission only when a second, separate fit of the line also finds it, and the spectral type then ends in e.

   :::{admonition} Tools used
   :class: tip
   - Dip significance: [`scipy.stats.gumbel_r`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.gumbel_r.html).
   - Emission feature fit: [`scipy.optimize.nnls`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.nnls.html).
   :::
7. **Classify and compare.** The spectrum is matched against reference spectra of known star types. The result is checked against catalog values and, when one is already stored, the low-resolution spectrum published by the Gaia space telescope. Stars with spectra are saved to the star catalog.

   :::{admonition} Tools used
   :class: tip
   - Gaia spectra, stored copies only: [`astroquery.gaia.Gaia`](https://astroquery.readthedocs.io/en/latest/gaia/gaia.html), using the [Gaia archive](https://gea.esac.esa.int/archive/documentation/).
   :::

## Results

- A calibrated spectrum with its uncertainty for each star.
- A spectral type with match scores.
- A list of features, and an approximate B−V color read from the spectrum and compared with the catalog color as a check.
- Quality check results.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.stars.get("star id") <astrometricslib.StellarCatalog.get>` reads a star.
- {py:meth}`astrometrics.stars.get_spectrum(star) <astrometricslib.StellarCatalog.get_spectrum>` returns the spectrum of that star.
- {py:meth}`astrometrics.visualization.plot_spectroscopy(target, star=star) <astrometricslib.Visualization.plot_spectroscopy>` draws the spectral stack beside the spectrum.
- The [spectrum notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb) runs these calls on sample data.
:::

## In the desktop app

Open the Image Processing view and click Analyze Target. When the target has frames taken through the grating, the pipeline runs on them. The arrow menu of Analyze Target runs Spectroscopy alone. In the Astronomy Manager, a star marked S has a spectrum. The Spectrum panel plots light against wavelength with the features marked, the star summary card shows the spectral type, and the Stellar Analysis panel lists the features.

## Quality checks

Each star carries checks on the frame and after each major step, such as brightness of the zero order, signal strength, agreement of the wavelength scale, and how clearly one reference type beats the others. The quality summary of the stack marks a failed check as failed and a check that could not run as not checked. A spectrum with weak signal is dropped, except for the target star. A disagreement with the catalog can mean that light from a bright neighbor overlapped the spectrum trail.

## Summary

- The spectroscopy pipeline turns an image taken through a grating into a calibrated spectrum for every star in the field.
- It suggests a spectral type, finds absorption and emission features and compares the result with catalogs.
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
