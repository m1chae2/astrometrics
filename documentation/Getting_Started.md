# First session

This page describes a first session with the Astrometrics desktop app: starting the app, the main views, opening a target and stacking its frames. It assumes [Installation](Installation.md) is complete. 

A *frame* is one camera exposure saved as a file, usually in FITS format (the standard file type for astronomy images). A *target* is one sky object, such as the Orion Nebula, together with its frames. A *stack* is one image made by combining many frames, which lowers the noise.

## Starting the app

1. Open a terminal in the `astrometrics` folder.
2. Run `./astrometrics.sh start`.
3. Wait for the splash screen to close.

The main window opens on the last view used. On a first run, this is the Image Viewer. `./astrometrics.sh stop` closes the app.

## Window layout

The top bar is visible in every view. It holds the menu icon (three lines), which opens the settings panel, and the name of the current view. Click the name to open the list of views. It also shows the telescope mount state with a status dot, which is green when a mount is connected and red when it is not.

The view list holds seven views. Settings can turn individual views off.

| View | Function |
| --- | --- |
| Image Viewer | Shows the latest image of a target and its details. |
| Image Processing | Checks the frames of a target, stacks them and analyzes the result. |
| Command Console | Runs Python commands and scripts inside the app. |
| Astronomy Manager | Measures star brightness over time and works with star spectra. |
| Planetarium | Shows an interactive sky map. |
| Observatory Manager | Sets up the equipment and shows the mount, guiding and calibration frames. |
| Observation Manager | Keeps observation packages for targets and plans the session. |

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

## Stacking

Stacking aligns the frames and combines them into one image.

1. In Image Processing, click a target that has frames.
2. In the Image Controls panel on the right, click Stack Frames.
3. The panel above shows progress. The state reads "Processing Active" while the job runs and "Processing Successful" when it ends. Click Cancel to stop the job.
4. The Data tab lists the stacked image. The FITS Viewer in the center displays it.

The button reads "Stacking requires matching cameras" when the frames come from more than one camera, and "Pick one optic to stack" when they come from more than one telescope or lens. Stacking runs Siril, so the Siril settings must be correct. See [Installation](Installation.md#configure-the-app).

## Related pages

- [Window and views](user_interface/manual/window.md)
- [Stacking images](tutorials/stacking_images.md)
- [Observatory control guide](user_interface/user_guides/Observatory_Control_and_Automation_Guide.md)
- [Public API](api/public_api.md)
