# Spectroscopy

This folder holds the spectroscopy pipeline. It turns an image taken through a grating, a plate that spreads light into its colors, into a calibrated spectrum for every star in the field. It then suggests a spectral type (a letter class for the temperature of a star), tests for dark and bright lines, and compares the result with star catalogs.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Find the stars.** The pipeline borrows the plate solution and the detected stars of a normal stack of the same field. Without a solution it does not run and says why. It never starts astrometry itself and never searches the spectral image for stars.
2. **Read each spectrum.** It adds up the light along each spectrum trail, takes off the sky, and turns distance along the trail into wavelength. A spectrum too weak to use is dropped, except that of the target.
3. **Remove what is not the star.** It corrects for the sensor, the optics and the air. These corrections are measured on other stars of known type, never on the star itself.
4. **Read the lines and the type.** It tests for lines and compares the spectrum with reference spectra. A spectrum made of bright lines is glowing gas and gets no star type.
5. **Check the result.** It compares the finished result with catalogs and with the Gaia space telescope. A disagreement is recorded and changes nothing.

No catalog value enters the reading of a star's own spectrum, so the comparison at the end is a real test.

Quality is measured on the raw image and after each of the three stages, so a reader can see where it was lost. The run as a whole also gets checks. A check that could not look is marked as not checked, never as passed.

## Limits

The blur is large, so neighboring types look alike and only the letter of a type is reliable. Giants read as cooler stars, because the type is matched against dwarf stars only. Blue light from a second, fainter copy of the spectrum can fall on the red end. The pipeline marks where that could matter and does not remove it.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`pre_processing/`](pre_processing/README.md) | Turns the image into calibrated spectra |
| [`processing/`](processing/README.md) | Finds the lines, the type and the color of each spectrum |
| [`post_processing/`](post_processing/README.md) | Compares the results with catalogs and builds the records and checks |
| [`data/`](data/README.md) | Reference spectra and measured properties of the instrument |
| [`utilities/`](utilities/README.md) | Camera calibration and a check of spectral stacks |
| `runner.py` | Runs one spectral stack from start to end |
| `pipeline.py` | Takes every star of the stack through the three stages, several at a time |
| `record_and_flag_spectroscopy_stars.py` | Saves the stars and lists the types a person should look at |
| `frame_analysis.py` | Reads the spectra of a single file outside a full run |
| `metrics.py` | Declares the quality measurements and checks |
| `classification_tuning.py`, `instrument_tuning.py`, `trail_width_tuning.py` | Work out tuned values from stored spectra |
| `spectrum_tuning_data.py`, `tuning_data.py` | Read the stored spectra for that work |

## Related pages

- [Spectroscopy](../../../documentation/pipelines/spectroscopy.md)
- [Spectra](../../../documentation/basics/spectra.md)
- [Pipelines](../README.md)
- [Scripts](../../scripts/README.md), some of which check and calibrate this pipeline
