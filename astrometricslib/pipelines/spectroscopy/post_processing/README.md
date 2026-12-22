# Spectroscopy post-processing

This folder compares a finished spectrum with what is already known about the star and builds the records that are saved. The analysis always names some closest type, even when none fits well, so these checks show how far to trust it. Nothing here changes a measured value.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Compare with the catalog.** The measured type and color are compared with the catalog's. A disagreement can mean that a bright neighbor's light was read, so the difference is recorded and the spectrum is kept. A catalog giant is a known exception, because the type is matched against dwarf stars only.
2. **Record the effect of dust.** When Gaia gives the dust in front of a star, a copy of the spectrum is corrected and typed again. The record keeps that type beside the measured one, for comparison only.
3. **Compare with Gaia's spectrum.** Gaia measured low-resolution spectra from space with a different instrument. A tilt between the two points at the color correction, and a sideways shift points at the wavelengths. Only spectra already on the disk are used, because the archive is too slow to ask during a run.
4. **Record each check.** Every check is a number with its limit and its outcome. There is no single verdict on whether to trust a star; what to do about a weak result is for the observing library to suggest.
5. **Check the whole run.** The results of all stars are combined, for example how well their wavelengths agree. Only shifts that were reliable enough to apply are counted there, and the stars left out are named.

## Files

| File | Purpose |
| --- | --- |
| `compare_to_catalog.py` | Compares the type and color with the catalog, and records the effect of dust |
| `compare_to_gaia_xp.py` | Compares the spectrum with Gaia's |
| `assess_output_quality.py` | Records the quality of the final result and lists the types a person should look at |
| `spectrum_record.py` | Builds the record that is saved with the star, and says why a star got no type |
| `wavelength_scale.py` | Checks how well the wavelengths of a run agree |
| `record_quality.py` | Builds and stores the checks of the run |

## Related pages

- [Spectroscopy](../../../../documentation/pipelines/spectroscopy.md)
- [Quality checks](../../../../documentation/introduction/judging_quality.md)
- [Spectroscopy pipeline](../README.md)
- [Processing](../processing/README.md), the stage before
