# Asteroid detection

Asteroids are small rocky bodies that orbit the Sun. Against the background stars they drift slowly from one frame to the next. The asteroid detection pipeline searches a sequence of frames of one field for faint dots that move in this way, then checks each confirmed mover against a list of known asteroids. It produces a list of moving-object candidates, each marked as a known asteroid or as an unidentified mover. The pipeline is experimental, and every result needs a manual check.

## Process

1. **Gather inputs.** The search uses the individual frames, because a stack smears a moving object. It also needs a stack of the same field with a plate solution, the map from image position to sky position (see [astrometry](astrometry.md) and [stacking](stacking.md)).
2. **Estimate each frame's pointing.** A single frame has no plate solution of its own. The pipeline builds one from the stack and the position the mount reported.
3. **Find point sources.** Round dots are detected in every frame. Streaks from fast objects are dropped.

   :::{admonition} Tools used
   :class: tip
   - Star detection: [`photutils.detection.DAOStarFinder`](https://photutils.readthedocs.io/en/stable/api/photutils.detection.DAOStarFinder.html).
   - Sky background: [`photutils.background.Background2D`](https://photutils.readthedocs.io/en/stable/api/photutils.background.Background2D.html).
   :::
4. **Correct the pointing.** Mount pointing is often slightly wrong, which would make every star seem to move. The pipeline finds the shift that lines the dots up with the reference stars of the stack and uses the remaining scatter as the position error.

   :::{admonition} Tools used
   :class: tip
   - Nearest-neighbor matching: [`scipy.spatial.cKDTree`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.cKDTree.html).
   :::
5. **Link dots into tracks.** Dots from consecutive frames of one night are joined into chains. A chain stays only if it moves in a straight line, at a plausible speed, by more than the position error, and in one direction.

   :::{admonition} Tools used
   :class: tip
   - Nearest-neighbor search: [`scipy.spatial.cKDTree`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.cKDTree.html).
   :::
6. **Check against known asteroids.** The pipeline asks the SkyBoT online service which known asteroids lay near the track at its start and end. A track that matches both is a known asteroid.

   :::{admonition} Tools used
   :class: tip
   - Known-asteroid lookup: [`astroquery.imcce.Skybot`](https://astroquery.readthedocs.io/en/latest/imcce/imcce.html), using the [SkyBoT service](https://ssp.imcce.fr/webservices/skybot/).
   :::

## Results

The run returns the moving-object candidates with their detections, how far each progressed through the checks, and, for known asteroids, the separation from the predicted position. A summary counts frames searched, chains tested, and movers confirmed, matched and unmatched.

The desktop app does not show these results, and Analyze Target does not run this pipeline. A script run in the Command Console starts it. A real asteroid seen on two nights appears as two separate candidates.

## Quality checks

Each check is recorded as passed, failed or not checked. The run reports a failure when too few frames could be searched, when a frame lacks pointing information, when the SkyBoT service could not be reached, or when a mover matched no known asteroid and deserves a manual look. A search that finds nothing says little unless it could have found something, so a clean result confirms only that nothing was found.

## Python

The same pipeline runs from Python. The example continues from the one on the [Stacking](stacking.md#python) page, which creates `astrometrics` and `target`.

```python
result = astrometrics.processing.asteroids.run(target, target.stacks[0])
figure = astrometrics.visualization.plot_asteroids(target)
```

The search reads the stack and its frames. Each result requires a manual check.

The [Using the libraries](../api/using_the_libraries.md) page describes the library and its other calls.

## Related pages

- [Moving objects](../basics/moving_objects.md)
- [Astrometry](astrometry.md)
- [Stacking](stacking.md)
- [Photometry](photometry.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Quality checks](../introduction/judging_quality.md)
