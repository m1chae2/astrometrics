# Spectroscopy pre-processing

This folder turns a spectral image into a calibrated spectrum for each star, with an error bar on every sample. Every star is treated the same way, whatever it turns out to be.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Place the stars.** The plate solution of a normal stack is lined up with the bright dots of the spectral image. Each dot is a zero order, the part of a star's light that the grating does not bend. Every known star is then looked for at its predicted place. A star finder is not used, because it judges a dot by its shape and the dots of bright stars are flattened by saturation.
2. **Extract the light.** At each step along the spectrum trail, the light in a box is added up and the sky on both sides is subtracted. A sky strip that holds a neighbor's light is left out. The width of the trail, not a catalog, decides whether an object is extended, such as a nebula.
3. **Blank spoiled samples.** Samples under another star's dot, or with a sudden jump in their error, are left empty. The dots of stars that the run did not place are predicted from the stored Gaia stars.
4. **Set the wavelengths.** Distance from the zero order gives the wavelength. The bending of light by the air is corrected first. A misplaced zero order shifts the whole spectrum, so that shift is measured from the spectrum's own lines and removed when the evidence agrees.
5. **Remove the instrument.** The pipeline corrects for the sensor's sensitivity, the color tilt of the equipment and the difference in air between this image and the reference. The tilt is measured on many stars of known type, and again when the equipment changes. The dark bands that oxygen and water in the air add near 6900, 7200 and 7600 Å stay in the spectrum.
6. **Carry the errors.** Each error bar comes from a model of the camera, plus the noise that the model misses. That extra noise is measured on empty sky in the same image. The error then follows the sample through every correction. Neighboring samples share some of their noise, and the error of a line's strength allows for that.
7. **Judge the input.** The blur, saturation, coverage and signal are recorded for the raw image and for the finished spectrum. Much of the blur comes from the focus: when the star is sharp, its spectrum is not. The `spectral_focus_sweep` [script](../../../scripts/README.md) finds the better focuser position.

A correction for the light of close neighbors is switched off, because its check could not tell a good correction from a bad one. The pipeline only estimates the neighbors' share of the light. A faint neighbor close to a bright star picks up the bright star's light. That light is not counted as the neighbor's.

## Files

| File | Purpose |
| --- | --- |
| `spectral_star_registration.py`, `zero_order_placement.py`, `spectral_placement.py` | Line up the two images and place the stars |
| `spectroscopy_instrument.py`, `optics_physics.py` | Predict where the grating sends each color |
| `spectrum_extractor.py`, `_extractor_c.c` | Extract the spectra. The C part must be compiled |
| `extended_trail.py` | Recognizes extended objects |
| `sky_neighbor_mask.py`, `neighbor_wing_light.py`, `neighbor_light_share.py` | Deal with the light of close neighbors |
| `other_dot_samples.py`, `unlisted_dots.py`, `error_jump_samples.py` | Find the samples to blank |
| `spectrum_calibrator.py` | Turns pixels into wavelengths |
| `atmospheric_refraction.py`, `differential_refraction.py` | Correct for the bending of light by the air |
| `wavelength_zero_point.py`, `template_shift_fit.py`, `neighbor_zero_point.py` | Measure and remove the shift of the wavelengths |
| `quantum_efficiency_correction.py`, `instrument_response.py`, `atmospheric_extinction.py`, `atmospheric_mask.py` | Correct for the sensor, the equipment and the air |
| `equipment_correction.py`, `equipment_rebuild.py`, `equipment_correction_store.py` | Measure the equipment's tilt and store it |
| `intensity_scale.py`, `intensity_variance.py`, `empty_sky_noise.py` | Record the brightness scale and work out the errors |
| `spectral_resolution.py`, `measured_line_spread.py` | Describe the blur of the spectrum |
| `assess_raw_frame_quality.py`, `assess_input_quality.py` | Record the quality |
| `standard_star_selection.py` | Picks the standard star of a spectrum |
| `registration_tuning.py`, `standard_star_tuning.py` | Work out tuned values from stored data |
| `held_parameter_values.py` | Reads each tuned value once for each star, to save time |

## Related pages

- [Spectroscopy](../../../../documentation/pipelines/spectroscopy.md)
- [Spectroscopy pipeline](../README.md)
- [Processing](../processing/README.md), the next stage
- [Data files](../data/README.md)
