# Spectroscopy

The spectroscopy pipeline turns an image taken through a Star Analyser 200 grating into a calibrated spectrum for each star, then suggests a spectral type, finds absorption and emission features, and compares the result with star catalogs. It runs on a spectral stack after [astrometry](astrometry.md) has solved the target, either as part of Analyze Target or alone.

The method is slitless spectroscopy. The Star Analyser 200 is a transmission grating, a clear plate with 200 parallel lines per millimeter that bends light by an angle that depends on its color. With no slit, every star in the field spreads into its own short band, the spectrum trail, beside an unbent point-like image of the star, the zero order. Distance from the zero order along the trail maps to wavelength. The blur is large, with one resolution element spanning about 40 to 150 Å, so the pipeline resolves the broad shape and the strongest lines, not fine detail.

## Inputs

- A spectral stack of the target, made from frames taken through the grating (see [stacking](stacking.md)).
- A plate solution, the fitted map from pixel position to sky position. The pipeline reads the solution of the target's solved normal stack from the same camera and optic, or else the solution of the spectral stack itself. It never runs astrometry. Without a solution the stage is skipped, and the job lists the reason as a warning.
- The star identification of that normal stack, which names the stars.
- Camera calibration: the distance from the grating to the sensor, the sensor's quantum efficiency (the share of light it records at each wavelength) and the instrument response. These come from the camera configuration and from the `data/` folder.
- Reference data (`astrometricslib/pipelines/spectroscopy/data/`): 90 reference spectra from the Pickles stellar library, the line-spread profile and the extinction curve of the air.
- Catalog drivers: SIMBAD for catalog types and colors, and Gaia for reddening and for XP spectra, Gaia's low-resolution spectra.

## Stages

A star passes through the three stages in order. The code keeps the files that drive an image through them in `astrometricslib/pipelines/spectroscopy/`.

1. **Find each star.** A star finder cannot be used on a spectral image because a zero order is often saturated and flat-topped. The pipeline shifts the plate solution of the normal stack onto the spectral stack by matching bright peaks. It then places each catalog star at its zero order and keeps it only if the zero order is bright enough. A star with no trail on the image or no catalog identity is set aside. Planets, the Moon and the Sun get no star name.
2. **Extract the trail** (`astrometricslib/pipelines/spectroscopy/pre_processing/`). The instrument model predicts where each trail falls. At each one-pixel step along it, the pipeline sums the light in a box across the trail and subtracts the sky, measured on both sides. The default traced extraction fits a Gaussian across the trail at each step and sizes the box from the fitted width. Settings also offer a fixed box and a flare-mask start past the glare of a bright zero order.
3. **Convert distance to wavelength.** The grating equation turns each sample's distance from the zero order into a wavelength. Because the zero order anchors the scale, an error in its position shifts every wavelength. The pipeline first corrects atmospheric refraction, which lifts blue light toward the zenith more than red light. It then compares known lines with their true wavelengths, and removes any constant offset when the lines agree.
4. **Remove what is not the star.** The pipeline divides by the sensor's quantum efficiency and by the instrument response, the color tilt that the grating, telescope and camera add together. It then corrects for the difference in air dimming, atmospheric extinction, between this frame and the standard star used to measure the response. The pipeline does not remove second-order light, a fainter and wider copy of the spectrum whose blue end overlaps the first-order red end. It flags stars where a much brighter neighbor makes this likely.
5. **Measure input quality.** The pipeline records the blur, the zero-order saturation, how much of the intended spectrum landed on the image and the signal-to-noise. A spectrum below a signal-to-noise of 7 is dropped, except for the target star.
6. **Find features** (`astrometricslib/pipelines/spectroscopy/processing/`). An emission-line detector looks for bright bumps at known wavelengths. A feature test then checks standard absorption features, such as the hydrogen Balmer series, and gives each a p-value, the chance that noise alone produces a dip that deep. Control positions elsewhere in the same spectrum set the noise level. For a target that the catalog marks as extended, such as a nebula, the pipeline reports emission lines only.
7. **Classify.** When Gaia gives a reddening value, E(B-V), the pipeline removes the dust reddening first. It then compares the whole spectrum with the reference spectra and reports the closest match on the O, B, A, F, G, K, M ladder. The score is a relative RMS, the typical difference between spectrum and template as a fraction of the spectrum's brightness. A line-strength estimate and a B-V color measured from the spectrum serve as cross-checks. At this resolution the pipeline can reliably give the class letter, and a subtype only when one reference clearly wins.
8. **Judge the result** (`astrometricslib/pipelines/spectroscopy/post_processing/`). The pipeline compares the type and B-V color with catalog values, records how far the best match is from the spectrum and how close the runner-up is, and compares the calibrated spectrum with the star's Gaia XP spectrum when one is already cached. It then saves the stars that have spectra to the shared star catalog.

A separate tool, the calibration tuner (`astrometricslib/pipelines/spectroscopy/utilities/`), fits the grating-to-sensor distance once per camera. It aligns the hydrogen Balmer dips of a star such as Vega with their known wavelengths.

## Outputs

- **`SpectroscopyResult`**, read with `astrometrics.stars.get_spectrum(star)`: the calibrated spectrum with errors, the spectral type and its match scores, the absorption and emission features, the B-V color, and the input quality record.
- **Stage quality checkpoints** on each result: quality numbers taken on the raw frame and after each of the three stages, each with its limit and a pass or fail.
- **Star catalog entries**: stars with a measured spectrum, which the Astronomy Manager and the Planetarium read.
- **Stack quality summary** (`stack.quality.spectroscopy`): run totals, the median of each checkpoint metric, and the run gates, each marked passed, failed or not checked.

## Quality checks

Each star carries checkpoints with numbers against limits. Examples are refraction along the trail, zero-order saturation, signal-to-noise, the wavelength correction, the match score, the gap to the next class and the Gaia XP residual. The classifier always names a closest reference, so a match score above 0.15 means no reference fits well, and a gap below 0.02 between the best and the best other class means the data cannot choose between them.

The run gates summarize these across the field: spectra extracted, zero-order saturation, classification, catalog agreement, feature significance, processing quality, Gaia XP agreement and wavelength scale. A gate that could not look is recorded as not checked and never as passed. A catalog disagreement can mean a bright neighbor's trail leaked into the star's own. Known limits are that the reference ladder holds dwarfs only, so giants read several subtypes late, and that the emission-line detector finds strong lines and passes faint emitters. Each limit's status (Measured, Partly measured, Design estimate) is listed on the [parameters](../api/parameters.md) page.

## Running it

In the desktop app, open Image Processing and use Analyze Target. When the target has frames taken through the grating, it builds a spectral stack and extracts spectra. The arrow beside the button runs Spectroscopy alone. In the Astronomy Manager, a star marked S has a spectrum. Its Spectrum panel plots light against wavelength with the feature lines, the star summary card shows the spectral type, and the Stellar Analysis panel lists the features.

In Python, run astrometry on the stack first, then spectroscopy:

```python
from astrometricslib import Astrometrics, get_configuration

astrometrics = Astrometrics(get_configuration())
target = astrometrics.targets.get("M 13")
stack = target.stacks[-1]  # a spectral stack; or the path of its FITS file

astrometrics.processing.astrometry.run(target, stack)
result = astrometrics.processing.spectroscopy.run(target, stack).results["spectroscopy"]

for star in result.get("stellar_objects", []):
    spectrum = astrometrics.stars.get_spectrum(star)
    if spectrum is not None:
        print(star.id, spectrum.self_determined_spectral_type, spectrum.rms_gap_to_next_class)
```

## Related pages

- [Astrometry](astrometry.md)
- [Stacking](stacking.md)
- [Quality checks](../introduction/judging_quality.md)
- [Image Processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
