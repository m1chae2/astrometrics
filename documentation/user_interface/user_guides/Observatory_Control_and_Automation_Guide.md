# Observatory control guide

This guide gives procedures for operating a telescope from the Astrometrics desktop app. Each procedure is independent. The app provides basic telescope control and simple capture queues. Full automated nights are best run in a dedicated INDI client such as [KStars/Ekos](https://docs.kde.org/trunk5/en/kstars/kstars/ekos.html). INDI is the open standard for communication between software and astronomy hardware. The [Observatory Manager](../manual/observatory_manager.md) page describes every control.

![Observatory Manager](assets/observatory_manager.png)

## INDI device connection

Requirements: the INDI server is running with the drivers for the hardware, and its computer name or address and port are known.

1. Click the Open settings button (three lines) at the left of the status header.
2. Open the Observatory tab.
3. Under Telescope Connection, type the computer name or address in Mount Hostname.
4. Type the port in INDI Port. INDI servers often use 7624.
5. Click Save. The app uses a changed host name at the next connection.
6. Click the mode button in the status header and choose Observatory Manager.
7. In the Devices panel, click a device button to read its properties in the Device Properties panel.

The dot in the status header shows the mount connection. If the Devices panel reads No INDI devices connected., check the host name, the port, and that the server is running.

Controls: [Settings](../manual/settings.md#observatory-tab)

## Telescope command permission

The app starts in Safe Mode, which only watches. Turn it off so that the app may move the mount and run the camera.

1. Open settings and click the Observatory tab.
2. Under Safety, tick Allow Telescope Commands (Disable Safe Mode).
3. Read the message. It reads Controller mode enabled on success. If some parts are not yet eligible, the message lists them.

The setting acts at once and needs no Save. Clearing the box returns the app to Safe Mode.

Controls: [Settings](../manual/settings.md#observatory-tab)

## Target creation

A target needs a name and, for slewing, its right ascension (RA) and declination (Dec), which are its sky coordinates.

1. In the Observatory Manager, click Add Target under the Target List. In the Observation Manager, click Add Target in the Observation Packages panel.
2. Type the Target Name, for example M42.
3. Fill in RA and DEC, for example 05h 35m 17s and -05d 23m 28s. Both are optional, but a slew needs coordinates.
4. Click the add button in the dialog.

Controls: [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Slewing and tracking

A slew is a fast move of the mount to a new place in the sky. The mount must be connected, Safe Mode must be off, the target must have coordinates, and nothing may block the mount's path.

1. Open the Observatory Manager.
2. If the status header reads Parked, click UNPARK on the Controls tab of the Telescope Control panel.
3. Select the target in the Target List.
4. Click Slew to Target. The button is disabled, with a reason on hover, until a target is selected.
5. When the mount stops, click Tracking ON on the Controls tab.

The status header reads Tracking, and RA and DEC stay steady. A slew can also start from the Planetarium: right-click an object on the sky map and choose Slew Telescope Here.

Controls: [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Centering by plate solving

Plate solving matches the stars of an image to a catalog to find where the mount points. The app takes an image and corrects the pointing until it is exact. Safe Mode must be off and the camera connected. In Settings > Processing, enter an astrometry.net API Key, or install a local solver.

1. Select the target in the Target List.
2. Click Start Alignment in the Telescope Control panel.
3. Read the Alignment Status table. Each row is one round. The symbol shows the state: ⟳ solving, ✓ aligned, ⚠ warning, ✗ failed. dRA and dDEC show the pointing error in arcseconds.
4. Wait for ✓. A run makes at most 10 rounds. Click Stop Alignment to stop early.

Controls: [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Parking and emergency stop

1. To park, click PARK on the Controls tab of the Telescope Control panel. Wait until the status header reads Parked.
2. To unpark, click UNPARK.
3. To halt a move at once, click STOP in the Manual Guide panel.
4. If the main window is not in front, click the Astrometrics icon in the system tray and click Park in the menu.

Controls: [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Guiding check

Guiding is a loop that measures small tracking errors and corrects them. To start it from the app, open the Guiding tab of the Telescope Control panel, type an Exposure (s) and a Gain, and click Start Guiding. These buttons are disabled while Ekos is in control; start guiding in PHD2 or Ekos then.

1. Find the Guiding Trends panel in the Observatory Manager.
2. Tick or clear dRA, dDEC, SNR, RMS and Pulses to choose the lines. dRA and dDEC are the errors in right ascension and declination.
3. Read the Guiding Target panel, which plots dRA against dDEC.

Points near the center and flat lines indicate good guiding. Long drifts away from the center indicate that the mount is not holding the star.

Controls: [Observatory Manager](../manual/observatory_manager.md#guiding-panels)

## Test frame

The camera must be connected, Safe Mode off and the correct filter in place.

1. In the Observation Manager, click New package, search for the target and select it.
2. In the Image Planner, set Type to Light, then set Filter and Exposure (in seconds).
3. Click Test Image and wait for the message Test frame capture started.
4. The Last Image panel shows the new frame when the exposure ends.

Controls: [Observation Manager](../manual/observation_manager.md#package-editor)

## Capture sequence planning

An observation package lists the exposures for one target. Ekos runs the night, so set up the same session in Ekos.

1. In the Observation Manager, click New package in the Observation Packages panel, search for the target and select it. To start from a suggestion, open the Suggested tab and click its card.
2. In the Image Planner, set Type, Count, Filter, Exposure and Delay. Delay is the pause between frames, in seconds.
3. Click Add to List. Repeat for each filter or exposure length. Use the pencil on a row to edit it, or × to remove it.
4. Click Add to Sequence. A card for the package appears in the Execution Queue.
5. To change the order, drag a card.

Each card shows the number of frames received. The package moves to the Complete tab when enough good frames have arrived.

Controls: [Observation Manager](../manual/observation_manager.md#package-editor)

## Queue execution

Use the app's own sequencer only when Ekos is not capturing. While Ekos controls the equipment, Start Imaging Session and Test Image are disabled, and the Why unavailable? button gives the reason. The mount and camera must be connected and unparked, and Safe Mode off.

1. Add the packages to the session as in [Capture sequence planning](#capture-sequence-planning).
2. Click Start Imaging Session.
3. Watch the Last Image panel, which updates after each frame.

Pause Session stops the queue after the package being imaged. Start Imaging Session continues it. Stop Session asks for confirmation, then closes the session. Neither button stops the mount or the guider. To halt the mount at once, click STOP in Manual Guide.

Controls: [Observation Manager](../manual/observation_manager.md#execution-queue)

## Download captured frames

This procedure copies the frames from the telescope's storage into the image library. The telescope computer must be reachable, and Settings > Observatory > `Remote Pictures Path` must point at the folder that holds the frames.

1. Select the target in the Target List of the Observatory Manager.
2. At the bottom left of the Target List, next to Add Target and Slew to Target, click Download Frames. When auto-download is on, new frames also download automatically after each exposure.
3. In the Ingest From Telescope dialog, check Target Name. Check that Files Found shows a number.
4. In the File Selection list, keep the wanted files ticked. Click Refresh if more files are expected.
5. Click Start Ingestion. When Ingest Status reads completed, the dialog closes.

The frames appear in the File Browser for the target. For dark, bias and flat frames, use the name Calibration and the buttons Dark Only, Bias Only and Flat Only.

Controls: [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Related pages

- [Observatory Manager](../manual/observatory_manager.md)
- [Stacking images](../../tutorials/stacking_images.md)
- [First session](../../Getting_Started.md)
- [Planning, control and night review](../../observatory/planning_control_review.md)
