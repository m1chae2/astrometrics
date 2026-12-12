# Measuring a variable star

This tutorial measures the brightness of a star in every frame of a target and plots it as a light curve. A light curve is a plot of brightness over time. A variable star is a star whose brightness changes.

:::{admonition} Same task elsewhere
:class: seealso

- In Python: [Using the libraries: Brightness and light curves](../api/using_the_libraries.md#brightness-and-light-curves) and the [notebook](../notebooks/astrometrics/user_guide/04_variable_star_light_curve.ipynb).
- How it works: the [Photometry pipeline](../pipelines/photometry.md).
:::

## Requirements

- At least 10 light frames of the target, taken over one or more sessions, and a finished stack that is plate solved. See [Stacking images](stacking_images.md) and [Identifying stars](identifying_stars.md).
- A star of interest in the field.

## 1. Target selection

1. Click the mode button in the status header and choose Image Processing.
2. Click the target in the Targets list.

## 2. Frame check

1. In the File Browser, click the check box in the table header to tick every frame.
2. Read the Status column. A frame marked Rejected or Outlier is left out of the measurement.
3. Click the Data tab. The frame status timeline shows every frame of the target as one square, grouped by night. Hover over a square to read its file name, time and status.

## 3. Photometry

Photometry measures brightness.

1. Open the arrow beside Analyze Target and choose Photometry. Photometry runs astrometry first when the stack has no plate solution or the solution is older than the stack.
2. Click the Analysis tab and watch the log until the job ends. The button reads Cancel while the job runs.
3. Click the Data tab. The results show Total Images, Stars Found and Frames Processed.

## 4. Star selection

1. Click the Astrometry button above the viewer. With a frame selected, the labels show the target's catalog stars.
2. Click the label of the star. A message states that the star is opening in the Astronomy Manager.
3. In the star list on the left, find the star. A P badge marks a star with photometry. If the note No photometry has been recorded for this star appears, select another star with a P badge.

## 5. Light curve

1. Read the Photometry panel in the middle. It plots brightness against time, with one point for each frame. When the data are magnitudes, brighter is up.
2. In the Stellar Analysis panel on the right, read Measurements and Time span under Light Curve.
3. Drag the two Timeline sliders to select part of the time range.

## 6. Period search

1. If a Run period analysis button shows under Period Search, click it. The search looks for brightness that rises and falls on a regular schedule.
2. Read the Repeating Patterns section.
3. When a period is found, click Phase-Folded above the plot. The plot then overlays every cycle on one another. Click Time Series to return.

## Result

The Photometry panel shows how the star changed during the observation. Most stars give points that scatter around a flat line, because most stars do not change. Scatter alone is measurement noise.

A Repeating Patterns section gives a Detected period or a Possible period and a Chance of noise. A lower Chance of noise is stronger evidence that the period is real. The Quality card above the analysis states how far each result can be trusted, with a chip that reads Measured, Partly measured or Tentative.

## Related pages

- [Photometry pipeline](../pipelines/photometry.md)
- [Brightness](../basics/brightness.md)
- [Window](../user_interface/manual/window.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
