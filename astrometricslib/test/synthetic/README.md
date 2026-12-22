# Synthetic test data

This folder makes artificial images, spectra and light curves for the tests. In a real image nobody knows the exact brightness of a star. Here the right answer is put in, so a test can check that a measurement gets it back.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

A generator draws a clean picture, adds sky and then adds noise like that of a real camera. The noise comes from a seed number, so the same call always gives the same picture. The noise can be turned off, to see whether a measurement is wrong even without it.

The spectra are simplified: distance along the trail changes evenly with wavelength. A real grating does not do that exactly, so a test of the wavelength scale must work out its own line positions.

## Files

| File | Purpose |
| --- | --- |
| `photometry_frame.py` | A star field, or a series of frames in which it drifts, turns or changes brightness |
| `frame_solutions.py`, `frame_worker.py` | The exact plate solutions of such a series, and a measurement of it as the pipeline makes it |
| `spectral_frame.py` | A star with its spectrum trail and dark lines |
| `gaia_xp_spectra.py` | A spectrum and its Gaia counterpart, with a known tilt and shift between them |
| `variability_field.py` | The light curves of a field of stars, a few of which vary |
| `sky_map.py`, `fake_simbad.py` | A simple plate solution, and a stand-in for the SIMBAD database |
| `point_stars.py` | Draws simple stars on an image quickly |
| `_pixel_math.py` | The light that falls in each pixel, shared by the generators |
| `test_synthetic_generators.py`, `test_wavelength_dependent_trace.py`, `test_stand_ins.py` | Check the generators themselves |

```bash
.venv/bin/pytest astrometricslib/test/synthetic -q
```

A new generator follows the rules at the top of `__init__.py` and needs a test that recovers what was put in.

## Related pages

- [Golden tests](../golden/README.md), which use real frames
