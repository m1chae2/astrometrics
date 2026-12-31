# Astronomy Manager

![Astronomy Manager](../user_guides/assets/astronomy_manager.png)

The Astronomy Manager shows the light curve (brightness history) and the spectrum of each identified star. Results come from the analysis run in [Image Processing](image_processing.md). This page describes the layout of the Astronomy Manager, the star selection, the plots and the Stellar Analysis panel.

## Layout

The view has three columns. The left column selects a star. The center column shows the star summary and two plots. The right column holds the Stellar Analysis panel. A target lists its own star first (for a star target such as Albireo, the star itself), then stars with a spectrum, then the rest from brightest to faintest. Selecting a target opens the first star in that list that has a spectrum or photometry.

## Star selection

| Control | Action |
| --- | --- |
| Filter chips | The bar across the top is the [Planetarium](planetarium.md)'s: *Stars* (stars with a light curve or a spectrum), *Variable*, *Emission* and the classes from O (hottest) to M (coolest), then C (carbon stars) and WR (Wolf-Rayet stars), each with a count. Every chip that is on narrows the stars |
| Lines | A menu at the right of the chips. It lists the spectral lines that were found, each with its number of stars, the most first. Picking one keeps the stars that show it |
| Left column | The target list with its Filter Targets panel, as on the Planetarium. Picking a target slides to its stars, and the arrow goes back. With a chip or a line on, the list holds the matching stars of the whole library instead, or of the open target, the most likely first, in pages |
| Targets and stars | The display picks the first star that has a spectrum or a light curve, and remembers the star you picked for each target |
| Star summary card | Shows the star name and its type, RA / Dec, Mag (a smaller value is brighter) and the targets that contain the star. Catalog and measured values are labeled apart: a Catalog chip gives the type that the catalog lists, and a Spectrum chip gives the class measured from the star's own spectrum, with its likelihood when that was measured. Mag is the catalog magnitude. RA / Dec is the position that the app measured. A target name opens that target in Image Processing |
| Planetarium | On the summary card. Centers the [Planetarium](planetarium.md) on the star |

## Plots

| Control | Action |
| --- | --- |
| Spectrum panel | Plots flux against wavelength. The spectral lines that the library found are marked and labeled above the plot, with the same plain names as the Stellar Analysis panel. The wavelength axis spans what was measured. A star that has a type also gets up to two thin dashed lines. Each is a reference spectrum of a known star type, blurred to this spectrum's resolution and scaled to its brightness. The orange line, "Best match", is the reference the classifier found closest, such as "Best match F6V". The green line is the reference nearest the type that the catalog lists. It reads "Catalog type F8V" when the reference is of that type, and "Near catalog type K2II" when it is not. For a giant star, the line is then a main-sequence star (one that fuses hydrogen, like the Sun) of about the same temperature. Where the star's own line follows a dashed line, the spectrum looks like that type. A star with no type, and glowing gas, gets no dashed lines. The chart shows no hover readout |
| Brightness panel | Plots the brightness night by night at one time scale, with a gap between nights and the date under each. Brighter is up. The values are Gaia G magnitudes; where a night could not be matched to Gaia, each point is the change from that night's own median. Saturated points are left out |
| Time Series and Phase-Folded | Appear when a period is known. Phase-Folded overlays all cycles of the repeating change on one cycle |

A plot without data collapses to a one-line note.

## Stellar Analysis

| Control | Action |
| --- | --- |
| Star Classification | Short rows from the star's own spectrum. Probable type gives the class letter, from O (hottest) to M (coolest). Range gives the types that hold the true type about two times in three. Confidence is the chance that the class letter is right. It is left out when the type is doubtful: for a star with bright hydrogen lines, and for a type M whose spectrum clearly lacks the titanium oxide band. A star with bright hydrogen lines also has a question mark after its class, such as Be?, because the gas around the star changes the colors the class is read from. Catalog gives the type the catalog lists. A row appears only when it has a value. When no type was found, Probable type reads Not found. For a spectrum made of bright emission lines, such as a nebula, the section reads What kind of object, with one Object row, Glowing gas (nebula) |
| Emission Features | One row for each bright line that the spectrum shows, by element, with Found or Possible and the height of the line, such as Possible · 14%. Features, None found means that no tested bright line stood out from the noise. A Nebula light note names any line that the glowing gas beside the star also shows, because that line is not the star's own |
| Absorption Features | One row for each dark line that the spectrum shows, by element, with Found or Possible and the depth of the line, such as Found · 20%. Features, None found means that no tested dark line stood out from the noise |
| Brightness | Short rows on the light curve, shown after a search. Period gives the period of a regular rise and fall, and Dips gives how often the star dims, such as Every 2.50 d. Each row reads None found when its search found nothing, and Too few measurements when it could not run. A result that is likely but not certain is marked possible. When a period is found, Cycles observed gives how many cycles the light curve covers. When a dip is found, Dip depth gives how far the star dims, Dip length gives how long a dip lasts, and Dips seen counts the dips |
| Run period analysis | In the Brightness section. Searches the light curve for a regular rise and fall or a repeating dip. Appears only when the star has no result yet and enough measurements |

## Summary

- The Astronomy Manager shows the light curve and the spectrum of each identified star.
- The left column selects a star, and the center column shows its summary and plots.
- The right column holds the Stellar Analysis panel.

## Sections

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Planetarium](planetarium.md)
- [Stacking images tutorial](../../tutorials/stacking_images.md)
- [Stacking](../../pipelines/stacking.md)
