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
| Create key | Makes a phone key. Shown when there is no key |
| New key | Makes a new phone key. The old key stops working |
| Remove key | Deletes the phone key. No phone can connect until a new key is made |

### Phone

A phone with the phone key can see the telescope status and the running jobs. The status includes where the mount points, the guiding error and the outside weather. The phone also shows a warning when the mount stops tracking, or the telescope is lost, although nobody asked. A program other than the app, such as Ekos, can turn tracking off without the app knowing why, so that also gives a warning. The key only lets the phone watch. Once a key exists, this part shows a QR code. Scan it with the phone app, and nothing has to be typed. The host name, the address, the port and the key are listed below the code, to type in by hand instead. The code holds the key, so show it only to people who may watch. The key takes effect at once, without Save.

The phone also works with the simulated telescope. The phone works only on the home network. The app refuses a connection from anywhere else. No special way of starting the app is needed: while a key exists, the app keeps one extra port open, 5001, for the phone alone. If another program uses the port, this part says so. A firewall on the computer may have to allow connections to it. The key travels over the network without encryption, so use it only on a network you trust.

The phone app can also control the telescope. While the telescope is connected, the app tells the phone where its INDI server is (the program that runs the telescope equipment), and the phone connects to that server itself. The computer and the phone then both talk to it. The key does not protect this connection: an INDI server has no password, so any device on the network can reach it.

The simulated telescope uses INDI port 7630, or another free port if a program already uses 7630. A firewall on the computer must allow connections to port 7630 as well as to 5001.

```{warning}
If the phone drops off the network while you hold a move button, the telescope may keep moving. This happens when the telescope's driver (the program that talks to the mount) has no time limit of its own. Stop it from the computer or at the mount.
```

## Observatory tab

| Control | Action |
| --- | --- |
| Observatory source | Real or Simulated. Simulated runs the app on a temporary copy of the library with a simulated telescope. A SIMULATOR chip then shows in the status header. Choosing Real deletes the temporary copy. The simulator does not run on Windows |
| Mount Hostname | The computer name or address where the INDI server runs, as [Monitoring, control and planning](../../observatory/planning_control_review.md#equipment-connection) describes |
| INDI Port | The port of the INDI server |
| Remote Pictures Path | The folder on the telescope computer that holds captured frames |
| Minimum Altitude (deg) and Maximum Altitude (deg) | Altitude limits for observing |
| Available Filters | Filter names separated by commas. They should match the filters in the wheel |
| Allow Telescope Commands (Disable Safe Mode) | Lets the app move the mount and run the camera. See [Telescope command permission](../../observatory/planning_control_review.md#telescope-command-permission). The change takes effect at once, without Save |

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
| astrometry.net API Key | Key for the online plate solver at astrometry.net. Only an image with no position in its header uses it. Siril solves every other image with its own star catalog |
| Siril Executable | The Siril command: `siril-cli` for an Ubuntu install, or `flatpak run --command=siril-cli org.siril.Siril` for a Flathub install. Stacking needs the `-cli` command, because the plain `siril` command opens the graphical program |

## Advanced tab

These settings are rarely changed. They are grouped under Siril, Catalogs and Parallelism.

| Control | Action |
| --- | --- |
| Stack Weight | Blank unless Siril came from Flathub. On a Flathub install, a weighting option makes sharper frames count more in a stack |
| Ask SIMBAD online during analysis | Off by default. Analysis names stars and objects from the offline catalogs and from SIMBAD answers stored earlier, and never waits on SIMBAD. Turn it on to ask SIMBAD for fields with no stored answer. If the offline catalogs are not installed, SIMBAD is asked whatever this says. Looking up a name you type, such as a new target, always asks SIMBAD |
| SIMBAD Server | Harvard or Strasbourg: the SIMBAD server asked first. If it cannot be reached, the other one is used |
| VizieR Server | Harvard or Strasbourg: the VizieR server asked first for Gaia star data. If it cannot be reached, the other one is used |
| Workers per Job | Maximum processes for one job. A number, or auto |
| Max Concurrent Jobs | Maximum number of heavy jobs at once |
| Worker Niceness | How much worker processes yield to other programs. A higher value leaves more computer time for them |

## Summary

- The System Configuration dialog has five tabs.
- Save writes the changes and closes the dialog, and Revert reloads the saved values.
- Closing the dialog without Save discards the changes.
- The Advanced tab holds settings that are rarely changed.

## Sections

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Observatory Manager](observatory_manager.md)
- [First session](../../Getting_Started.md)
