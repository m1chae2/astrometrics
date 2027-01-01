# Settings

The Open settings button in the status header opens the System Configuration dialog. This page describes the layout of the dialog and its General, Observatory, Equipment, Processing, Phone and Advanced tabs.

## Layout

The dialog has six tabs on the left: General, Observatory, Equipment, Processing, Phone and Advanced. The selected tab shows its settings on the right. Revert reloads the saved values. Save writes the changes and closes the dialog. The Phone tab has neither, because its changes take effect at once. The close button or a click outside the dialog leaves without saving.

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
| Observatory source | Real or Simulated. Simulated runs the app on a temporary copy of the library with a simulated telescope. A SIMULATOR chip then shows in the status header. Choosing Real deletes the temporary copy. On Windows it needs the one-time [setup of the simulated observatory](../../Installation.md#simulated-observatory), and it has a library of its own |
| Set Up Simulator | Shown on Windows until the simulator is set up. It asks first, then shows the step that runs and an estimate in percent |
| Mount Hostname | The computer name or address where the INDI server runs, as [Monitoring, control and planning](../../observatory/planning_control_review.md#equipment-connection) describes |
| Telescope computer setup | Shown only while a step of [setting up the telescope computer](../../Installation.md#set-up-the-telescope-computer) needs your password. Open setup terminal opens a terminal that says what it will do and waits for Enter. Where no terminal can open, as on Windows or without a desktop, the row shows the command with a Copy button |
| INDI Port | The port of the INDI server |
| Remote Pictures Path | The folder on the telescope computer that holds captured frames |
| Latitude (°), Longitude (°), Elevation (m) | Where the observatory is. North and east are positive. An empty elevation counts as 0. With latitude and longitude both empty the app has no location: it shows no rise, set or night times and will not move the mount. The fields are off while a session runs or is paused |
| Use current location | Fills the three fields from this computer's location service, which your system settings turn on or off. Nothing is stored until Save. The button is not shown where there is no such service. In the simulator it is off, with Not available in the simulator beside it |

## Equipment tab

Each list has an Add box and a Remove button for every entry.

| List | Fields |
| --- | --- |
| Optics | Focal Length (mm), Focal Ratio |
| Setups | Camera, Optic |
| Cameras | Name, Name Aliases, Record Name, Pixel Size (μm), Sensor Width (px), Sensor Height (px), Grating Distance (mm), Sensor Min Wavelength (nm), Sensor Max Wavelength (nm), Default ISO |

Default setup, at the top of Setups, is the setup used when a frame does not name its equipment, and the one the screens open on. A new choice takes effect at once.

Each camera also shows read-only Calibration Data from calibration runs: Clip Ceiling, Saturation Threshold and Photometric Linearity Limit, in ADU. ADU is the unit of a pixel's raw value.

## Processing tab

| Control | Action |
| --- | --- |
| astrometry.net API Key | Key for the online plate solver at astrometry.net. Only an image with no position in its header uses it. Siril solves every other image with its own star catalog |
| Siril Executable | The Siril command: `siril-cli` for an Ubuntu install, or `flatpak run --command=siril-cli org.siril.Siril` for a Flathub install. Stacking needs the `-cli` command, because the plain `siril` command opens the graphical program. On Windows the app fills it in with the Siril it finds, and keeps a program you set yourself |
| Siril, GraXpert, StarNet | Whether each program was found, with a link to the download page of one that is missing. On Windows, GraXpert and StarNet come from Siril's preferences |

## Phone tab

A phone app can watch and control the telescope from your home network. Create a key, then scan the QR code with the phone app. The key takes effect at once. Show the code only to people who may control the telescope and change the library.

With the key, a phone can do what the desktop app can, including deleting pictures and changing settings. It cannot run scripts or change its own key. Keep the key private.

The phone app shows the telescope status and the running jobs, the same ones the desktop lists. It can move the mount with the arrows, stop it, change tracking, park, unpark, and start or stop an alignment on the target picked on the computer. It also warns you when the mount stops tracking, or the telescope is lost, although nobody asked. Another program, such as Ekos, can turn tracking off without the app knowing why, so that gives a warning too.

The connection is not encrypted, so use it only on a network you trust. The app listens on port 5000, and a firewall on the computer may have to allow it. On Windows the app stays off the network until you create a key. Windows then asks once whether to allow it: allow private networks. Other computers get nothing from that port without the key. The simulated telescope works with the phone too, but not on Windows.

If the phone stops answering while you hold an arrow, the computer stops the move within a few seconds. This needs the computer to still reach the telescope.

| Control | Action |
| --- | --- |
| Create key | Makes a phone key. Shown when there is no key |
| New key | Makes a new phone key. The old key stops working |
| Remove key | Deletes the phone key. No phone can connect until a new key is made |

## Advanced tab

These settings are rarely changed. They are grouped under Siril, Catalogs and Parallelism.

| Control | Action |
| --- | --- |
| Stack Weight | Best left blank. Frames with about the same exposure then count equally, and frames with different exposures are weighted by their noise. With Siril from Flathub, `wfwhm` makes sharper frames count more. The stars get slightly narrower, but the blurriest frame counts for nothing and faint stars stand out less |
| Ask SIMBAD online during analysis | Off by default. Analysis names stars and objects from the offline catalogs and from SIMBAD answers stored earlier, and never waits on SIMBAD. Turn it on to ask SIMBAD for fields with no stored answer. If the offline catalogs are not installed, SIMBAD is asked whatever this says. Looking up a name you type, such as a new target, always asks SIMBAD |
| SIMBAD Server | Harvard or Strasbourg: the SIMBAD server asked first. If it cannot be reached, the other one is used |
| VizieR Server | Harvard or Strasbourg: the VizieR server asked first for Gaia star data. If it cannot be reached, the other one is used |
| Workers per Job | Maximum processes for one job. A number, or auto |
| Max Concurrent Jobs | Maximum number of heavy jobs at once |
| Worker Niceness | How much worker processes yield to other programs. A higher value leaves more computer time for them |

## Summary

- The System Configuration dialog has six tabs.
- Save writes the changes and closes the dialog, and Revert reloads the saved values.
- Closing the dialog without Save discards the changes.
- The Advanced tab holds settings that are rarely changed.

## Sections

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Observatory Manager](observatory_manager.md)
- [First session](../../Getting_Started.md)
