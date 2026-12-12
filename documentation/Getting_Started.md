# First session

This page describes a first session with the Astrometrics desktop app: starting the app, opening a target and importing its frames. It assumes [Installation](Installation.md) is complete.

A *frame* is one camera exposure saved as a file, usually in FITS format (the standard file type for astronomy images). A *target* is one sky object, such as the Orion Nebula, together with its frames.

## Starting the app

1. Open a terminal in the `astrometrics` folder.
2. Run `./astrometrics.sh start`.
3. Wait for the splash screen to close.

The main window opens on the last view used. On a first run, this is the Image Viewer. `./astrometrics.sh stop` closes the app.

## Window layout

The top bar holds the menu icon, the name of the current view and the mount status. Click the view name to open the list of seven views. See [Window and views](user_interface/manual/window.md) for the full layout.

## Target selection

1. Open the view list and choose Image Viewer.
2. Narrow the Targets list on the left with the filter box above it.
3. Click a target. Its latest image appears in the center, and the Information panel on the right shows its details.

When the Targets list reads "No targets in the catalog", the library has no frames. The next two sections add targets and frames.

### Adding a target

1. Choose Observation Manager from the view list.
2. Click Add Target in the Observation Packages panel.
3. In the "Add New Target" window, enter a Target Name, such as `M42`. The RA and DEC boxes are optional.
4. Click Add Target.

### Importing frames

The app downloads frames from the telescope computer into the library. When auto-download is on, new frames download after each exposure. For a manual download:

1. Choose Observatory Manager and click the target in the Target List.
2. Click Download Frames at the bottom left. The "Ingest From Telescope" window opens.
3. Check the Target Name and Telescope boxes, then select the files.
4. Click Start Ingestion and wait for completion.

Once the frames are imported, continue with [Stacking images](tutorials/stacking_images.md).

## Related pages

- [Window and views](user_interface/manual/window.md)
- [Stacking images](tutorials/stacking_images.md)
- [Observatory control guide](user_interface/user_guides/Observatory_Control_and_Automation_Guide.md)
- [Using the libraries](api/using_the_libraries.md)
