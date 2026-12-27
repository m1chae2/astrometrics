# First session

This page covers a first session with the Astrometrics desktop app and assumes [Installation](Installation.md) is complete. This page explains how to start the app, its window layout, how to select a target, how to add a target and how to import frames.

A *frame* is one camera exposure saved as a file, usually in FITS format (the standard file type for astronomy images). A *target* is one sky object, such as the Orion Nebula, together with its frames.

## Starting the app

1. Open a terminal in the `astrometrics` folder.
2. Run `./astrometrics.sh start`.
3. Wait for the splash screen to close.

The main window opens on the last view used. On a first run, this is the Image Viewer. `./astrometrics.sh stop` closes the app.

## Window layout

The status header holds the Open settings button, the name of the current view and the mount status. Click the view name to open the list of six views. [Window and views](user_interface/manual/window.md) describes the layout.

## Target selection

1. Open the view list and choose Image Viewer.
2. Narrow the Targets list on the left with the filter box above it.
3. Click a target. Its latest image appears in the center, and the Information panel on the right shows its details.

When the Targets list reads No targets in the catalog, the library has no frames. The next two sections add targets and frames.

## Adding a target

1. Choose Observation Manager from the view list.
2. Click Add Target in the Observations panel.
3. Type a name, such as `M42`. Pick the target from the list, or choose the entry marked New to look it up and add it.
4. If the name cannot be found, enter the target's right ascension (RA) and declination (Dec), its sky coordinates, which the [glossary](Glossary.md) defines. Then click Add Target.

The [Observation Manager](user_interface/manual/observation_manager.md#1-plan-the-targets) page describes the next steps.

## Importing frames

The app downloads frames from the telescope computer into the library. When Ekos runs the camera on the telescope computer, each new frame of a target downloads by itself when its exposure ends, while the app is open. Dark, bias and flat frames do not. To download frames by hand:

1. Choose Observatory Manager and click Download Frames in the Calibration Library.
2. In the Download Frames dialog, enter the name of the target. Keep the name Calibration for dark, bias and flat frames.
3. Select the files and click Start Download.

The [Download Frames dialog](user_interface/manual/window.md#download-frames-dialog) describes its controls.

Once the frames are imported, continue with [Stacking images](tutorials/stacking_images.md).

## Summary

- `./astrometrics.sh start` starts the app and `./astrometrics.sh stop` closes it.
- The status header holds the settings button, the view list and the mount status.
- A target is added in the Observation Manager by its name, or with coordinates when the name is not known.
- Frames download from the telescope computer into the library, automatically or by hand.

## Sections

- [Window and views](user_interface/manual/window.md)
- [Stacking images](tutorials/stacking_images.md)
- [Monitoring, control and planning](observatory/planning_control_review.md)
- [Using the libraries](api/using_the_libraries.md)
