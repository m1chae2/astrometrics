# Spectroscopy utilities

This folder holds two tools that work beside the spectroscopy pipeline and are not steps of it.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

| File | Purpose |
| --- | --- |
| `calibration_tuner.py` | Finds the distance between the grating and the sensor, which sets the wavelength scale. It reads the spectrum of a bright star such as Vega, finds the hydrogen lines and saves the distance that puts them at their known wavelengths |
| `registration_quality.py` | Checks how well the frames of a spectral stack were lined up. It follows the star's zero order (the image the grating does not bend) from frame to frame and flags a frame where it jumps or fades. Stacking calls it |

## Related pages

- [Spectroscopy pipeline](../README.md)
- [Recording a spectrum](../../../../documentation/tutorials/recording_a_spectrum.md)
