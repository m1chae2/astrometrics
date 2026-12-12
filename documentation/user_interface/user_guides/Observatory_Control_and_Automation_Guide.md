# Observatory control guide

*Version 2.1 · 2026-10-25 · Status: current*

This guide gives procedures for operating a telescope from the Astrometrics desktop app. Each procedure has a goal, requirements and numbered steps. The procedures are independent.

The app provides basic telescope control and simple capture queues. Full automated nights are best run in a dedicated INDI client such as [KStars/Ekos](https://docs.kde.org/trunk5/en/kstars/kstars/ekos.html). INDI is the open standard for communication between software and astronomy hardware. The [user manual](User_Manual.md) describes every control.

![Observatory Manager](assets/observatory_manager.png)

## INDI device connection

**Goal.** Connect the app to the INDI server that runs the mount, camera, focuser and filter wheel.

**Requirements.**

- The INDI server is running with the drivers for the hardware.
- The computer name or address and the port of the INDI server are known.

**Steps.**

1. Click the Open settings button (three lines) at the left of the status header.
2. Open the Observatory tab.
3. Under Telescope Connection, type the computer name or address in Mount Hostname.
4. Type the port in INDI Port. INDI servers often use 7624.
5. Click Save. The app uses a changed host name at the next connection.
6. Click the mode button in the status header and choose Observatory Manager.
7. In the Devices panel on the right, find one button for each connected device.
8. Click a device button to read its properties in the Device Properties panel.

**Result.** The dot in the status header shows the mount connection, and the Devices panel lists the hardware. If the panel reads No INDI devices connected., check the host name, the port, and that the server is running.

## Telescope command permission

**Goal.** Turn off Safe Mode so that the app may move the mount and run the camera.

**Requirements.** The mount and camera are connected. See [INDI device connection](#indi-device-connection).

**Steps.**

1. Open settings and click the Observatory tab.
2. Under Safety, tick Allow Telescope Commands (Disable Safe Mode).
3. Read the message. It reads Controller mode enabled on success. If some parts are not yet eligible, the message lists them.

**Result.** The setting acts at once and needs no Save. Clearing the box returns the app to monitoring mode, in which it only watches. With the box cleared, a slew can fail with a message that mentions Safe Mode.

## Target creation

**Goal.** Add a target to the list for slewing or exposure planning.

**Requirements.** The target name, and its right ascension (RA) and declination (Dec), which are its sky coordinates.

**Steps.**

1. Open the Observatory Manager or the Observation Manager.
2. In the Observatory Manager, click Add Target under the Target List. In the Observation Manager, click Add Target in the Observation Packages panel.
3. Type the Target Name, for example M42.
4. Fill in RA and DEC, for example 05h 35m 17s and -05d 23m 28s. Both are optional in the dialog. A slew needs coordinates.
5. Click the add button in the dialog.

**Result.** The target appears in the target list, which has a search box. In the Observation Manager, click New package to start a package for the target.

## Slewing and tracking

**Goal.** Move the mount to a target and track the stars. A slew is a fast move of the mount to a new place in the sky.

**Requirements.**

- The mount is connected and Safe Mode is off. See [Telescope command permission](#telescope-command-permission).
- The target is in the list and has coordinates.
- Nothing blocks the mount's path.

**Steps.**

1. Open the Observatory Manager.
2. If the status header reads Parked, click UNPARK on the Controls tab of the Telescope Control panel.
3. Select the target in the Target List.
4. Click Slew to Target. The button is disabled, with a reason on hover, until a target is selected.
5. Watch RA and DEC in the status header move toward the target.
6. When the mount stops, click Tracking ON on the Controls tab of the Telescope Control panel.

**Result.** The status header reads Tracking, and RA and DEC stay steady.

A slew can also start from the Planetarium. Right-click an object on the sky map and choose Slew Telescope Here. The choice appears only when a mount is connected.

## Centering by plate solving

**Goal.** Point the mount exactly at a target. The app takes an image, matches its stars to a catalog (plate solving), and corrects the pointing.

**Requirements.**

- Safe Mode is off and the camera is connected.
- Plate solving is configured. In Settings > Processing, enter an astrometry.net API Key, or install a local solver.
- A target with coordinates is selected in the Target List.

**Steps.**

1. Open the Observatory Manager and select the target.
2. Click Start Alignment in the Telescope Control panel.
3. Read the Alignment Status table. Each row is one round. The symbol shows the state: ⟳ solving, ✓ aligned, ⚠ warning, ✗ failed. dRA and dDEC show the pointing error in arcseconds.
4. Wait for ✓. A run makes at most 10 rounds.
5. To stop early, click Stop Alignment.

**Result.** The last row shows ✓ and small dRA and dDEC values. The Alignment tab of the Telescope Control panel holds Accuracy and Settle. Alignment start takes only the target, so no exposure field exists.

## Manual mount movement

**Goal.** Move the mount in small steps, for example to place a star in the middle of the frame.

**Requirements.** The mount is connected and unparked, and Safe Mode is off.

**Steps.**

1. Open the Observatory Manager and find the Manual Guide panel.
2. Drag the Slew Speed slider. The four steps, from Min to Max, are Guide, Centering, Find and Max. Use a slow step for small moves.
3. Press and hold an arrow button. The mount moves while the button is held.
4. Release the button. The mount stops.
5. Click STOP if the mount keeps moving.

**Result.** The mount moves only while a button is held.

## Parking and emergency stop

**Goal.** Put the mount in its safe parked position, or stop all motion at once.

**Requirements.** For a normal park, the mount is connected and Safe Mode is off.

**Steps.**

1. To park, open the Observatory Manager and click PARK on the Controls tab of the Telescope Control panel.
2. Wait until the status header reads Parked.
3. To unpark, click UNPARK.
4. To halt a move at once, click STOP in the Manual Guide panel.
5. If the main window is not in front, click the Astrometrics icon in the system tray and click Park in the menu.

**Result.** The mount stops or parks. If the tray Park fails, an error message instructs a manual park, which must be done at once.

## Filter and focus

The Observatory Manager has no Filter Wheel or Focuser panel. Ekos moves both. Change the filter and run the focus routine in KStars/Ekos. The filter chosen for each row of an observation package must match a filter that the wheel holds (Settings > Observatory > Available Filters).

## Guiding check

**Goal.** Check how well the mount holds a star in place during an exposure. Guiding is a loop that measures small tracking errors and corrects them.

**Requirements.**

- Guiding is running. To start it from the app, open the Guiding tab of the Telescope Control panel, type an Exposure (s) and a Gain, and click Start Guiding. Click Stop Guiding to end it. A toast reports a failed start. These buttons are disabled while Ekos is in control; start guiding in the guiding program, such as PHD2 or KStars/Ekos.
- Samples are arriving from the guiding program.

**Steps.**

1. Open the Observatory Manager and find the Guiding Trends panel.
2. Tick or clear dRA, dDEC, SNR, RMS and Pulses to choose the lines. dRA and dDEC are the errors in right ascension and declination.
3. Drag the History slider to show 10 to 100 points.
4. Read the Guiding Target panel, which plots dRA against dDEC.

**Result.** Points near the center of Guiding Target and flat lines in Guiding Trends indicate good guiding. Long drifts away from the center indicate that the mount is not holding the star.

## Test frame

**Goal.** Take one frame with chosen settings to check focus, framing or exposure.

**Requirements.** The camera is connected, Safe Mode is off, and the correct filter is in place.

**Steps.**

1. Open the Observation Manager. Choose New package, search for the target and select it. The package opens in the editor.
2. In the Image Planner, set Type to Light.
3. Set Filter and Exposure. Exposure is in seconds.
4. Click Test Image.
5. Wait for the message Test frame capture started.
6. In the Last Image panel, use the button to switch between the linear and the stretched view.

**Result.** The Last Image panel shows the new frame when the exposure ends.

## Capture sequence planning

**Goal.** Write the exposures for a target as an observation package, and place the package in tonight's session.

**Requirements.** The frame type, filter, exposure time and number of frames are known. Ekos runs the night, so set up the same session in Ekos.

**Steps.**

1. Open the Observation Manager. In the Observation Packages panel, click New package, search for the target and select it. Alternatively, click the target's row in Visible Targets, or choose Add to observation package on the target's card in the Planetarium. A target that already has a planned or suggested package opens that package.
2. To start from a suggestion, open the Suggested tab and click its card.
3. In the Image Planner, set Type, Count, Filter, Exposure and Delay. Delay is the pause between frames, in seconds.
4. Click Add to List. The row appears in the Image List.
5. Repeat steps 3 and 4 for each filter or exposure length.
6. Optional: use Dither Settings to shift the pointing between frames.
7. Check the Image List. Use the pencil on a row to edit it, or × to remove it.
8. Click Add to Sequence. A card for the package appears in the Execution Queue, and the package moves to the Planned tab.
9. To change the order of cards, drag a card. To change a package, click the pencil on its card, edit the rows, and click Modify.

**Result.** The Execution Queue lists tonight's packages in order. During the night, each card shows the number of frames received, for example 12 of 20 frames. The package moves to the Complete tab when enough good frames have arrived.

## Queue execution

**Goal.** Run the queued frames with the app's own sequencer.

**Requirements.** The mount and camera are connected, Safe Mode is off, and the mount is unparked. Ekos is the normal way to run a night. Use this procedure only when Ekos is not capturing. While Ekos controls the equipment, Start Imaging Session and Test Image are disabled. The Why unavailable? button beside them gives the reason.

**Steps.**

1. Add the packages to the session as in [Capture sequence planning](#capture-sequence-planning).
2. Click Start Imaging Session.
3. Watch the Last Image panel, which updates after each frame.

**Result.** The queue runs card by card. Pause Session stops the queue after the package being imaged and keeps the rest; Start Imaging Session continues it. Stop Session asks for confirmation, then skips the packages not yet imaged and closes the session. Neither button stops the mount or the guider. To halt the mount at once, click STOP in Manual Guide. An error message appears in the Execution Queue if a pause or stop is refused.

## Download captured frames

**Goal.** Copy the frames from the telescope's storage into the image library for processing.

**Requirements.**

- The telescope computer is reachable. Settings > Observatory > `Remote Pictures Path` points at the folder that holds the frames.
- A target row is highlighted in the Image Processing target list when the telescope has a folder with its name.

**Steps.**

1. Open the Observatory Manager and select the target in the Target List.
2. At the bottom left of the Target List, next to Add Target and Slew to Target, click Download Frames. When auto-download is on, new frames also download automatically after each exposure. Guide logs also download automatically, every few minutes during imaging and once more after imaging stops.
3. In the Ingest From Telescope dialog, check Target Name. Check that Files Found shows a number.
4. In the File Selection list, keep the wanted files ticked. Click Refresh if more files are expected.
5. Click Start Ingestion.
6. Watch Ingest Status. When it reads completed, the dialog closes.

**Result.** The frames appear in the File Browser for the target. For dark, bias and flat frames, use the name Calibration and the buttons Dark Only, Bias Only and Flat Only.

## Related pages

- [User manual](User_Manual.md)
- [Image processing tutorial](Image_Processing_and_Analysis_Tutorial.md)
- [First session](../../Getting_Started.md)
- [Introduction to the pipelines](../../introduction/index.md)
