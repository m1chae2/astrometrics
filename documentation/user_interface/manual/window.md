# Window and views

The Astrometrics desktop app has one window with six views. This manual describes the controls of each view, with names spelled as the app shows them. For a walkthrough, see the [stacking tutorial](../../tutorials/stacking_images.md). This page describes the layout of the window, the six views, the title bar, the status header, the tray menu, the target list and the FITS Header and Download Frames dialogs.

## Layout

The window has an optional title bar at the top, the status header below it and the active view in the rest of the window. Dialogs open over the view. A tray menu in the system tray repeats the main actions.

## Views

The app has six views. The mode button in the status header switches between them. Ctrl+1 to Ctrl+6 (Cmd on a Mac) open the enabled views in the order of its menu, and Ctrl+Tab goes back to the view shown before; neither works while a dialog is open.

| View | Function |
| --- | --- |
| [Image Viewer](image_viewer.md) | Shows the finished image of a target; edits its catalog ID and common name |
| [Image Processing](image_processing.md) | Checks frames, stacks them and runs star analysis |
| [Astronomy Manager](astronomy_manager.md) | Shows the light curve and spectrum of each star |
| [Planetarium](planetarium.md) | Shows the sky, finds objects and slews the telescope to them |
| [Observatory Manager](observatory_manager.md) | Configures the mount, safety limits and calibration library; shows guiding |
| [Observation Manager](observation_manager.md) | Lists the observations; plans the night and shows its progress |

## Title bar

The title bar has the Minimize window, Maximize window (or Restore window) and Close window buttons. It appears only when the window uses the app's own frame.

## Status header

The status header is visible in every view. It switches views and shows the mount state. The left half holds the Open settings button, the mode button and, with the simulated observatory, a SIMULATOR chip. The right half holds the status dot and the telemetry readouts. Outside the Observatory Manager, a click anywhere on the right half opens the Observatory Manager.

| Control | Action |
| --- | --- |
| Open settings button (three lines, left side) | Opens the [Settings dialog](settings.md) |
| Mode button | Shows the name of the current view. Click it to open a menu of the enabled views |
| Open in new window button next to each view in the menu | Opens that view in a new window |
| Status dot and status text | The dot, at the left end of the right half, shows the mount connection. Green means connected and red means not connected. The text reads, for example, Tracking, Not Tracking or Parked, and Not connected while the mount is not connected. A mount that says it is parked but stands away from its park position reads Parked elsewhere. After a night that ended well it reads Finished, with a gray dot |
| TARGET | Name of the target the mount points at, when one is known. It comes from the program taking the pictures or from where the mount points, and is left out otherwise. In the Observatory Manager, a click opens the target in Image Processing |
| CAM | Camera state, such as Idle or an exposure countdown, and the camera temperature |
| GUIDE | The guiding error, as the root mean square (typical size) in arcseconds. It covers the recent readings of the present guiding run. It turns yellow above one pixel of the main camera on the sky. It reads Calibrating, Settling (after guiding starts or a dither) or Lost in place of the number, and — when the mount is not guiding. Readings taken while settling do not count in the error |
| RA and DEC | Right ascension and declination, the sky's longitude and latitude: where the mount points on the sky |
| ALT and AZ | Altitude and azimuth: the same point as height above the horizon and compass direction |
| Thermometer and drop readouts | Outside temperature and relative humidity |

## Guiding alert

The app warns when pictures are being taken but the guiding that ran before has stopped. This happens when the guide star is lost during a picture, when guiding does not come back after the telescope moves to another target, or when the guide star fails to settle twice in a row. The warning reads "Guiding lost. Check the guide star and the guider." It comes after about a minute of pictures without guiding, in every view. When you are away from the app, a desktop notification is also sent.

Guiding can also run and still spoil the pictures, for example with a calibration made on the other side of the mount. When the guiding error stays far above what your equipment can take for about a minute, the warning reads "Guiding is far off, and the pictures are trailing. Calibrate the guider again."

A mount axis can stand still while the mount says it tracks. The warning then reads "RA has stopped tracking" or "DEC has stopped tracking". It takes the place of the guiding warnings and ends when the guide star follows again. RA is told when the star slides away at the speed of the sky, except close to the celestial pole. DEC is told when corrections one way have no effect.

Three other warnings come the same way, without a sound. "Stopped tracking" means that the mount no longer follows the sky in the middle of a session: for about half a minute it has said that tracking is off or that it is parked. It is not shown for a slew, a park, darks or a wait for a set time, or when another warning already tells of the stop. "Mount is not at its park position" means that the mount says parked and stands elsewhere. "Telescope clock is 4 days 1 hour behind" (or ahead) means that the clock of the telescope computer is wrong.

Each loss is told once. The alert ends when guiding runs again, when the mount parks, or after 10 minutes with no picture. Pictures taken with the mount parked, such as dark frames, raise no warning. The backend, the program behind the desktop app, watches for this, so it sends the same alert to a paired phone.

Right after the backend starts, it cannot tell whether there is an alert until it has read the telescope. Until then the desktop app and the phone change nothing. A restart of the backend ends a raised warning, and guiding must be seen running again before a new loss is told.

## Tray menu

The Astrometrics icon in the system tray opens a menu with the mount status and four kinds of item: view names that switch the main window, Park, Open App and Quit. The menu lists six views, with the Observatory Manager as Observatory and the Observation Manager as Observation Mgr. Park sends the park command to the mount. When the command fails, an error message states that the mount must be parked by hand.

## Target list

The Image Viewer and Image Processing each have a target list on the left. The [Observatory Manager](observatory_manager.md) picks a target from a menu on its Mount tab. The three views share one selected target, and the selection is restored at the next start.

| Control | Action |
| --- | --- |
| Search box | Filters the list by name or ID |
| By catalog tab in Filter Targets | Lists the catalog choices: All Targets, Messier Catalog, NGC IC Catalog, Stars, Planets and No Image |
| By camera tab in Filter Targets | Lists the configured cameras, plus All Cameras, each with a number at its right: the targets that camera imaged (in the Planetarium, the targets the list would show with that camera). The catalog and camera choices work together |
| A to Z and Newest | Sorts the list by name or by the most recently imaged |
| List rows | Click a row to select the target |

## FITS Header dialog

The Header Info buttons in Image Processing open this dialog. It lists the header of the chosen file. The table has the columns Keyword, Value and Comment. The Filter... box narrows the rows.

## Download Frames dialog

The Download Frames button in the Calibration Library of the [Observatory Manager](observatory_manager.md) opens this dialog. It copies frames from the telescope's storage to the image library.

| Item | Function |
| --- | --- |
| Target Name | The target the frames belong to. The dialog opens on the name Calibration, which is for dark, bias and flat frames |
| File Selection | One check box per file. Select All and Deselect All change every box. Refresh reads the file list again |
| Start Download | Starts the copy |

## Summary

- The window has an optional title bar, the status header and the active view.
- The mode button in the status header switches between the six views.
- The Image Viewer, Image Processing and Observatory Manager share one selected target.
- Two dialogs show a FITS header and copy frames from the telescope.

## Sections

- [Image Viewer](image_viewer.md)
- [Settings](settings.md)
- [First session](../../Getting_Started.md)
- [Glossary](../../Glossary.md)
