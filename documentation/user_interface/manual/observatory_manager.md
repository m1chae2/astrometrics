# Observatory Manager

![Observatory Manager](../user_guides/assets/observatory_manager.png)

The Observatory Manager sets up and monitors the equipment: mount, camera profiles, safety limits, guiding, calibration library and connected INDI devices. [Monitoring, control and planning](../../observatory/planning_control_review.md#equipment-connection) explains INDI and Ekos, and [Telescope command permission](../../observatory/planning_control_review.md#telescope-command-permission) explains Safe Mode. This page describes the layout of the Observatory Manager, the past night view, the target and telescope controls, the camera profiles, the guiding panels, the calibration library, the devices and the related settings.

## Layout

The left column holds the Session, Targets and Controls panels. The center column holds Telescope Control, Camera Profiles, Calibration Library, Guiding Trends and Alignment and Guiding. The right column holds the Devices and Device Properties panels.

While Ekos is in control, controls that send a command to a device are grayed out, and a Why unavailable? button in the panel title gives the reason.

## Past night view

The Night menu in the Session panel starts on Live. It also lists each night that has data. Selecting a night shows that night in the whole view, and selecting Live restores the live view. In a past night, controls that command equipment or change the library are grayed out, Guiding Trends shows the guiding summary of that night with notes on what to check, and Alignment and Guiding lists only the alignment attempts of that night. The Targets panel shows only the targets imaged that night, with the number of frames taken and how many of them were set aside.

## Target and telescope controls

The Controls panel in the left column holds three buttons.

| Control | Action |
| --- | --- |
| Add Target | Opens the [Add New Target dialog](window.md#add-new-target-dialog) |
| Download Frames | Opens the [Download Frames dialog](window.md#download-frames-dialog) for the selected target |
| Slew to Target | Moves the mount to the coordinates of the selected target. A target that is too low, or that the mount could only reach by dipping below the horizon, is refused with a message |

Telescope Control has three tabs: Mount, Manual and Limits.

| Control | Action |
| --- | --- |
| Mount tab: Start Alignment and Stop Alignment | Start and stop centering on the selected target by plate solving. Plate solving matches the stars in an image to a star catalog |
| Mount tab: Tracking ON, Tracking OFF, PARK and UNPARK | Turn star tracking on or off, send the mount to its parked position, or release it. PARK works only when the app can tell that the parked position is above the horizon. If it cannot, it stops the mount and says what to do instead |
| Mount tab: Start Capture and Stop Capture | Start Capture takes light frames of the target the telescope points at until Stop Capture is pressed. Frames already taken are kept. A capture started in Ekos is never stopped from here |
| Manual tab: Telescope | Eight arrow buttons move the mount while held. The move also ends when Safe Mode is turned on. STOP halts all mount motion. The Slew speed slider runs from Min to Max in four steps |
| Manual tab: Focuser | Position shows the focuser position. In and Out move the focuser by the number of steps chosen in Step size |
| Limits tab: Alignment and Guiding | Accuracy and Settle for centering, and Exposure (s) and Gain for the guide camera |
| Limits tab: Altitude and Hour angle | The safety limits of the active telescope: Minimum altitude and Maximum altitude, Maximum hour angle and Meridian flip after transit. The hour angle is the time since an object crossed the north-south line of the sky. A check box turns each kind of limit on. Whatever the limits say, the app keeps a telescope that it moves at least 2 degrees above the horizon. In Safe Mode it sends no commands, not even a stop. Apply safety limits saves them. The tab reads No active telescope until a telescope is chosen in the Equipment tab of Settings |

## Camera Profiles

A table with the columns Camera and setting, Gain (e⁻/ADU) and Read noise (e⁻) gives the noise of each camera setting. Gain is the number of electrons per step of the stored pixel value. Read noise is in electrons. Each value has an evidence word under it: Measured, Partly measured or Tentative (a datasheet or assumed value). Cameras with no recorded noise are listed after Not measured.

| Control | Action |
| --- | --- |
| Measure noise | In the title bar. Opens a form with a camera selection, Gain, Offset and Measure. Nothing is saved until Save measurement is clicked and confirmed |

## Guiding panels

| Control | Action |
| --- | --- |
| Alignment tab | A table of recorded centering rounds with Time, Target, Status, dRA and dDEC, the pointing error along right ascension and declination in arcseconds. The status symbols are ⟳ solving, ✓ aligned, ⚠ outside tolerance, ✗ failed and — idle |
| Guiding target tab | A target-style chart of the guiding error, with dRA across and dDEC up. Points near the center indicate good guiding |
| Guiding Trends | Plots guiding error over time. The check boxes dRA, dDEC, SNR, RMS and Pulses select the lines: the two error components, the signal-to-noise ratio of the guide star, the root mean square (typical size) of the error, and the number of correction pulses sent to the mount. While the mount is not guiding, the panel shows the summary of the most recent night with guiding data |

## Calibration Library

| Control | Action |
| --- | --- |
| Camera picker and refresh button | The picker selects the camera whose calibration sets are listed. The refresh button reads the library again |
| Darks, Biases and Flats tabs | Each tab shows its count for that camera and a table of sets. Darks show Exposure, Offset, Temp, Count and Health. Biases show Gain, Offset, Count and Health. Flats show Filter, Gain, Offset, Count and Health |
| Health | Reads OK, Warning or Not checked. Not checked means nothing could be judged, and does not indicate a good set. New sets read Not checked until a background measurement finishes |
| Download Frames | In the panel header. Opens the [Download Frames dialog](window.md#download-frames-dialog) |

## Devices

The Devices panel has one button for each INDI device. It reads No INDI devices connected. when none are found. Device Properties lists the properties of the selected device and allows editing them when telescope commands are allowed.

## Related settings

- [Observatory tab](settings.md#observatory-tab)
- [Equipment tab](settings.md#equipment-tab)

## Summary

- The Observatory Manager sets up and monitors the mount, camera profiles, guiding, calibration library and INDI devices.
- Controls that send a command to a device are grayed out while Ekos is in control.
- The Night menu shows the data of a past night in the whole view.
- The Devices panel lists the INDI devices and their properties.

## Sections

- [Window and views](window.md)
- [Observation Manager](observation_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
