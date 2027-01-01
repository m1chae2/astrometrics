# Synthetic test data

This folder makes artificial images, spectra and light curves for the tests. In a real image nobody knows the exact brightness of a star. Here the right answer is put in, so a test can check that a measurement gets it back.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

A generator draws a clean picture, adds sky and then adds noise like that of a real camera. The noise comes from a seed number, so the same call always gives the same picture. The noise can be turned off, to see whether a measurement is wrong even without it.

The spectra of `spectral_frame.py`'s first generator are simplified: distance along the trail changes evenly with wavelength. A real grating does not do that exactly, so a test of the wavelength scale must work out its own line positions. The gold field uses the grating equation.

## The gold field

It is the real pipeline with all of its tools. Only the inputs are known, so the outputs can be judged. The inputs come from physical equations, not from photographs taken with a telescope.

The stars have the real places and Gaia brightness of the field of the open cluster M 39. Their temperatures, spectral lines and one variable star are made up and written in `gold_field_truth.ecsv`. The frames are drawn from that table when a test runs, with the camera's measured noise, a flat field, warm pixels, vignetting, dust, a made-up observing site and matching bias, dark and flat frames. No frame is stored.

A run differs from a normal run in these ways:

- StarNet2 is left out, because its license forbids using it to test other software. It changes only preview pictures.
- GraXpert and Cosmic Clarity are left out. They change only preview pictures.
- The star catalog entries come from the truth table's Gaia columns, stored in the run's own cache. Nothing is asked online, and the made-up temperatures, lines and brightness changes are in no catalog entry.

A run moves frames into its library, so it must never reach a real one. It happens in a sandbox that can write only the run's own folder (`gold_sandbox.py`), and it stops before creating anything if the program resolves a folder outside it (`gold_child.py`).

## Files

| File | Purpose |
| --- | --- |
| `photometry_frame.py` | A star field, or a series of frames in which it drifts, turns or changes brightness |
| `frame_solutions.py`, `frame_worker.py` | The exact plate solutions of such a series, and a measurement of it as the pipeline makes it |
| `spectral_frame.py` | A star with its spectrum trail and dark lines |
| `variability_field.py` | The light curves of a field of stars, a few of which vary |
| `sky_map.py`, `fake_simbad.py` | A simple plate solution, and a stand-in for the SIMBAD database |
| `point_stars.py` | Draws simple stars on an image quickly |
| `_pixel_math.py` | The light that falls in each pixel, shared by the generators |
| `gold_field.py`, `gold_field_truth.ecsv` | The gold field's frames and calibration frames, and the truth they are drawn from |
| `stellar_models.py`, `detector.py` | The made-up stars' light, and the camera's noise |
| `gold_sandbox.py`, `gold_child.py`, `gold_run.py` | A protected run of the pipelines on the gold field |
| `repeat_study.py` | Repeats the spectra with new noise, to judge the error bars |
| `line_fit.py`, `equation_checks.py` | An independent line fit, and the outside values the notebook quotes |
| `test_synthetic_generators.py`, `test_wavelength_dependent_trace.py`, `test_stand_ins.py`, `test_gold_field.py`, `test_gold_run.py` | Check the generators themselves and the protection of a run |

```bash
.venv/bin/pytest astrometricslib/test/synthetic -q
```

The run of the pipelines on the gold field takes about ten minutes, needs Siril and its Gaia catalog, and lies in `astrometricslib/test/test_gold_field_pipeline.py`. The repeats are made by hand:

```bash
.venv/bin/python -m astrometricslib.test.synthetic.repeat_study ~/.cache/astrometrics/gold --seeds 0-10 --publish
```

A new generator follows the rules at the top of `__init__.py` and needs a test that recovers what was put in.

## Related pages

- [Golden tests](../golden/README.md), which use real frames
