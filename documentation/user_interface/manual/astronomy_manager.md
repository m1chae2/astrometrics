# Astronomy Manager

![Astronomy Manager](../user_guides/assets/astronomy_manager.png)

The Astronomy Manager shows the light curve (brightness history) and the spectrum of each identified star. Results come from the analysis run in [Image Processing](image_processing.md). This page describes the layout of the Astronomy Manager, the star selection, the plots and the Stellar Analysis panel.

## Layout

The view has three columns. The left column selects a star. The center column shows the star summary and two plots. The right column holds the Timeline and Stellar Analysis panels. A target lists its own star first (for a star target such as Albireo, the star itself), then stars with a spectrum, then the rest from brightest to faintest. Selecting a target opens the first star in that list that has a spectrum or photometry.

## Star selection

| Control | Action |
| --- | --- |
| By target and By spectral class | Browsing mode. By target lists targets. By spectral class lists star classes from O (hottest) to M (coolest) |
| Targets or Spectral classes list | Selects a target or a class. Each has a search box |
| Star list | Lists the stars for the selection. S marks a star with a spectrum. P marks a star with photometry (brightness measurements). Prev and Next page through long lists |
| Star summary card | Shows the star name and its type, RA / Dec, Mag (a smaller value is brighter), other names and the targets that contain the star. Catalog and measured values are labeled apart: a Catalog chip gives the type that the catalog lists, and a Spectrum chip gives the class measured from the star's own spectrum, with its likelihood when that was measured. Mag is the catalog magnitude. RA / Dec is the position that the app measured. A target name opens that target in Image Processing |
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
| Result sections | Light Curve, Stellar Classification, Glowing Gas, Catalog Comparison, Emission Lines, Absorption Features, Variability by Setup and Repeating Patterns. Hovering over a result shows its meaning |
| Stellar Classification | Type is the class letter measured from the star's own spectrum. When no type was found, Reason says why; when one was found, Notes gives what to keep in mind about it, such as dust that was not removed or emission lines that make the type unreliable. Three rows appear only when they were measured: 68% range, the range of types that holds the true type with 68% likelihood; Class likelihood, how likely it is that the class letter is right; and Reddening, how much dust between us and the star has reddened its light, with its 68% range |
| Glowing Gas | Replaces Stellar Classification for a spectrum made of bright emission lines, such as a nebula. Redshift is how far the lines moved toward red, as a fraction of their wavelength, with its error bar. A dash means it was not measured |
| Catalog Comparison | Sets the type and the reddening from the star's own spectrum beside the values that the catalogs list: the type from SIMBAD and the reddening from Gaia. Catalog values are shown only for comparison and never change the results. A dash marks a value that is not known. A note below the table names a difference worth a closer look |
| Emission Lines and Absorption Features | One row for each line tested: Line, Result (detected, possible, not measurable or Nebula light), Rest (where the line sits in a lab), Found at (where it was found in this spectrum), Depth (or Height for an emission line) with its 68% range, Eq. width (equivalent width, the width of continuum that holds the same area as the line), Sigma (the depth divided by its error bar) and Chance of noise. Nebula light is a line that the sky beside the spectrum shows too, so it is not the star's own |
| Variability by Setup | One row for each telescope, camera and filter setup: Setup, Points (the number of measurements), Chance of noise (how often a constant star would scatter this much) and Corrected (that chance after allowing for the number of stars tested). A setup that was not judged reads Not judged |
| Run period analysis | In the Period Search section. Searches the light curve for a regular rise and fall or a repeating dip. Appears only when the star has no result yet and enough measurements |

## Summary

- The Astronomy Manager shows the light curve and the spectrum of each identified star.
- The left column selects a star, and the center column shows its summary and plots.
- The right column holds the Timeline and Stellar Analysis panels.

## Sections

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Planetarium](planetarium.md)
- [Stacking images tutorial](../../tutorials/stacking_images.md)
- [Stacking](../../pipelines/stacking.md)
