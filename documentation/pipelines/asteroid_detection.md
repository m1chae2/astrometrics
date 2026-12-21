# Asteroid detection

Asteroids are small rocky bodies that orbit the Sun. Against the background stars they shift from one frame to the next. The asteroid detection pipeline searches a sequence of frames of one field for faint point sources that move in this way, then checks each confirmed mover against a list of known asteroids. It produces a list of moving-object candidates, each marked as a known asteroid or as an unidentified mover. The pipeline is experimental, and every result needs a manual check. It needs a stack of the same field with a plate solution (see [astrometry](astrometry.md) and [stacking](stacking.md)). This page explains the processing steps, the results, how the desktop app starts the pipeline and the quality checks of asteroid detection.

:::{figure} ../_static/diagrams/asteroid_detection.svg
:alt: The six steps of asteroid detection, from individual frames and a plate-solved stack to moving-object candidates stored in the library.
:width: 100%

The steps of asteroid detection, in order. A dashed box holds what a step sets aside.
:::

## Process

:::{admonition} In Python
:class: python-call

- {py:attr}`astrometrics.processing.asteroids.run(target, stack) <astrometricslib.ProcessingPipelines.asteroids>` runs every step below. The stack is an entry of `target.stacks` with a plate solution.
:::

1. **Gather inputs.** The search uses the individual frames, because a stack smears a moving object. The stack supplies the plate solution, the mapping from pixel positions to sky positions.
2. **Estimate the pointing of each frame.** A single frame has no plate solution of its own. The pipeline builds one from the stack and the position the mount reported.
3. **Find point sources.** Round point sources are detected in every frame. Streaks from fast objects are dropped.

   :::{admonition} Tools used
   :class: tip
   - Star detection: [`photutils.detection.DAOStarFinder`](https://photutils.readthedocs.io/en/stable/api/photutils.detection.DAOStarFinder.html).
   - Sky background: [`photutils.background.Background2D`](https://photutils.readthedocs.io/en/stable/api/photutils.background.Background2D.html).
   :::
4. **Correct the pointing.** Small errors in the mount pointing would make every star seem to move. The pipeline finds the shift that lines the point sources up with the reference stars of the stack and uses the remaining scatter as the position error.

   :::{admonition} Tools used
   :class: tip
   - Nearest-neighbor search: [`scipy.spatial.cKDTree`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.cKDTree.html).
   :::
5. **Link point sources into tracks.** Point sources from consecutive frames of one session are joined into chains. A chain stays only if it moves in a straight line, at a plausible speed, by more than the position error, and in one direction. Learn more: [*Introductory Statistics 2e*, 12.3 The Regression Equation](https://openstax.org/books/introductory-statistics-2e/pages/12-3-the-regression-equation).

   :::{admonition} Tools used
   :class: tip
   - Nearest-neighbor search: [`scipy.spatial.cKDTree`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.cKDTree.html).
   :::
6. **Check against known asteroids.** The pipeline asks the SkyBoT online service which known asteroids lay near the track at its start and end. A track that matches both is a known asteroid. Learn more: [*Astronomy 2e*, 13.1 Asteroids](https://openstax.org/books/astronomy-2e/pages/13-1-asteroids).

   :::{admonition} Tools used
   :class: tip
   - Known-asteroid lookup: [`astroquery.imcce.Skybot`](https://astroquery.readthedocs.io/en/latest/imcce/imcce.html), using the [SkyBoT service](https://ssp.imcce.fr/webservices/skybot/).
   :::

## Results

- The moving-object candidates with their detections, how far each progressed through the checks, and, for known asteroids, the separation from the predicted position.
- A summary that counts the frames searched, the chains tested, and the movers confirmed, matched and unmatched.
- A real asteroid seen in two sessions appears as two separate candidates.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.visualization.plot_asteroids(target) <astrometricslib.Visualization.plot_asteroids>` draws the stack with the detected tracks.
:::

## In the desktop app

The desktop app does not show these results, and Analyze Target does not run this pipeline. A Python script starts it. Scripts are written in VS Code against the Python libraries (see [Using the libraries](../api/using_the_libraries.md)).

## Quality checks

Each check is recorded as passed, failed or not checked. The run reports a failure when too few frames could be searched, when a frame lacks pointing information, when the SkyBoT service could not be reached, or when a mover matched no known asteroid and needs a manual check.

## Summary

- The asteroid detection pipeline searches a sequence of frames for faint point sources that move against the stars.
- It checks each confirmed mover against a list of known asteroids.
- The pipeline is experimental, and every result needs a manual check.

## Sections

- [Moving objects](../basics/moving_objects.md)
- [Stacking](stacking.md)
- [Astrometry](astrometry.md)
- [Photometry](photometry.md)
- [Spectroscopy](spectroscopy.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
