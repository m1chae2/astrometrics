# Asteroid detection

This folder holds the asteroid detection pipeline. It searches the frames of one field for faint points of light that move against the stars. A single stack cannot show them, because it smears whatever moves.

The search is experimental. How often it is wrong on real data is not measured, so a person should check every result. The app does not show the results, and only a script starts a search.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How it works

1. **Estimate the pointing.** A single frame has no plate solution of its own. The pipeline takes the turn and scale from the stack and the position from the mount.
2. **Find the points of light** in every frame, with the star finder of astrometry.
3. **Correct the pointing.** The mount is slightly off in each frame, which would make every star seem to move. The pipeline finds the one shift that lines most points up with the stars of the stack. The scatter that is left is the position error of the frame.
4. **Link the points.** Points from the frames of one night are joined into tracks. A track must show in several frames, follow a straight line at a steady and likely speed, move by more than the position error, and never go back. A star whose measured position only jitters fails these tests.
5. **Ask about known asteroids.** The SkyBoT service says which asteroids were near the start and the end of the track. A match must fit both. The number of questions in one run is limited, and a track that was not asked about is marked as not checked.
6. **Record the checks.** A run that finds nothing says little unless it could have found something, so the checks say whether it could.

## Limits

- An asteroid seen on two nights appears twice, because joining nights would need an orbit.
- Fast objects are left out on purpose. They draw a streak in one frame, and most such streaks are satellites.
- A slow object needs a long series of frames before it moves enough to be seen.

## Files

| File | Purpose |
| --- | --- |
| `runner.py` | Runs a search for one target and saves the result with the stack it used |
| `pipeline.py` | Runs the steps and corrects the pointing |
| `frame_wcs_composer.py` | Estimates where each frame points |
| `detection.py` | Links the points and tests the tracks |
| `ephemeris.py` | Asks SkyBoT about known asteroids |
| `record_quality.py`, `metrics.py` | Build, declare and store the checks |
| `mpc_report.py` | Writes positions in the formats of the Minor Planet Center; no step calls it yet, and nothing is sent |
| `rotation_period.py` | Looks for the spin of an asteroid in its brightness; no step calls it yet |

## Related pages

- [Asteroid detection](../../../documentation/pipelines/asteroid_detection.md)
- [Moving objects](../../../documentation/basics/moving_objects.md)
- [Astrometry pipeline](../astrometry/README.md)
- [Pipelines](../README.md)
