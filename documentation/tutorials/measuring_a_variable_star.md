# Measuring a variable star

This tutorial measures the brightness of a star in every frame of a target and plots it as a [light curve](../basics/brightness.md#light-curves) and checks whether the star varies. This page explains how to check the frames, run photometry, select a star, read the light curve and search for a period.

## Requirements

- Many light frames of the target, taken over one or more sessions, and a finished stack that is plate solved. See [Stacking images](stacking_images.md) and [Identifying stars](identifying_stars.md).
- A star of interest in the field.

## Steps

1. **Target selection.** Choose the target in Image Processing. See [Window](../user_interface/manual/window.md) and [Image Processing](../user_interface/manual/image_processing.md).
2. **Frame check.** In the File Browser, the Status column marks each frame. A frame marked Rejected or Outlier is left out of the measurement. On the Data tab, the frame status timeline shows every frame of the target as one square, grouped by session. Hover over a square to read its file name, time and status.
3. **Photometry.** Open the arrow beside Analyze Target and choose Photometry. Photometry runs astrometry first when the stack has no plate solution or the solution is older than the stack. Click the Analysis tab and watch the log until the job ends. The button reads Cancel while the job runs. On the Data tab, the results show Total Images, Stars Found and Frames Processed.
4. **Star selection.** Click the Astrometry button above the viewer. With a frame selected, the labels show the catalog stars of the target. Click the label of the star. The app opens it in the Astronomy Manager. In the star list on the left, a P badge marks a star with photometry. If the note No photometry has been recorded for this star appears, select another star with a P badge.
5. **Light curve.** The Photometry panel in the middle plots brightness against time, with one point for each frame. When the data are magnitudes, brighter is up. In the Stellar Analysis panel on the right, the Measurements row of the Brightness section gives the number of measurements and the time they span. Drag the two Timeline sliders to select part of the time range.
6. **Period search.** If a Run period analysis button shows under Brightness, click it. The search looks for brightness that rises and falls on a regular schedule. Read the Period row of the Brightness section: it gives the period, or None found. When a period is found, click Phase-Folded above the plot to overlay every cycle on one another. Click Time Series to return.

## Result

The Photometry panel shows how the star changed during the observation. Most stars give points that scatter around a flat line, because most stars do not change.

In the Brightness section, the Change row says whether the brightness changes by more than the noise, and the Period row gives the period of any regular pattern found. The Quality card above it states how far each result can be trusted. Measurement details holds the numbers: for each telescope, camera and filter setup, a Chance of noise and a Corrected value that allows for the number of stars tested, and for each search, the period and its Chance of noise. A lower Chance of noise is stronger evidence that the period is real.

## Summary

- Photometry measures the brightness of a star in every frame.
- The light curve plots brightness against time, with one point for each frame.
- A period search looks for brightness that rises and falls on a regular schedule.

## Sections

- [Photometry pipeline](../pipelines/photometry.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Variable star light curve notebook](../notebooks/astrometrics/user_guide/04_variable_star_light_curve.ipynb)
- [Using the libraries: brightness and light curves](../api/using_the_libraries.md#brightness-and-light-curves)
- [Glossary](../Glossary.md)
