# Overview

Astrometrics covers an imaging night from plan to finished picture, with the measurements behind it. It consists of a desktop app and two Python libraries that perform the processing. The app can be used alone, or the libraries can be scripted.

It replaces separate programs for planning, camera and mount control, stacking and tracking. It also keeps every frame in one library, sorted by target, so each picture can be traced to its source frames.

## Nightly workflow

1. **Plan.** Select a target, choose exposures and filters, and build the list for the night.
2. **Capture.** Point the telescope, focus, guide and take frames. The app monitors the equipment and copies new frames into the library.
3. **Process.** Calibrate, stack and measure the frames.
4. **Review.** Inspect the result and the course of the night, then plan the next night.

Example: with a 75 mm refractor, a mono camera, a filter wheel and a guide camera, a night is planned on a galaxy, frames are captured through a Luminance filter and the frames are stacked. The guiding record is then checked to decide whether to add more exposure time.

## Processing functions

- **Calibrate and check frames.** Removes sensor noise and flags bad frames. See [stacking](../pipelines/stacking.md).
- **Stack.** Combines many frames into one image. See [stacking](../pipelines/stacking.md).
- **Plate solve.** Finds where in the sky each image points. See [plate solving](../pipelines/astrometry.md).
- **Measure star brightness.** Tracks star brightness over time. See [photometry](../pipelines/photometry.md).
- **Spectroscopy.** With a grating such as the Star Analyzer 200, measures the colors of a star's light. See [spectroscopy](../pipelines/spectroscopy.md).
- **Find asteroids.** Detects dots that move against the fixed stars. See [asteroid detection](../pipelines/asteroid_detection.md).

The app checks the quality of every step and shows a warning when a result may be weak. See [quality checks](judging_quality.md).

## Views

The mode button in the status header switches views. The [window page](../user_interface/manual/window.md) lists all of them.

- The [Observation Manager](../user_interface/manual/observation_manager.md) keeps a library of plans and tracks the session for the night.
- The [Planetarium](../user_interface/manual/planetarium.md) shows the sky from the observing site and sends the telescope to objects.
- The [Observatory Manager](../user_interface/manual/observatory_manager.md) sets up and monitors the equipment.
- The [Image Processing](../user_interface/manual/image_processing.md) view checks frames, stacks them and runs star analysis.
- The [Image Viewer](../user_interface/manual/image_viewer.md) displays the finished image of a target.
- The [Astronomy Manager](../user_interface/manual/astronomy_manager.md) shows the brightness history and spectrum of each star.
- The [Command Console](../user_interface/manual/command_console.md) runs Python commands and scripts.

The Observation Manager, Planetarium and Observatory Manager serve planning and capture. Image Processing, Image Viewer and Astronomy Manager serve processing and review.

## Operation without a telescope

Existing frames can be imported into the library and processed without a telescope. The app can also run a simulated telescope, which allows the whole loop to run without physical equipment. Simulation requires INDI and is not available on Windows. See [First session](../Getting_Started.md) and [Installation](../Installation.md).

## Related pages

- [First session](../Getting_Started.md)
- [Window and views](../user_interface/manual/window.md)
- [Images and calibration](../basics/images_and_calibration.md)
- [Stacking](../pipelines/stacking.md)
