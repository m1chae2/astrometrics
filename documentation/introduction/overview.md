# Overview

Astrometrics turns the frames from a night at the telescope into results: a clean image of each object, the names and positions of the stars in it, how the brightness of those stars changes, and their spectra. It consists of a desktop app and two Python libraries. The app plans the night, controls the telescope and runs the processing. The libraries perform the same processing from Python scripts. This page explains how the data is organized by target, the pipelines, observing and the sections of the documentation.

## Organization by target

All data is organized by target. A target is one object in the sky, such as a galaxy or a star cluster. Each frame belongs to a target, and every result made from those frames is stored with that target:

- the frames, sorted by the equipment that took them
- the stacks, one for each camera, telescope and filter, each with its plate solution
- the asteroid candidates found in its frames

The stars found in a target's images are stored as stars, each linked to the targets whose fields contain it. A star holds its brightness measurements, its light curve and its spectrum. Each result records the frames and equipment it came from, so it can be traced to its source. [Stored data](stored_data.md) describes both objects.

## Pipelines

A pipeline is a fixed series of processing steps. Each pipeline reads the result of the one before it and adds a new result to the target or to its stars.

| Pipeline | Input | Result |
| --- | --- | --- |
| [Stacking](../pipelines/stacking.md) | The frames of a target | A stack, many frames combined into one cleaner image |
| [Astrometry](../pipelines/astrometry.md) | A stack | A plate solution, which gives the sky position of each pixel, and the names of the stars |
| [Photometry](../pipelines/photometry.md) | The stars of a plate-solved stack and its frames | A light curve for each star, and a list of stars that vary |
| [Spectroscopy](../pipelines/spectroscopy.md) | The stars of a stack taken through a grating | A spectrum and a spectral type for each star |
| [Asteroid detection](../pipelines/asteroid_detection.md) | The frames and the plate-solved stack | Moving objects, each matched to a known asteroid or marked unidentified |

Each pipeline measures the quality of its input and of its result, and marks a result that may be weak. [Quality checks](judging_quality.md) explains these marks.

## Observing

The app also covers the night itself. It selects targets that are well placed, builds an ordered list of exposures for the night, points and focuses the telescope, guides, and copies each new frame to its target. Frames from earlier nights or other software can be imported instead, so the pipelines also run without a telescope.

## Documentation sections

- **Astronomy basics** explains the concepts the pipelines rely on: calibration frames, sky coordinates, brightness and spectra.
- **Pipelines** describes the steps of each pipeline and the tools it uses.
- **Observatory** covers planning a night, controlling the equipment and reviewing the session.
- **Desktop user guide** describes installation, a first session and each view of the app.
- **Tutorials** lead through each pipeline on sample data, in the app and in Python notebooks.
- **Python libraries** shows how to call the pipelines from Python, with the full reference.

## Summary

- Data is organized by target, and each result is stored with its target or its stars.
- A pipeline is a fixed series of steps, and each one builds on the result of the one before.
- The app also plans and runs the night, and the pipelines work on imported frames as well.
- The documentation has six sections, from astronomy basics to the Python libraries.

## Related pages

- [Stored data](stored_data.md)
- [Quality checks](judging_quality.md)
- [First session](../Getting_Started.md)
- [Images and calibration](../basics/images_and_calibration.md)
- [Glossary](../Glossary.md)
