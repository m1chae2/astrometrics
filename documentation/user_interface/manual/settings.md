# Settings

The Open settings button in the status header opens the System Configuration dialog. This page describes the layout of the dialog and its General, Observatory, Equipment, Processing and Advanced tabs.

## Layout

The dialog has five tabs on the left: General, Observatory, Equipment, Processing and Advanced. The selected tab shows its settings on the right. Revert reloads the saved values. Save writes the changes and closes the dialog. The close button or a click outside the dialog leaves without saving.

## General tab

| Control | Action |
| --- | --- |
| Enable Secondary Window | Opens a second window |
| Secondary Window Display | The view shown in the second window |
| Displays check boxes | One box for each view. A cleared box hides that view from the mode menu |
| Library Path | The folder of the image library, which holds the raw and calibration frames. Use a folder on the local disk |
| Reindex Library | Scans all local folders of lights, darks, flats and biases, and updates the index files |
| Keep Log Lines (days) | Retention of info and debug log lines. 0 keeps them indefinitely |
| Keep Warnings and Errors (days) | Retention of warning and error log lines. 0 keeps them indefinitely |

## Observatory tab

| Control | Action |
| --- | --- |
| Observatory source | Real or Simulated. Simulated runs the app on a temporary copy of the library with a simulated telescope. A SIMULATOR chip then shows in the status header. Choosing Real deletes the temporary copy. The simulator does not run on Windows |
| Mount Hostname | The computer name or address where the INDI server runs, as [Planning, control and night review](../../observatory/planning_control_review.md#equipment-connection) describes |
| INDI Port | The port of the INDI server |
| Remote Pictures Path | The folder on the telescope computer that holds captured frames |
| Minimum Altitude (deg) and Maximum Altitude (deg) | Altitude limits for observing |
| Available Filters | Filter names separated by commas. They should match the filters in the wheel |
| Allow Telescope Commands (Disable Safe Mode) | Permits the app to command the telescope. Safe Mode is on while the box is cleared. See [Telescope command permission](../../observatory/planning_control_review.md#telescope-command-permission). The change takes effect when the box is ticked, without Save. A message lists any part that is not yet eligible |

## Equipment tab

Each list has an Add box and a Remove button for every entry.

| List | Fields |
| --- | --- |
| Optics | Focal Length (mm), Focal Ratio |
| Setups | Camera, Optic |
| Cameras | Name, Name Aliases, Record Name, Pixel Size (μm), Sensor Width (px), Sensor Height (px), Grating Distance (mm), Sensor Min Wavelength (nm), Sensor Max Wavelength (nm), Default ISO |

Each camera also shows read-only Calibration Data from calibration runs: Clip Ceiling, Saturation Threshold and Photometric Linearity Limit, in ADU. ADU is the unit of a pixel's raw value.

## Processing tab

| Control | Action |
| --- | --- |
| astrometry.net API Key | Key for the online plate solver. Plate solving requires it or a separately installed local solver. Only an image with no position in its header uses the online solver |
| Siril Executable | The Siril command: `siril-cli` for an Ubuntu install, or `flatpak run --command=siril-cli org.siril.Siril` for a Flathub install. Stacking needs the `-cli` command, because the plain `siril` command opens the graphical program |

## Advanced tab

These settings are rarely changed.

| Control | Action |
| --- | --- |
| Index Path | Folder of the star index files that a local plate solver reads. Leave blank when the online solver is used |
| Autoindex | Lets the local solver choose its index files by itself |
| CPU Limit (seconds) | Time limit for the local solver |
| Stack Weight | Blank unless Siril came from Flathub. On a Flathub install, a weighting option makes sharper frames count more in a stack |
| Workers per Job | Maximum processes for one job. A number, or auto |
| Max Concurrent Jobs | Maximum number of heavy jobs at once |
| Worker Niceness | How much worker processes yield to other programs. A higher value leaves more computer time for them |

## Summary

- The System Configuration dialog has five tabs.
- Save writes the changes and closes the dialog, and Revert reloads the saved values.
- Closing the dialog without Save discards the changes.
- The Advanced tab holds settings that are rarely changed.

## Related pages

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Observatory Manager](observatory_manager.md)
- [First session](../../Getting_Started.md)
