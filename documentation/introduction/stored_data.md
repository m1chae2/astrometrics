# Stored data

The app stores its results in two objects, the target and the star. Frames, stacks, plate solutions and the detections of a stack belong to a target, and light curves and spectra belong to a star. Frames and stacks are FITS files in the image library folder, and the library database holds the rest. This page explains the target, the star, the link between them, quality measurements and nights.

## Target

A target is one object in the sky, such as a galaxy or a star cluster. It is made by the user, and every image result is a property of it.

| Property | What it holds |
| --- | --- |
| Name and position | The name, the sky position, and whether the position was confirmed by a catalog. A target whose position is not known, such as a planet, has none. |
| Catalog | What the catalogs say about the object: its type, its length and width on the sky, and the direction it points. The width and the direction are used only to draw the object. They come from a different catalog than the length, so they can belong to a slightly different outline. An object with no known width or direction is drawn as a circle. |
| Total exposure | The exposure times of the frames added together. The app adds them up each time, so the total always fits the frames. |
| Frames | One record per frame: the file, the equipment setup (which names the telescope), the start time in UTC, the exposure, the filter, the camera and its settings, where the telescope pointed, and the frame's quality measurements. A frame you put back after it was set aside has a mark, so later stacks keep it. A value the file does not give stays empty. What was read from a frame's pixels to check it is kept too, so each frame is read once. It goes when you delete the frame. A frame that was set aside is not in this list. Its file stays in a folder of its own, with the reason. |
| Stacks | One record per equipment setup and filter: the stack file, the number of frames stacked, the quality of the stack and its detections (the stars found in it, with pixel position and flux). The plate solution is written into the header of the stack file. |
| Asteroid detection | The moving objects found in the frames, kept with the stack that was searched. |

## Star

A star is one point source that the app detected in a stack. A star exists only because it was detected, so a catalog star that no image shows has no record. The record keeps what the app measured apart from what a catalog says, and each part is labeled as one or the other.

| Property | Kind | What it holds |
| --- | --- | --- |
| Name and targets | Measured | The name, and the targets whose fields contain the star. |
| Sky position | Measured | Where the app found the star through the plate solution, with its error bar (1σ) and the date of the measurement. |
| Catalog | Catalog | What SIMBAD or Gaia says: the position and its date, other names, spectral type, object types, magnitude, B−V color, Gaia source number, dust reddening, and whether the catalogs list the star as variable, with the match quality. |
| Light curve | Measured | One point for each frame: time, flux, relative flux, instrumental magnitude, airmass, saturation flag, and the frame, night, setup and filter it came from. Each value has an error bar. |
| Photometry | Measured | What surrounds the light curve: the nights that were joined, crowding by neighbors, mean flux and notes. The offsets between setups stay empty until they are measured. |
| Variability | Measured | One result for each setup and filter: the scatter measures, the chance of noise, the false-discovery value, whether the brightness changes by more than the noise, and the period searches. |
| Spectra | Measured | One spectrum for each spectral stack: wavelengths, flux and error bar, the spectral type with its likely range and class probability (both measured from the spectrum), the lines tested, the calibration and the quality of the spectrum. The best spectrum is the one with the highest signal-to-noise ratio. |

A catalog value is never mixed into a measured one. A comparison between the two, such as the distance between the measured and the catalog position, is stored under the quality of the part. Every result records the job that made it.

The library data layout has a version, and the library refuses a database with an older one. The [Update section of the installation page](../Installation.md#move-the-library-to-the-new-layout) explains how to move a library to the new layout. The move saves a backup first and keeps the targets, frames, stacks, light curves and spectra. It deletes the quality measurements the app no longer makes, and old moving-object results that do not say which stack they came from. The backup keeps both. A result whose job is no longer known keeps an empty job.

## Link between targets and stars

Each star lists the targets whose fields contain it, and the library keeps one stored link for each star and target, so the stars of a target are found without reading any star record. A star seen in the fields of two targets is stored once and lists both targets.

:::{admonition} In Python
:class: python-call

- `star.target_ids` lists the targets of a star.
- {py:meth}`astrometrics.stars.query(target=target) <astrometricslib.StellarCatalog.query>` lists the stars of a target, from the stored links, so a star in two targets is found from both.
:::

In the desktop app, the star summary card in the Astronomy Manager shows the targets of the selected star.

## Quality measurements

Every pipeline stores what it measures as quality measurements. A measurement records what was measured and how well.

| Part | Meaning |
| --- | --- |
| Subject | The frame, stack or pipeline run that the value describes, with its target and observing night. |
| Metric | What was measured, such as star width or sky brightness, with its unit. |
| Value | The number, its uncertainty, and the number of samples behind it, such as the number of stars. |
| Status | Measured, assumed or not measured. An assumed value names where it came from. A value that was not measured is stored with no number and a reason. |
| Check result | For a quality check, whether it passed, failed or was not checked, and the limits used. |
| Action taken | For a processing decision, what the pipeline did, such as setting a frame aside. |
| Camera settings | The camera, telescope, filter, exposure, gain, offset and binning in use. |

A new run adds new measurements and never changes the earlier ones. The app shows the newest value for each subject and metric, and the earlier values remain for comparison.

## Nights

A night runs from noon to noon, so frames taken before and after midnight belong together. The pipelines compare a frame with the other frames of its night that have the same camera settings, because the sky, the focus and the pointing can differ from one night to the next.

What the guide logs and the frames say about the equipment on a finished night is stored too, in the database of the observatory library. See [Equipment performance](../observatory/planning_control_review.md#equipment-performance).

## Summary

- The target holds frames, stacks and plate solutions.
- The star holds its measured position, light curve, variability and spectra, and keeps the catalog values apart.
- A star is linked to the targets whose fields contain it and is stored once.
- Quality measurements are never changed, and a new run adds new values.

## Sections

- [Overview](overview.md)
- [Quality checks](judging_quality.md)
- [Stacking](../pipelines/stacking.md)
- [Astrometry](../pipelines/astrometry.md)
- [Glossary](../Glossary.md)
