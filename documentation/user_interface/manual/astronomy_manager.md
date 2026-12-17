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
| Quality card | First card of the panel. It states in one sentence how far the star's result can be trusted. An icon before the sentence marks its kind: a check mark for a result, a triangle for a warning, a lightbulb for a recommendation, a bar for a limit and a dashed circle for not enough data. Hovering over the icon names the kind and the confidence (Measured, Partly measured or Tentative). Show all lists more statements |
| Evidence and Open image | A statement with cited frames has an Evidence button that lists those frames. Open image shows a frame in the [Image Viewer](image_viewer.md) |
| Show in calibration library | On a calibration statement. Opens the calibration row in the [Observatory Manager](observatory_manager.md) |
| What kind of star | Short rows from the star's own spectrum. Type gives the class letter, from O (hottest) to M (coolest), with a few plain words, such as K · cool, orange. Catalog gives the type the catalog lists. A short note below the rows gives what to keep in mind, such as dust that was not removed. When no type was found, Type reads Not found and the note says why. For a spectrum made of bright emission lines, such as a nebula, the section reads What kind of object, with one row: Object, Glowing gas (nebula) |
| Lines found | One row for each line that the spectrum shows, by element, with Found or Possible. Lines, None found means that no tested line stood out from the noise. A Nebula light note names any line that the glowing gas beside the star also shows, because that line is not the star's own |
| Brightness | Short rows on the light curve. Measurements gives the number of measurements and the time they span. Change reads Beyond noise, Steady within noise or Not judged; hovering over Not judged shows why. After a search, Period gives the period of a regular rise and fall, or None found. Dips gives how often the star dims, such as Every 2.50 d, when the search found a repeating dip. A result that is likely but not certain is marked possible |
| Run period analysis | In the Brightness section. Searches the light curve for a regular rise and fall or a repeating dip. Appears only when the star has no result yet and enough measurements |
| Measurement details | Closed at first. A click on the title opens it. It holds the numbers behind the rows: the measured type with its 68% range and class likelihood, the reddening (how much dust has reddened the light) and the redshift, the catalog comparison with its sources, one table for each kind of line tested, the variability of each telescope, camera and filter setup by its name, and the results of the period and dip searches. A line table shows each line, its result and its depth (height for a bright line). Hovering over a row shows its other numbers, such as where the line was found and the chance it is noise. Hovering over a value or a column heading shows its meaning |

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
