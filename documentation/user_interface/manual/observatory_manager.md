# Observatory Manager

![Observatory Manager](../user_guides/assets/observatory_manager.png)

The Observatory Manager sets up and monitors the equipment: mount, camera profiles, safety limits, guiding, calibration library and connected INDI devices. INDI is the open standard for communication between software and astronomy hardware.

## Layout

The left column holds the Session, Targets and Controls panels. The center column holds Telescope Control, Manual Guide, Camera Profiles, Calibration Library, Guiding Trends and Alignment and Guiding. The right column holds the Devices and Device Properties panels. A panel too small for its content scrolls inside itself.

## Equipment control

Ekos (the KStars imaging program) currently captures the frames, and the app only monitors. While Ekos is in control, controls that send a command to a device are greyed out. Panels with such controls show a Why unavailable? button in the title bar that gives the reason. 
## Past night view

The Night menu in the Session panel starts on Live. It also lists each night that has data. Selecting a night shows that night in the whole view. Selecting Live restores the live view.

- Controls that command equipment or change the library are greyed out.
- Guiding Trends shows the guiding summary of that night.
- Alignment and Guiding lists only the alignment attempts of that night.
- The Targets panel shows only the targets imaged that night, with the frame count and the number of warnings.

## Target and telescope controls

| Control | Function |
| --- | --- |
| Add Target | Opens the [Add New Target dialog](window.md#add-new-target-dialog). It is not a device command, so it stays on while Ekos is in control |
| Download Frames | Opens the [Ingest From Telescope dialog](window.md#ingest-from-telescope-dialog) for the selected target |
| Slew to Target | Moves the mount to the coordinates of the selected target |
| Start Alignment and Stop Alignment (Controls tab of Telescope Control) | Start and stop centering on the selected target by plate solving. Plate solving matches the stars in an image to a star catalog |
| Tracking ON, Tracking OFF, PARK and UNPARK | Turn star tracking on or off, send the mount to its parked position, or release it |
| Start Capture and Stop Capture | Start Capture takes 60 second luminance light frames of the target the telescope points at until Stop Capture is pressed. Frames already taken are kept. A capture started in Ekos is never stopped from here |
| Altitude and Hour angle tabs of Telescope Control | Show the saved limits of the active telescope. Apply safety limits saves both tabs at once. The tabs read No active telescope until a telescope is chosen in the Settings Equipment tab |
| Manual Guide | Eight arrow buttons move the mount while held. STOP halts all mount motion. The Slew Speed slider has four steps: Guide, Centering, Find and Max |

## Camera Profiles

Under Recorded noise, a table gives the gain and the read noise for each camera setting. Gain is the number of electrons per step of the stored pixel value. Read noise is in electrons. Each value has an evidence word under it: Measured, Partly measured or Tentative (a datasheet or assumed value). A camera with no recorded noise reads Not measured.

| Control | Function |
| --- | --- |
| Measure noise | In the title bar. Opens a form with a camera selection, Gain, Offset and Measure. Nothing is saved until Save measurement is clicked and confirmed |

## Guiding panels

| Control | Function |
| --- | --- |
| Alignment tab | A table of recorded centering rounds with Time, Target, Status, dRA and dDEC in arcseconds. The status symbols are ⟳ solving, ✓ aligned, ⚠ outside tolerance, ✗ failed and — idle. |
| Guiding target tab | A bullseye chart of dRA against dDEC. Points near the center indicate good guiding |
| Guiding Trends | Plots guiding error over time. The check boxes dRA, dDEC, SNR, RMS and Pulses select the lines. While the mount is not guiding, the panel shows the summary of the most recent night with guiding data |

## Calibration Library

| Control | Function |
| --- | --- |
| Camera picker and refresh button | |
| Darks, Biases and Flats tabs | Each tab shows its count for that camera and a table of sets. Darks show Exposure, Offset, Temp, Count and Health. Biases show Gain, Offset, Count and Health. Flats show Filter, Gain, Offset, Count and Health |
| Health | Reads OK, Warning or Not checked. Not checked means nothing could be judged, and does not indicate a good set. New dark and bias sets read Not checked until a background measurement finishes |
| Ingest frames | In the panel header. Opens the [Ingest From Telescope dialog](window.md#ingest-from-telescope-dialog) |

## Devices

The Devices panel has one button for each INDI device. It reads No INDI devices connected. when none are found. Device Properties lists the properties of the selected device and allows editing them.

## Related settings

The Observatory tab in Settings holds the Mount Hostname, the INDI Port and the Available Filters. The Equipment tab holds the cameras and telescopes. See [Settings](settings.md).

## Related pages

- [Window and views](window.md)
- [Observation Manager](observation_manager.md)
- [Observatory control guide](../user_guides/Observatory_Control_and_Automation_Guide.md)
