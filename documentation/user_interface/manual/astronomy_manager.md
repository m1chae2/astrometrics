# Astronomy Manager

![Astronomy Manager](../user_guides/assets/astronomy_manager.png)

The Astronomy Manager shows the light curve (brightness history) and the spectrum of each identified star. Results come from the analysis run in [Image Processing](image_processing.md). This page describes the layout of the Astronomy Manager, the star selection, the plots and the Stellar Analysis panel.

## Layout

The view has three columns. The left column selects a star. The center column shows the star summary and two plots. The right column holds the Timeline and Stellar Analysis panels. Selecting a target opens its most useful star: one with a spectrum first, then one with photometry, then the first star.

## Star selection

| Control | Action |
| --- | --- |
| By target and By spectral class | Browsing mode. By target lists targets. By spectral class lists star classes from O (hottest) to M (coolest) |
| Targets or Spectral classes list | Selects a target or a class. Each has a search box |
| Star list | Lists the stars for the selection. S marks a star with a spectrum. P marks a star with photometry (brightness measurements). Prev and Next page through long lists |
| Star summary card | Shows the star name, spectral type, RA / Dec, Mag (a smaller value is brighter) and the targets that contain the star. A target name opens that target in Image Processing |
| Locate in Planetarium | On the summary card. Centers the [Planetarium](planetarium.md) on the star |

## Plots

| Control | Action |
| --- | --- |
| Spectrum panel | Plots flux against wavelength. A click on the plot places a marker that shows the wavelength in Å (ångström; 1 Å is 0.1 nm). × removes a marker |
| Hide Feature Lines | Shows or hides the labeled lines for spectral features |
| Photometry panel | Plots brightness over time. Brighter is up when the data are magnitudes |
| Time Series and Phase-Folded | Appear when a period is known. Phase-Folded overlays all cycles of the repeating change on one cycle |
| Timeline panel | Two sliders set the start and end of the time range shown in the plots |

A plot without data collapses to a one-line note.

## Stellar Analysis

| Control | Action |
| --- | --- |
| Quality card | First card of the panel. It states how far the star's result can be trusted. Each statement has a kind word (Result, Warning, Recommendation, Limit or Not enough data), a confidence chip (Measured, Partly measured or Tentative) and one or two sentences. Show all lists more statements |
| Evidence and Open image | A statement with cited frames has an Evidence button that lists those frames. Open image shows a frame in the [Image Viewer](image_viewer.md) |
| Show in calibration library | On a calibration statement. Opens the calibration row in the [Observatory Manager](observatory_manager.md) |
| Result sections | Light Curve, Stellar Classification, Glowing Gas, Emission Lines, Absorption Features and Repeating Patterns. Hovering over a result shows its meaning |
| Run period analysis | In the Period Search section. Searches the light curve for a regular rise and fall or a repeating dip. Appears only when the star has no result yet and enough measurements |

## Summary

- The Astronomy Manager shows the light curve and the spectrum of each identified star.
- The left column selects a star, and the center column shows its summary and plots.
- The right column holds the Timeline and Stellar Analysis panels.

## Related pages

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Planetarium](planetarium.md)
- [Stacking images tutorial](../../tutorials/stacking_images.md)
- [Stacking](../../pipelines/stacking.md)
