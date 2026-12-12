# Overview

Astrometrics covers imaging from plan to finished image, with the measurements behind it. It consists of a desktop app and two Python libraries that perform the processing. The app can be used alone, or the libraries can be scripted.

It replaces separate programs for planning, camera and mount control, stacking and tracking. It also keeps every frame in one image library, sorted by target, so each image can be traced to its source frames.

## Workflow

1. **Plan.** Select a target, choose exposures and filters, and build the observing session, which is the ordered list of observation packages for one night.
2. **Capture.** Point the telescope, focus, guide and take frames. The app monitors the equipment and copies new frames into the image library.
3. **Process.** Calibrate, stack and measure the frames.
4. **Review.** Inspect the results and the course of the session, then plan the next one.

For example, with a 75 mm refractor, a mono camera, a filter wheel and a guide camera, an observing session is planned on a galaxy, frames are captured through a Luminance filter and the frames are stacked. The guiding record is then checked to decide whether to add more exposure time.

## Processing functions

- **Calibrate and check frames.** Removes sensor noise and flags bad frames. See [Stacking](../pipelines/stacking.md).
- **Stack.** Combines many frames into one image. See [Stacking](../pipelines/stacking.md).
- **Plate solve.** Finds where in the sky each image points. See [Astrometry](../pipelines/astrometry.md).
- **Measure star brightness.** Tracks star brightness over time. See [Photometry](../pipelines/photometry.md).
- **Record spectra.** With a grating such as the Star Analyzer 200, measures the colors of a star's light. See [Spectroscopy](../pipelines/spectroscopy.md).
- **Find asteroids.** Detects point sources that move against the fixed stars. See [Asteroid detection](../pipelines/asteroid_detection.md).

The app checks the quality of every step and shows a warning when a result may be weak. See [Quality checks](judging_quality.md).

## Views

The mode button in the status header switches views. The [Window and views](../user_interface/manual/window.md) page lists all of them.

- The [Observation Manager](../user_interface/manual/observation_manager.md) stores observation packages and tracks the observing session.
- The [Planetarium](../user_interface/manual/planetarium.md) shows the sky from the observing site and sends the telescope to objects.
- The [Observatory Manager](../user_interface/manual/observatory_manager.md) sets up and monitors the equipment.
- [Image Processing](../user_interface/manual/image_processing.md) checks frames, stacks them and runs star analysis.
- The [Image Viewer](../user_interface/manual/image_viewer.md) displays the finished image of a target.
- The [Astronomy Manager](../user_interface/manual/astronomy_manager.md) shows the brightness history and spectrum of each star.
- The [Command Console](../user_interface/manual/command_console.md) runs Python commands and scripts.

The Observation Manager, Planetarium and Observatory Manager serve planning and capture. Image Processing, Image Viewer and Astronomy Manager serve processing and review.

## Operation without a telescope

Existing frames can be imported into the image library and processed without a telescope. The app can also run a simulated telescope, so that every step runs without physical equipment. The simulation requires INDI, an open standard that lets software control astronomy equipment, and is not available on Windows. See [First session](../Getting_Started.md) and [Installation](../Installation.md).

## Related pages

- [First session](../Getting_Started.md)
- [Window and views](../user_interface/manual/window.md)
- [Images and calibration](../basics/images_and_calibration.md)
- [Stacking](../pipelines/stacking.md)
- [Stored data](stored_data.md)
- [Glossary](../Glossary.md)
