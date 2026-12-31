# Observatory Manager

![Observatory Manager](../user_guides/assets/observatory_manager.png)

The Observatory Manager shows how the telescope equipment is doing and controls it by hand. To plan a night and start it, use the [Observation Manager](observation_manager.md). [Monitoring, control and planning](../../observatory/planning_control_review.md#equipment-connection) explains INDI, the connection to the equipment, and Ekos, the program that takes the frames. This page describes the layout of the Observatory Manager, the past night view, the telescope controls, the camera, the guiding panels, the calibration library, the performance, the devices, the mount and the related settings.

## Layout

The wide left column has three rows: Telescope Control and Camera, then Guiding Trends and Alignment and Guiding, then the Calibration Library. The narrow right column holds the Performance, Devices and Mount panels.

Controls are grayed out when the app may not use them, for example while another program runs the telescope. The Why unavailable? button in the panel title gives the reason. While a session of the Observation Manager runs or is paused, only Park, STOP, Refocus and the CONNECT button of a disconnected device work.

## Past night view

The menu in the title bar of the Performance panel starts on Live. Pick a night there to see its data in the whole view. The controls are then grayed out. Pick Live to come back.

## Telescope controls

Park and Unpark are in the title bar of Telescope Control. Park sends the mount to its rest position. Unpark releases it, and so does a slew, which is a move to a target. If the app cannot tell that the rest position is above the horizon, it stops the mount instead and says what to do.

### Mount tab

The Target menu lists the targets that the telescope can point at now. Type part of a name to shorten the list. The Sun, the Moon, the planets and targets with no known position are always listed. To add a target, use Add Target in the [Observation Manager](observation_manager.md#1-plan-the-targets).

| Control | Action |
| --- | --- |
| Slew to Target | Moves the telescope to the picked target. A move that is too low, or that would pass below the horizon, is refused with a message |
| Start Alignment, Stop Alignment | Centers the picked target. Ekos takes a frame, compares its stars with a star catalog (*plate solving*) and corrects the pointing. KStars, the program that holds Ekos, must be open on the telescope computer |
| Tracking ON, Tracking OFF | Follows the stars as the sky turns, or stops following them |
| Start Guiding, Stop Guiding | *Guiding* watches one star and corrects small tracking errors. Ekos starts it, and the guider, normally the program PHD2, does the work. The mount must be tracking. A start can take minutes while the guider calibrates, which means that it learns how the mount moves |
| Start Capture, Stop Capture | Takes frames of the target the telescope points at until you stop it. The frames are kept |

### Manual tab

| Control | Action |
| --- | --- |
| Arrow buttons | Move the mount while you hold them |
| STOP | Halts the mount at once. It also ends a running session |
| Slew speed | Slowest, Slow, Fast or Fastest, for the arrows |
| RA, Dec and Slew to Coordinates | Move the telescope to a place on the sky, for example 16h 41m 41s and +36° 27′ 41″ |

### Limits tab

The limits keep the telescope away from places it must not point at. An empty altitude or hour angle field means no limit. Apply safety limits saves the changes.

| Field | Meaning |
| --- | --- |
| Exposure (s) and Gain | The settings of the guide camera. PHD2 and Ekos keep their own gain |
| Minimum altitude, Maximum altitude | The lowest and highest the telescope may point, in degrees above the horizon |
| Maximum hour angle | How far past the north-south line of the sky the telescope may follow a target, in hours |
| Meridian flip after transit | When the mount swings the telescope to its other side, after the target crosses that line. It is set in Ekos and only shown here |

:::{warning}
Whatever the limits say, the app never points the telescope lower than 2 degrees above the horizon.
:::

## Camera

| Control | Action |
| --- | --- |
| Cooling | A cold sensor makes less noise. The panel shows its temperature, the cooler power, and Changing, Steady, Off or Fault. Set to (°C) and Set choose the temperature to hold. Cooler On and Cooler Off switch the cooler |
| Filter | The filter in place. Pick another one to turn the filter wheel |
| Focus | In and Out move the focuser by the chosen number of steps. Refocus lets the telescope find the best focus by itself. During a session it waits for the current frame, and then the session goes on |
| Temperature graph | The temperatures of the camera and the focuser since the app was opened |

Warm Up, in the panel title, warms the camera slowly over some minutes and then switches its cooler off. Setting a temperature or switching the cooler stops it. If you close the app meanwhile, it finishes the next time the app finds the camera connected, unless the camera's settings were changed in between.

## Guiding panels

### Guiding Trends

This panel plots the guiding error over time, in arcseconds. An arcsecond is 1/3600 of a degree. Flat lines near zero mean good guiding, and a gap is a pause. Check boxes choose the lines:

| Line | Meaning |
| --- | --- |
| dRA, dDEC | The error along the two directions of the sky, east-west and north-south |
| SNR | How clearly the guide star stands out from the noise |
| RMS | The typical size of the recent error |
| Pulses | The corrections sent to the mount |

History sets how many readings are shown. The panel reads Calibrating, Settling or Lost when the guider is not guiding steadily. Lost means that it cannot see its star.

With no guiding now, the panel shows the last night that had some. Each bar is one stretch of guiding, and a taller bar means a larger error. The dashed line is the guiding limit. Click a bar to read its details.

### Alignment and Guiding

The Alignment tab lists each round of centering, with the error that was left. The symbols are ⟳ solving, ✓ aligned, ⚠ not near enough, ✗ failed and — not known.

The Guiding target tab shows the guiding errors as dots on a target. Dots near the center mean good guiding. The green ring is the guiding limit, one pixel of the main camera on the sky.

## Calibration Library

*Calibration frames* record the camera's own faults so that they can be removed from your images. [Calibration frames](../../basics/images_and_calibration.md#calibration-frames) explains darks, biases and flats. The panel lists those of one camera in tables, with the number of frames in each set.

| Item | Function |
| --- | --- |
| Camera menu | Selects the camera |
| ↻ | Reads the library again |
| Health | OK, Warning or Not checked. Not checked means that the set has not been judged, not that it is good |
| Noise table | The noise of the camera at each setting. e⁻/ADU is the number of electrons in one step of the pixel value, and Read noise is the noise that reading the sensor adds. A Tentative value was not measured |
| Measure Noise | Works out the camera's noise from the flats and biases in the library. Nothing is stored until you click Save |
| Download Frames | Opens the [Download Frames dialog](window.md#download-frames-dialog) |

## Performance

This panel says how well the equipment did tonight, or in the night you picked. While tonight has no numbers, it shows the last recorded night and its date. A dash means that a value was not measured.

| Line | Meaning |
| --- | --- |
| Guiding error | The error of both directions together. High means more than one pixel of the main camera on the sky |
| Guiding frames lost | The share of guide frames with no usable star. High means more than is usual for your equipment |
| Tracking drift | How fast the target moved while it was tracked |
| Polar alignment error | How far the mount's axis is from the pole of the sky, as Ekos's Polar Alignment Assistant last measured it that night. It is empty for a night without that measurement |
| Temperature change since focus | The largest change after the telescope was focused. A large change spoils the focus |
| Time not imaging | The time between the first and last frame that did not go into a frame that was kept |
| Battery, lowest | The lowest voltage the power box read |
| Energy used | The energy the power box gave out between its first and last reading of the night |
| Computer temperature, highest | The highest temperature of the telescope computer. High from 80 °C, where a Raspberry Pi slows itself down |
| Low voltage | How often the telescope computer warned that its power was too low, and when it first did |
| Devices dropped out | USB devices that lost their connection, and when |
| Restarts | When the telescope computer, KStars or PHD2 started again during the night |

The last six lines come from the telescope computer. The app copies them with its logs, the first time it reaches the telescope and after pictures. A dash means that nothing was read, and None that nothing happened. The battery, energy and temperature lines also need a small recorder. The app puts it on the telescope computer by itself and keeps it up to date, when it may command the telescope. The other three need a login that may read the computer's system log.

## Devices

The Devices panel lists each piece of equipment as Connected, Disconnected or Fault. Fault means that the device reports a problem with one of its settings. Click a device to see its settings. Click it again to close them.

The app warns you when a connected device drops out, for example with a loose cable, while a session, an exposure or guiding is running. A guide camera that stops the guiding this way alerts you like lost guiding, on the phone too. To get it back, click CONNECT in the device's settings; once the guide camera and the mount are both connected, PHD2 reconnects by itself.

The app also passes on what PHD2 warns about, such as that it cannot correct RA (the mount's axis that follows the sky) or that it needs a new calibration. These warnings make no sound.

## Mount

This panel shows where the telescope points now. A dash means that a value is not known.

| Line | Meaning |
| --- | --- |
| Pier side | The side of the mount the telescope is on, east or west |
| Altitude | The height above the horizon. Low means close to the Minimum altitude, and Below limit means under it |
| Meridian flip | The time until the mount swings the telescope to its other side |

## Related settings

- [Observatory tab](settings.md#observatory-tab)
- [Equipment tab](settings.md#equipment-tab)

## Summary

- The Observatory Manager shows how the equipment is doing and controls it by hand.
- Controls are grayed out when the app may not use them, and Why unavailable? gives the reason.
- The menu in the Performance panel shows a past night in the whole view.
- The Limits tab keeps the telescope away from places it must not point at.

## Sections

- [Window and views](window.md)
- [Observation Manager](observation_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
