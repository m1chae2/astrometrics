# Observatory Manager

![Observatory Manager](../user_guides/assets/observatory_manager.png)

The Observatory Manager sets up and monitors the equipment: mount, safety limits, guiding, calibration library and connected INDI devices. [Monitoring, control and planning](../../observatory/planning_control_review.md#equipment-connection) explains INDI and Ekos, and [Telescope command permission](../../observatory/planning_control_review.md#telescope-command-permission) explains Safe Mode. This page describes the layout of the Observatory Manager, the past night view, the telescope controls, the camera, the guiding panels, the calibration library, the devices, the performance, the mount and the related settings.

## Layout

The view has two columns. The wide left column has three rows: Telescope Control and Camera, then Guiding Trends and Alignment and Guiding, then the Calibration Library. The narrow right column holds the Performance, Devices and Mount panels.

While Ekos is in control, controls that send a command to a device are grayed out, and a Why unavailable? button in the panel title gives the reason.

## Past night view

The menu in the title bar of the Performance panel starts on Live. It also lists each night that has data. Selecting a night shows that night in the whole view, and selecting Live restores the live view. In a past night, the Performance panel says which night is shown, controls that command equipment or change the library are grayed out, Guiding Trends shows that night's guiding as a chart, and Alignment and Guiding lists only the alignment attempts of that night.

## Telescope controls

Telescope Control has three tabs: Mount, Manual and Limits.

| Control | Action |
| --- | --- |
| Mount tab: Target menu | The first control on the tab. Lists the targets the mount would accept now: those above the lowest altitude of the telescope's safety limits, or above the horizon when there are no limits. The list does not change while it is open. A target with no known position, and the Sun, Moon and planets, are always listed. A star picked on another screen is named here too, and Slew to Target moves the mount to its position. Type part of a name to shorten the list, and press Enter to take the first one. Spaces and capital letters do not matter. The pick is the same selected target as in Image Processing and the Image Viewer. To add a target to the library, use Add Target in the [Observation Manager](observation_manager.md) |
| Mount tab: Slew to Target | Moves the mount to the coordinates of the picked target. A target that is too low, or that the mount could only reach by dipping below the horizon, is refused with a message |
| Mount tab: Start Alignment and Stop Alignment | Start and stop centering on the picked target by plate solving. Plate solving matches the stars in an image to a star catalog. Ekos on the telescope computer does it with its own accuracy, exposure, gain and filter, so KStars must be open there. The app has KStars keep the pictures that it could not solve, and never deletes them |
| Mount tab: Tracking ON and Tracking OFF | Turn star tracking on or off |
| Park and Unpark | In the title bar, on every tab. Send the mount to its parked position, or release it. A parked mount takes no other command. Park works only when the app can tell that the parked position is above the horizon. If it cannot, it stops the mount and says what to do instead |
| Mount tab: Start Guiding and Stop Guiding | Start and stop guiding, which holds the mount on a guide star. Start Guiding asks Ekos on the telescope computer to pick a star, calibrate if needed and guide, with the exposure on the Limits tab. PHD2 keeps its own gain. Start Guiding is off when it cannot work now, and says why, for example when the mount is not tracking or the telescope is aligning. During a night both are off, because Ekos guides by itself; STOP ends the night. A start can take minutes while the guider calibrates |
| Mount tab: Start Capture and Stop Capture | Start Capture takes light frames of the target the telescope points at until Stop Capture is pressed. Ekos takes them, so it must be open on the telescope computer with the equipment connected. Frames already taken are kept. A capture started in Ekos is never stopped from here |
| Manual tab | Eight arrow buttons move the mount while held. The move also ends when Safe Mode is turned on. STOP halts all mount motion. Slew speed is set with the Slowest, Slow, Fast and Fastest buttons. Under them, type a right ascension and a declination in RA and Dec, for example 16h 41m 41s and +36° 27′ 41″, and press Slew to Coordinates. A place the mount may not point at is refused with a message |
| Limits tab: Guiding | Exposure (s) and Gain for the guide camera |
| Limits tab: Altitude and Hour angle | The safety limits of the active telescope: Minimum altitude and Maximum altitude, Maximum hour angle and Meridian flip after transit. The altitude is the height above the horizon in degrees. The hour angle is the time since an object crossed the north-south line of the sky. The meridian flip is set in Ekos; the app shows the value it last read there. Leave an altitude or hour angle limit empty for no limit. Whatever the limits say, the app keeps a telescope that it moves at least 2 degrees above the horizon. In Safe Mode it sends no commands, not even a stop. Apply safety limits saves them. The tab reads No active telescope until a telescope is chosen in the Equipment tab of Settings |

## Camera

| Control | Action |
| --- | --- |
| Cooling | The sensor temperature of the main camera, with Changing, Steady or Off, and the cooler power when the camera reports it. Set sends the temperature to hold, from -30 to 30 °C. The camera itself decides how fast it cools. Cooler On and Cooler Off switch the cooler. Warm Up, in the title bar, is not available yet |
| Filter | The filter in place. Pick another one to turn the filter wheel. A dash means that there is no filter wheel |
| Focus | The focuser position and temperature. In and Out move the focuser by the number of steps chosen in Step size. Refocus has the telescope focus itself. During a session it waits for the picture being taken, and the session then goes on |
| Temperature graph | The temperatures of the camera and the focuser since the app was opened. A straight line for the camera means that it holds its temperature. A line ends when its device stops reporting. After 3 minutes with no temperature at all, the graph is hidden |

## Guiding panels

| Control | Action |
| --- | --- |
| Alignment tab | A table of recorded centering rounds with Time, Target, Status, dRA and dDEC, the pointing error along right ascension and declination in arcseconds. The status symbols are ⟳ solving, ✓ aligned, ⚠ outside tolerance, ✗ failed and — idle. A large first error that was then corrected shows ✓. A plate solve by another program, such as Ekos, appears when it syncs the mount. If the mount does not report the new position before it moves again, the row shows — and no error values |
| Guiding target tab | A target-style chart of the guiding error, with dRA across and dDEC up, drawn as Ekos draws it: east (E) left, west (W) right, north (N) up. The green ring is the guiding limit, one pixel of the main camera on the sky; yellow is 1.5 and red is 2 times it |
| Guiding Trends | Plots guiding error over time. The check boxes dRA, dDEC, SNR, RMS and Pulses select the lines: the two error components, the signal-to-noise ratio of the guide star, the root mean square (typical size) of the error, and the number of correction pulses sent to the mount. As in Ekos, the right ascension error and its pulses are drawn with west (W) up and east (E) down, and the declination with north (N) up and south (S) down. Times are your local time. A pause in guiding, such as while the telescope moves, shows as a gap. The SNR scale starts at 0. The root mean square covers the recent readings of the present guiding run only, so it starts again after a pause. While the guider calibrates, settles or has been without its star for more than 10 seconds, the panel and the header say Calibrating, Settling or Lost. PHD2 is the source, also when another program started the guiding. While the mount is not guiding, the panel shows the chart of the most recent night with guiding data. In that chart each guiding run is a bar from its start to its end, as tall as its total error, and the dashed line is the guiding limit. A bar in the warning color is above the limit. The title bar gives the night's total error and the share of guide frames lost. Select a bar to read its time, target, error, altitude and pier side; the worst run is selected first. A sample counts as live for 60 seconds, and not at all while the telescope is disconnected. The Guiding target tab follows the same rule. The panel opens on that tab while the telescope guides and on Alignment otherwise, until you pick a tab |

## Calibration Library

The library shows the picked camera's darks, biases, flats and noise at the same time. Each table has its name over it, and Darks, Biases and Flats also show how many frames there are. A kind with no frames reads None yet. In a narrow window the tables are one under the other.

| Control | Action |
| --- | --- |
| Camera picker and refresh button | In the panel header. The picker selects the camera whose calibration sets are listed. The refresh button reads the library again |
| Darks, Biases and Flats tables | Darks show Exposure, Gain, Offset, Temp, Count and Health. Biases show Gain, Offset, Count and Health. Flats show Telescope, Filter, Gain, Offset, Count and Health. A column that is empty for the camera is left out |
| Noise table | Under the Flats table. The noise of the picked camera, one row for each setting: Gain, Offset, Temp, e⁻/ADU, Read noise (e⁻) and Status. e⁻/ADU is the number of electrons per step of the stored pixel value. Read noise is in electrons. Status is Measured, Partly measured or Tentative (a datasheet or assumed value) |
| Measure Noise | In the panel header. Opens a window with Gain, Offset and Measure. The flats and biases in the library are read. Nothing is saved until you press Save |
| Health | Reads OK, Warning or Not checked. Not checked means nothing could be judged, and does not indicate a good set. New sets read Not checked until a background measurement finishes |
| Download Frames | In the panel header. Opens the [Download Frames dialog](window.md#download-frames-dialog) |

## Devices

The Devices panel lists each INDI device with Connected, Disconnected or Fault. Fault means that one of its settings is in alarm. Click a device to see its settings under the list, and to edit them when telescope commands are allowed. The main settings are listed first, and the rest are under Advanced. Click the device again, or the close button, to go back to Mount.

## Performance

How well the equipment did over the whole night: tonight so far while the menu in the panel title is on Live, or the night you picked there. While tonight has no numbers yet, the panel shows the last recorded night, with its date.

| Line | Meaning |
| --- | --- |
| Guiding error | The guiding error of both axes together: the guiding now, or else the night's. High means more than one pixel of the main camera on the sky |
| Guiding frames lost | The share of guide frames with no usable star. High means more than on 9 of 10 of your earlier nights |
| Tracking drift | How fast the target moved while it was tracked |
| Polar alignment error | How far the mount's axis is from the pole of the sky |
| Temperature change since focus | The largest change of temperature after an autofocus run. A large change moves the focus |
| Time not imaging | The time between the first and the last picture that did not go into a picture that was kept, breaks included |

A dash means that the value was not measured.

## Mount

Where the mount points right now. The panel is left out in a past night.

| Line | Meaning |
| --- | --- |
| Pier side | Whether the telescope is on the east or west side of the mount |
| Altitude | How high the telescope points above the horizon. Low means 5 degrees or less above the lowest altitude in its safety limits, and Below limit means under it |
| Meridian flip | The time until the mount swings the telescope to the other side, as it passes the north-south line of the sky |

A dash means that the value is not known.

## Related settings

- [Observatory tab](settings.md#observatory-tab)
- [Equipment tab](settings.md#equipment-tab)

## Summary

- The Observatory Manager sets up and monitors the mount, guiding, calibration library and INDI devices.
- Controls that send a command to a device are grayed out while Ekos is in control.
- The menu in the Performance panel shows the data of a past night in the whole view.
- The Devices panel shows how each device is doing, Performance how the equipment did over the night, and Mount where the telescope points.

## Sections

- [Window and views](window.md)
- [Observation Manager](observation_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
