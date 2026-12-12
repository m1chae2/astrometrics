# Asteroid detection

The asteroid detection pipeline searches a sequence of frames of one field for moving objects: asteroids and other small bodies that orbit the Sun. It tracks faint dots that shift position from frame to frame in a way a fixed star does not, then checks each confirmed mover against a list of known asteroids. The pipeline is experimental. The analysis orchestrator of the app leaves it out of the selectable stages (`SELECTABLE_STAGES` in `backend/services/analysis/analysis_orchestrator.py`), so no app view shows its results, and it runs only when a script asks for it. Its false-positive rate on real data is not measured, so a person should check every result.

## Inputs

- The target's individual light frames. The search uses single frames because a stack smears a moving object.
- A stack of the same field with a plate solution (a sky map found by matching stars to a catalog). The stack supplies the reference stars and the orientation of the frames. See [astrometry](astrometry.md) and [stacking](stacking.md).
- The pointing the mount wrote into each frame header (RA, Dec and image size), and each frame's time.
- An online ephemeris service, SkyBoT, which lists the known minor planets near a sky position at a given time. An ephemeris is a table of where a solar-system body is on the sky over time.
- The configured `[Processing.MovingObject]` settings.

## Stages

The code is in `astrometricslib/pipelines/asteroid_detection/`. Its coordinator, `pipeline.py`, runs the stages in this order.

1. **Estimate each frame's pointing** (`frame_wcs_composer.py`). A raw light frame usually has no plate solution of its own. The stage builds a World Coordinate System (WCS, the mapping from pixel to sky position) for each frame. It takes scale and rotation from the stack, turns it by the frame's own transform (a frame from the other side of a meridian flip is turned half a turn), and centers it on the mount's reported RA and Dec.
2. **Find point sources** in every frame with the detector that astrometry uses (`SourceDetector`). Round sources are kept. A fast object draws a streak and is dropped.
3. **Correct the pointing and measure the position error** (`pipeline.py`). An amateur mount's pointing is often off by tens of arcseconds to a few arcminutes, which would make every star appear to move. For each frame the stage finds the one shift in RA and Dec that lines up the most dots with the stack's reference stars. It finds the shift by voting: every dot-to-star offset within the search radius is counted, and the offset most pairs share wins. A frame with too few votes keeps its mount pointing. The scatter of the stars that remain after the shift gives the frame's position error on each sky axis. The detector uses that error in the next stage.
4. **Track dots and filter noise** (`detection.py`, `MovingObjectDetector`). The detector groups detections by observing night (local noon to local noon) and links dots within a night. A dot joins a chain only if it lies within a match radius of the chain's last dot. Each chain then passes a cascade of checks:
   - Stationary check: a dot that never moves is a hot pixel or a star.
   - Straight-line check: a straight-line fit of sky position against time must leave residuals (distances of the dots from the fitted line) no larger than the position error explains, judged separately on each axis.
   - Rate check: the rate must fall in the allowed range.
   - Displacement check: the fitted line must carry the object several position errors between the first and the last frame, which rejects a star whose measured position only jitters.
   - Direction check: a real mover only goes forward along its direction, so a chain that moves back and forth is rejected.

   Every candidate keeps the stage it reached (`CascadeStage`). A rejected candidate keeps the stage that rejected it. A survivor reaches `rate_linearity_confirmed`. RA differences go through a wrap-around helper so a field that straddles RA = 0 behaves correctly.
5. **Check survivors against known asteroids** (`ephemeris.py`, `EphemerisCrossMatcher`). For each survivor the matcher asks SkyBoT for known bodies near the first detection and near the last one. A known asteroid matches only if it lies within the match radius at both moments. A match reaches `ephemeris_matched`. An unmatched survivor is a real mover that is not identified as a known body. One run sends a limited number of questions. A mover skipped because of the limit is neither matched nor known to be new, and the run reports it.

Two parts are not wired into the run. `rotation_period.py` can search a track's brightness history for a repeating pattern, but no stage calls it. `mpc_report.py` can write the 80-column observation line and the ADES (Astrometry Data Exchange Standard) pipe-separated report of the Minor Planet Center (MPC, the international clearing house for asteroid positions). Nothing in the pipeline submits a report.

A real asteroid seen on two nights comes out as two separate candidates, because no step joins tracks across nights.

## Outputs

The run returns a `ProcessTargetResult` with the search's result under `results["asteroids"]`, and records one `analysis` job.

- **Moving-object candidates.** One entry per surviving chain, with its detections, its cascade stage, its fit residuals in arcseconds, and its position error.
- **Ephemeris match.** For a matched mover, the separation from the known asteroid at the first and last detection.
- **Run summary.** Counts of frames searched, chains tested and movers confirmed, matched and unmatched.
- **Run gates.** Pass or fail records, described under quality checks.
- **Quality measurements.** Stored through the shared metric registry beside the summary.

## Quality checks

The run records gates. Each gate is passed, failed or not checked, and a check that could not look is never recorded as passed.

- `search_frames` records whether enough frames were searchable for a mover to be found at all. A search that finds nothing says little unless it could have found something.
- `pointing_metadata` fails when a frame lacks RA, Dec or image size in its header.
- `ephemeris_cross_match` fails when SkyBoT could not be reached, or when the question limit left confirmed movers unchecked.
- `unmatched_movers` fails when a mover moved in a straight line but matched no known asteroid. This warning means the mover deserves a manual look.
- `track_residuals` fails when a frame had no measured position error and an assumed default stood in for it.

The run metrics also count SkyBoT queries attempted and failed, so a failed query is not mistaken for a field with no known asteroids. A clean run on a field far from the ecliptic (the band of sky around the plane of the Earth's orbit, where most asteroids appear) confirms only that nothing was found. The status of each limit (Measured, Partly measured, Design estimate) is listed on the [parameters](../api/parameters.md) page.

## Running it

In the desktop app, the Image Processing view does not show asteroid results, and the Analyze Target button does not run this pipeline. A script can run it in the Command Console (see the [User Manual](../user_interface/user_guides/User_Manual.md)), where `astrometrics` is already defined.

```python
from astrometricslib import Astrometrics, get_configuration

astrometrics = Astrometrics(get_configuration())
target = astrometrics.targets.get("M 13")
stack = target.stacks[0]

result = astrometrics.processing.asteroids.run(target, stack)
figure = astrometrics.visualization.plot_asteroids(target)
```

The run needs a stack of the target that has been plate solved with `processing.astrometry.run(target, stack)`.

## Related pages

- [Astrometry](astrometry.md)
- [Stacking](stacking.md)
- [Quality checks](../introduction/judging_quality.md)
- [Glossary](../Glossary.md)
