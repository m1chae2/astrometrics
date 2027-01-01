# Photometry

This folder holds the photometry pipeline. It measures how bright each star is in every frame of a target and builds a *light curve*, the brightness of one star against time. It then says which stars change more than noise explains, and looks for repeating patterns.

The hard part is telling a real change from everything else. Cloud dims all stars at once, faint stars scatter more than bright ones, and among thousands of stars a few constant ones look variable by chance.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Group the frames.** Frames of one night with the same camera settings are measured together. Frames that stacking set aside are skipped, because stacking decides which frames are bad.
2. **Calibrate each frame.** The dark signal is subtracted and the frame is divided by the flat field, with the same calibration frames stacking would pick. A frame with no matching flat or dark is measured anyway, and the job says so.
3. **Measure the stars.** One list of stars serves the whole run. It comes from the stack, which must have a plate solution. The record of how the stack was lined up gives the place of each star in each frame. The light inside a small circle is added up and the sky is subtracted. Saturation is judged on the raw frame.
4. **Divide by comparison stars.** Each star is divided by the combined light of a fixed group of steady stars in the same frame. What all stars share, such as thin cloud, cancels. A frame that still looks wrong is dropped.
5. **Test for change.** Each star is compared with constant stars of the same brightness. Three different measures must agree before a star is called a candidate, and the chance of a false alarm is corrected for the number of stars tested.
6. **Join the nights.** Each night has its own comparison stars, so its scale can differ. The many stars that nights share put them on one scale. One star that really changed cannot move that scale, so its change is kept. A night without a flat field is not compared with nights that have one.
7. **Search for periods.** The target's own star and a few of the brightest others are searched for a repeating rise and fall and for a repeating dip. The result is tested on nights that the search did not use.
8. **Judge and save.** The run records its checks. A light curve is saved only when the star is bright enough for it to be useful.

Setups with different telescopes, cameras or filters are tested apart, because their noise differs. A new run replaces only the points of the frames it measured. The job says how many light curves still hold points from an older version of the method.

## Honest errors

Every point carries an error bar. It covers the light of the star, the sky, the camera, the dark signal and the twinkling of the star. It leaves out the noise of the calibration frames, which is the same in every frame that uses them. A value below zero is kept, because dropping it would make a faint star look too bright. Points where the star was saturated stay in the table with a mark, and no test uses them. When the noise of the camera is not known, the result says it was assumed.

## Limits

The brightness is relative to the comparison stars and not tied to a catalog scale. The tests assume that errors are independent from point to point, so a slow drift can look more certain than it is. The rules were checked on made-up fields and on few real ones.

## Files

| Folder or file | Purpose |
| --- | --- |
| [`pre_processing/`](pre_processing/README.md) | Measures the brightness of each star in each frame |
| [`processing/`](processing/README.md) | Compares the stars, tests for change and searches for periods |
| [`post_processing/`](post_processing/README.md) | Says how far to trust the result and records the checks |
| `runner.py` | Runs photometry for one target |
| `batch.py` | Measures each night and joins them |
| `session_tie.py` | Puts the nights on one brightness scale |
| `working_light_curve.py` | Holds the measurements during a run and builds the saved records |
| `star_inspection.py` | Measures one star that a person clicked |
| `run_warnings.py` | Collects the warnings of a run |
| `metrics.py` | Declares the measurements and checks |

## Related pages

- [Photometry](../../../documentation/pipelines/photometry.md)
- [Brightness and variable stars](../../../documentation/basics/brightness.md)
- [Astrometry pipeline](../astrometry/README.md), which gives the stars and the plate solution
- [Pipelines](../README.md)
