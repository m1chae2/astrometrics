# Window and views

The Astrometrics desktop app has one window with seven views. This manual describes the controls of each view, with names spelled as the app shows them. For a walkthrough, see the [stacking tutorial](../../tutorials/stacking_images.md). This page describes the layout of the window, the seven views, the title bar, the status header, the tray menu, the target list and the Add New Target, FITS Header and Ingest From Telescope dialogs.

## Layout

The window has an optional title bar at the top, the status header below it and the active view in the rest of the window. Dialogs open over the view. A tray menu in the system tray repeats the main actions.

## Views

The app has seven views. The mode button in the status header switches between them.

| View | Function |
| --- | --- |
| [Image Viewer](image_viewer.md) | Shows the finished image of a target; edits its catalog ID and common name |
| [Image Processing](image_processing.md) | Checks frames, stacks them and runs star analysis |
| [Command Console](command_console.md) | Runs Python commands and scripts; shows the documentation |
| [Astronomy Manager](astronomy_manager.md) | Shows the light curve and spectrum of each star |
| [Planetarium](planetarium.md) | Shows the sky, finds objects and slews the telescope to them |
| [Observatory Manager](observatory_manager.md) | Configures the mount, camera profiles, safety limits and calibration library; shows guiding |
| [Observation Manager](observation_manager.md) | Holds the library of observation packages; plans the session and shows its progress |

## Title bar

The title bar has the Minimize window, Maximize window (or Restore window) and Close window buttons. It appears only when the window uses the app's own frame.

## Status header

The status header is visible in every view. It switches views and shows the mount state. The left half holds the Open settings button, the mode button and, with the simulated observatory, a SIMULATOR chip. The right half holds the status dot and the telemetry readouts. Outside the Observatory Manager, a click anywhere on the right half opens the Observatory Manager.

| Control | Action |
| --- | --- |
| Open settings button (three lines, left side) | Opens the [Settings dialog](settings.md) |
| Mode button | Shows the name of the current view. Click it to open a menu of the enabled views |
| Open in new window button next to each view in the menu | Opens that view in a new window |
| Status dot and status text | The dot, at the left end of the right half, shows the mount connection. Green means connected and red means not connected. The text reads, for example, Tracking, Not Tracking or Parked |
| TARGET | Name of the target the mount points at, when the mount reports one. In the Observatory Manager, a click opens the target in Image Processing |
| CAM | Camera state, such as Idle or an exposure countdown, and the camera temperature |
| GUIDE | The guiding error, as the root mean square (typical size) in arcseconds. Hovering shows the RA and Dec parts. It reads — when the mount is not guiding |
| RA and DEC | Right ascension and declination, the sky's longitude and latitude: where the mount points on the sky |
| ALT and AZ | Altitude and azimuth: the same point as height above the horizon and compass direction |
| Thermometer and drop readouts | Outside temperature and relative humidity |

## Tray menu

The Astrometrics icon in the system tray opens a menu with the mount status and four kinds of item: view names that switch the main window, Park, Open App and Quit. The menu lists six views, with the Observatory Manager as Observatory and the Observation Manager as Observation Mgr. The Command Console is not in the menu. Park sends the park command to the mount. When the command fails, an error message states that the mount must be parked by hand.

## Target list

The Image Viewer, Image Processing and Observatory Manager each have a target list on the left. The three views share one selected target, and the selection is restored at the next start.

| Control | Action |
| --- | --- |
| Search box | Filters the list by name or ID |
| By catalog tab in Filter Targets | Lists the catalog choices: All Targets, Messier Catalog, NGC IC Catalog, Stars, Planets and No Image |
| By camera tab in Filter Targets | Lists the configured cameras with the number of targets each one imaged, plus All Cameras. The catalog and camera choices work together |
| A to Z and Newest | Sorts the list by name or by the most recently imaged |
| List rows | Click a row to select the target |

In the Observatory Manager, the list and the filters are tabs of one Targets panel.

## Add New Target dialog

The Observatory Manager and the Observation Manager open this dialog from their Add Target buttons.

| Control | Action |
| --- | --- |
| Target Name | Required. For example M42 |
| RA (Optional) | Right ascension, for example 05h 35m 17s |
| DEC (Optional) | Declination, for example -05d 23m 28s |

## FITS Header dialog

The Header Info buttons in Image Processing open this dialog. It lists the header of the chosen file. The table has the columns Keyword, Value and Comment. The Filter... box narrows the rows.

## Ingest From Telescope dialog

The Download Frames button and the Ingest frames button of the Calibration Library, both in the [Observatory Manager](observatory_manager.md), open this dialog. It copies frames from the telescope's storage to the image library.

| Item | Function |
| --- | --- |
| Target Name | The target the frames belong to. The name Calibration is for dark, bias and flat frames |
| File Selection | One check box per file. Select All and Deselect All change every box. Refresh reads the file list again |
| Start Ingestion | Starts the copy |

## Summary

- The window has an optional title bar, the status header and the active view.
- The mode button in the status header switches between the seven views.
- The Image Viewer, Image Processing and Observatory Manager share one target list and one selected target.
- Three dialogs add a target, show a FITS header and copy frames from the telescope.

## Sections

- [Image Viewer](image_viewer.md)
- [Settings](settings.md)
- [First session](../../Getting_Started.md)
- [Glossary](../../Glossary.md)
