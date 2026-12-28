# Overview

Astrometrics consists of a desktop app and two Python libraries. The app plans the night, controls the telescope and processes the frames. The libraries run the same processing from Python scripts. The processing turns the frames into results: a clean image of each object, the names and positions of its stars, how the brightness of those stars changes, and their spectra. This page explains how the data is organized by target, the pipelines, observatory control and planning, and the sections of the documentation.

:::{figure} ../_static/diagrams/overview.svg
:alt: The desktop app, scripts, the AI companion and the phone app talk to one backend. The backend owns the library and the telescope. The astrometrics library runs the five pipelines. The wayfinding library makes the schedule and sends it to Ekos, a program on the telescope computer, which takes the frames. The new frames and logs come back to the stored data.
:width: 100%

How the parts fit together: one backend owns the library and the telescope, every other program is its client, and the telescope computer carries out the schedule.
:::

## Organization by target

All data from the telescope is organized by target. A target is one object in the sky, such as a galaxy or a star cluster. Each frame belongs to a target, and every result made from those frames is stored with that target:

- the frames, sorted by the equipment that took them
- the stacks, one for each camera, telescope and filter, each with its plate solution
- the asteroid candidates found in its frames

The stars found in a target's images are stored as stars, each linked to the targets whose fields contain it. A star holds its measured position, its light curve, its variability results and its spectra, one for each spectral stack. What a catalog says about the star, such as its catalog magnitude and type, is kept apart and labeled as catalog values, so that a measured value is never taken for a catalog value. The [Stored data](stored_data.md) section describes both objects.

## Pipelines

A pipeline is a series of processing steps.

| Pipeline | Input | Result |
| --- | --- | --- |
| [Stacking](../pipelines/stacking.md) | The frames of a target | A stack, many frames combined into one cleaner image |
| [Astrometry](../pipelines/astrometry.md) | A stack | A plate solution, which gives the sky position of each pixel, and the measured position and name of each detected star |
| [Photometry](../pipelines/photometry.md) | The stars of a plate-solved stack and its frames | A light curve for each star, and variability results for each setup |
| [Spectroscopy](../pipelines/spectroscopy.md) | The stars of a stack taken through a grating | A spectrum, a spectral type and a table of tested lines for each star |
| [Asteroid detection](../pipelines/asteroid_detection.md) | The frames and the plate-solved stack | Moving objects, each matched to a known asteroid or marked unidentified |

Each pipeline measures the quality of its input and of its result, and marks a result that may be statistically weak. The [Quality checks](judging_quality.md) section explains these marks.

## Observatory control and planning

The app also covers observatory control and observation planning. It suggests targets that are well placed and builds a schedule for the night. Then it sends the schedule to Ekos, a program on the telescope computer. Ekos points and focuses the telescope, takes the frames and has the program PHD2 guide, which keeps the telescope on its target. So the telescope keeps working even if the connection to the app drops. The app shows the progress and copies each new frame to its target. [Monitoring, control and planning](../observatory/planning_control_review.md) explains this part.

## Documentation sections

- **Astronomy basics** explains the concepts the pipelines rely on: calibration frames, sky coordinates, brightness and spectra.
- **Pipelines** describes the steps of each pipeline and the tools it uses.
- **Observatory** covers monitoring and controlling the equipment, planning a night and measuring how the equipment did.
- **Desktop user guide** describes installation, a first session and each view of the app.
- **Tutorials** lead through each pipeline on sample data, in the app and in Python notebooks.
- **Python libraries** shows how to call the pipelines from Python, with the full reference.

## Summary

- Data is organized by target, and each result is stored with its target or its stars.
- A pipeline is a series of processing steps that turns its input into a new result.
- The app makes the schedule for the night, and the telescope computer carries it out.
- The documentation has six sections, from astronomy basics to the Python libraries.

## Sections

- [Stored data](stored_data.md)
- [Quality checks](judging_quality.md)
- [First session](../Getting_Started.md)
- [Images and calibration](../basics/images_and_calibration.md)
- [Glossary](../Glossary.md)
