# Spectroscopy

A spectrum is starlight spread into its colors. The spectroscopy pipeline turns an image taken through a diffraction grating, a clear plate that bends each color by a different amount, into a calibrated spectrum for every star in the field. It then suggests a spectral type, which is a letter class that describes a star's temperature, finds dark and bright features in the spectrum, and compares the result with star catalogs. The grating spreads each star into a short band beside an undeflected image of the star. The resolution is low, so the pipeline recovers the broad shape of a spectrum and its strongest features, not fine detail.

## Process

1. **Prepare inputs.** The pipeline needs a stack of frames taken through the grating and a plate solution, the map from image position to sky position, from the [astrometry](astrometry.md) pipeline. Without a solution the stage is skipped and the job reports the reason.
2. **Find each star.** The plate solution of a normal stack is shifted onto the spectral stack. Each catalog star is placed at its undeflected image and kept when a spectrum band is present.

   :::{admonition} Tools used
   :class: tip
   - Shifting the plate solution: [`astropy.wcs.utils.fit_wcs_from_points`](https://docs.astropy.org/en/stable/api/astropy.wcs.utils.fit_wcs_from_points.html).
   :::
3. **Extract the band.** The pipeline adds up the light across each band at every step along its length and subtracts the sky on both sides.
4. **Assign wavelengths.** Distance from the undeflected image is converted to wavelength, the color of the light. Corrections for bending of light by the atmosphere and a check against known features fix small errors.

   :::{admonition} Tools used
   :class: tip
   - Atmospheric refraction geometry: [`astropy.coordinates.AltAz`](https://docs.astropy.org/en/stable/api/astropy.coordinates.AltAz.html).
   - Outlier rejection in the wavelength check: [`astropy.stats.sigma_clip`](https://docs.astropy.org/en/stable/api/astropy.stats.sigma_clip.html).
   :::
5. **Remove instrument effects.** The pipeline divides out the color response of the sensor and optics, and corrects for dimming by the atmosphere.
6. **Find features.** Absorption features are dips in the spectrum, and emission features are bright peaks. Each dip receives a significance score, the chance that noise alone would produce it.

   :::{admonition} Tools used
   :class: tip
   - Significance of dips: [`scipy.stats.gumbel_r`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.gumbel_r.html).
   - Emission line amounts: [`scipy.optimize.nnls`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.nnls.html).
   :::
7. **Classify and compare.** The spectrum is matched against reference spectra of known star types. The result is checked against catalog values and, when available, the low-resolution spectra published by the Gaia space telescope. Stars with spectra are saved to the star catalog.

   :::{admonition} Tools used
   :class: tip
   - Gaia spectra download: [`astroquery.gaia.Gaia`](https://astroquery.readthedocs.io/en/latest/gaia/gaia.html), using the [Gaia archive](https://gea.esac.esa.int/archive/documentation/).
   :::

## Results

Each star receives a calibrated spectrum with its uncertainty, a spectral type with match scores, a list of features, a color measured from the spectrum, and quality records.

In the desktop app, open Image Processing and click Analyze Target. When the target has frames taken through the grating, the pipeline runs on them. The arrow beside the button runs Spectroscopy alone. In the Astronomy Manager, a star marked S has a spectrum. The Spectrum panel plots light against wavelength with the features marked, the star summary card shows the spectral type, and the Stellar Analysis panel lists the features.

## Quality checks

Each star carries checks on the raw frame and after each major step, such as brightness of the undeflected image, signal strength, agreement of the wavelength scale, and how clearly one reference type beats the others. A check that fails is marked failed in the quality summary of the stack, and a check that could not run is marked not checked. A spectrum with weak signal is dropped, except for the target star. A disagreement with the catalog can mean light from a bright neighbor overlapped the band.

## Python

The same pipeline runs from Python. The example continues from the one on the [Stacking](stacking.md#python) page, which creates `astrometrics` and `target`.

```python
spectral_frames = astrometrics.targets.frames.query(target, filter_name="SPEC")
spectral = astrometrics.processing.stacking.run(target, spectral_frames)
astrometrics.processing.spectroscopy.run(target, spectral.stacked_path)

star = astrometrics.stars.get("some star id")
spectrum = astrometrics.stars.get_spectrum(star)
```

The spectral stack must have a plate solution from a normal stack of the same target first.

The [Using the libraries](../api/using_the_libraries.md#spectra) page describes these calls, and the [spectrum notebook](../notebooks/astrometrics/user_guide/05_spectrum.ipynb) runs them on sample data.

## Related pages

- [Spectra](../basics/spectra.md)
- [Astrometry](astrometry.md)
- [Stacking](stacking.md)
- [Photometry](photometry.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Quality checks](../introduction/judging_quality.md)
- [Recording a spectrum](../tutorials/recording_a_spectrum.md)
