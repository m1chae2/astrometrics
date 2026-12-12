# First session

*Version 2.0 · 2026-10-15 · Status: current*

This page describes a first session with the Astrometrics desktop app: starting the app, the main views, opening a target and stacking its frames. It assumes [Installation](Installation.md) is complete. A telescope is not required when frames exist on disk.

A *frame* is one camera exposure saved as a file, usually in FITS format (the standard file type for astronomy images). A *target* is one sky object, such as the Orion Nebula, together with its frames. A *stack* is one image made by combining many frames, which lowers the noise.

## 1. Starting the app

1. Open a terminal in the `astrometrics` folder.
2. Run the start command.

   ```bash
   ./astrometrics.sh start
   ```

3. Wait for the splash screen to close. The splash screen stays open while the backend, the Python program that performs the processing, loads its star catalog.

The main window opens on the last view used. On a first run, this is the Image Viewer. `./astrometrics.sh stop` closes the app.

## 2. Window layout

The top bar is visible in every view. From left to right, it holds these items.

| Item | Function |
| --- | --- |
| Menu icon (three lines) | Opens the settings panel. The tooltip reads "Open settings". |
| View name | Shows the current view. Click it to open the list of views. |
| Status dot and state | Shows the telescope mount. The dot is green when a mount is connected and red when it is not. The text beside it reads, for example, `Tracking` or `Parked`. |
| RA, DEC, ALT and AZ | Show where the telescope points. RA and DEC are sky coordinates. ALT and AZ are the height above the horizon and the compass direction. |
| Temperature and humidity | Show the air temperature in °C and the relative humidity in %. |

A narrow window hides some of these readings.

The view list holds seven views. A small button next to each name opens that view in a new window. Settings can turn individual views off.

| View | Function |
| --- | --- |
| Image Viewer | Shows the latest image of a target and its details. |
| Image Processing | Checks the frames of a target, stacks them and analyzes the result. |
| Command Console | Runs Python commands and scripts inside the app. |
| Astronomy Manager | Measures star brightness over time and works with star spectra. |
| Planetarium | Shows an interactive sky map. |
| Observatory Manager | Sets up the equipment and shows the mount, guiding and calibration frames. |
| Observation Manager | Keeps observation packages for targets and plans the session. |

## 3. Target selection

1. Open the view list and choose Image Viewer.
2. Narrow the Targets list on the left with the filter box above it.
3. Click a target. Its latest image appears in the center, and the Information panel on the right shows its details.

When the Targets list reads "No targets in the catalog", the library has no frames. Sections 3.1 and 3.2 add targets and frames.

### 3.1. Adding a target

1. Choose Observation Manager from the view list.
2. Click Add Target in the Observation Packages panel.
3. In the "Add New Target" window, enter a Target Name, such as `M42`. The RA and DEC boxes are optional.
4. Click Add Target.

The Observatory Manager also has an Add Target button.

### 3.2. Importing frames

The app downloads frames from the telescope computer into the library. When auto-download is on, new frames download after each exposure. Manual download:

1. Choose Observatory Manager and click the target in the Target List.
2. Click Download Frames, next to Add Target and Slew to Target at the bottom left. The "Ingest From Telescope" window opens.
3. Check the Target Name and Telescope boxes, then select the files.
4. Click Start Ingestion and wait for completion.

## 4. Stacking

Stacking aligns the frames and combines them into one image. It is usually the first processing step.

1. In Image Processing, click a target that has frames.
2. The FITS Viewer in the center shows the selected frame, and the File Browser lists the frames of the target.
3. In the Image Controls panel on the right, click Stack Frames.
4. The panel above shows progress. Its Analysis tab shows the log. The state reads "Processing Active" while the job runs and "Processing Successful" when it ends. Click Cancel to stop the job.
5. The Data tab lists the stacked image. The FITS Viewer displays it.

The Stack Frames button does not appear when the target has no frames. It reads "Stacking requires matching cameras" when the frames come from more than one camera, and "Pick one optic to stack" when they come from more than one telescope or lens. Stacking runs Siril, so the Siril settings in the configuration must be correct. See [Installation](Installation.md#configure-the-app).

The Analyze Target button in the same panel runs the analysis step on the stack. The image processing tutorial describes it.

## Related pages

- [User manual](user_interface/user_guides/User_Manual.md)
- [Image processing tutorial](user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [Observatory control guide](user_interface/user_guides/Observatory_Control_and_Automation_Guide.md)
- [Library quick start](how_to/library_quick_start.md)
