# Observatory control guide

This guide gives independent procedures for operating a telescope from the app. The [Observatory Manager](../manual/observatory_manager.md) page describes every control.

INDI is the open standard for communication between software and astronomy hardware. [KStars](https://kstars-docs.kde.org/en/user_manual/) is an INDI client, and Ekos is its imaging module. Ekos suits a full automated night and, when it captures the frames, the app only monitors. While Ekos is in control, controls that send a command to a device are grayed out, and a Why unavailable? button in the title bar of the panel gives the reason.

![Observatory Manager](assets/observatory_manager.png)

## INDI device connection

Requirements: a running INDI server and its computer name or address and port.

1. Click the Open settings button at the left of the status header and open the Observatory tab.
2. Under Telescope Connection, type the computer name or address in Mount Hostname and the port in INDI Port. INDI servers often use 7624.
3. Click Save.
4. Click the mode button in the status header and choose Observatory Manager. The Devices panel lists the devices.

If the Devices panel reads No INDI devices connected., check the host name, the port and the server.

**Controls.** [Settings](../manual/settings.md#observatory-tab)

## Telescope command permission

The app starts in Safe Mode, in which it only monitors and computes. Turn Safe Mode off so that the app may move the mount and run the camera.

1. Open the Observatory tab of the settings.
2. Under Safety, tick Allow Telescope Commands (Disable Safe Mode).
3. The message Controller mode enabled confirms the change.

The setting acts at once. Clearing the box restores Safe Mode.

**Controls.** [Settings](../manual/settings.md#observatory-tab)

## Target creation

A slew needs the right ascension (RA) and declination (Dec) of the target, which are its sky coordinates.

1. Click Add Target under the Target List of the Observatory Manager.
2. Type the Target Name, for example M42, and the RA and DEC, for example 05h 35m 17s and -05d 23m 28s.
3. Click the add button.

**Controls.** [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Slewing, parking and stopping

A slew is a fast move of the mount to a new place in the sky. The mount must be connected and Safe Mode off.

1. On the Controls tab of the Telescope Control panel, click UNPARK if the status header reads Parked.
2. Select the target in the Target List and click Slew to Target.
3. When the mount stops, click Tracking ON on the Controls tab.

To park, click PARK on the Controls tab. To halt a move at once, click STOP in the Manual Guide panel.

**Controls.** [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Centering by plate solving

Plate solving matches the stars of an image to a catalog to find where the mount points. Safe Mode must be off and the camera connected. The solver is set up in the [Processing tab](../manual/settings.md#processing-tab) of Settings.

1. Select the target in the Target List and click Start Alignment in the Telescope Control panel.
2. Read the Alignment Status table. Each row is one round, marked as solving, aligned, in warning or failed. dRA and dDEC show the pointing error in arcsec.

**Controls.** [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Guiding check

Guiding measures small tracking errors and corrects them. To start it, open the Guiding tab of the Telescope Control panel, type an Exposure (s) and a Gain, and click Start Guiding.

1. In the Guiding Trends panel, tick or clear dRA, dDEC, SNR, RMS and Pulses to choose the lines.
2. Read the Guiding Target panel, which plots dRA against dDEC.

Points near the center and flat lines indicate good guiding. Long drifts mean that the mount is not holding the star.

**Controls.** [Observatory Manager](../manual/observatory_manager.md#guiding-panels)

## Capture sequence planning

An observation package lists the exposures for one target.

1. In the Observation Packages panel of the Observation Manager, click New package, search for the target and select it.
2. In the Image Planner, set Type, Count, Filter, Exposure and Delay. Delay is the pause between frames.
3. Click Add to List. Repeat for each filter or exposure length.
4. Click Add to Sequence. A card for the package appears in the Execution Queue. Drag cards to change the order.

The package moves to the Complete tab when enough good frames have arrived.

**Controls.** [Observation Manager](../manual/observation_manager.md#package-editor)

## Queue execution

Use the sequencer of the app only when Ekos is not capturing. While Ekos controls the equipment, Start Imaging Session and Test Image are grayed out. The mount and camera must be connected and unparked.

1. Add the packages as in [Capture sequence planning](#capture-sequence-planning).
2. To test first, set Type to Light in the Image Planner and click Test Image.
3. Click Start Imaging Session and watch the Last Image panel.

Pause Session stops the queue after the current package, and Start Imaging Session continues it. Stop Session closes the session. Neither stops the mount or the guider.

**Controls.** [Observation Manager](../manual/observation_manager.md#execution-queue)

## Download captured frames

This procedure copies frames from the telescope computer into the image library. The Remote Pictures Path setting in Settings must point at the folder that holds the frames.

1. Select the target in the Target List and click Download Frames.
2. In the Ingest From Telescope dialog, keep the wanted files ticked.
3. Click Start Ingestion.

The frames appear in the File Browser. For dark, bias and flat frames, use the name Calibration and the buttons Dark Only, Bias Only and Flat Only.

**Controls.** [Observatory Manager](../manual/observatory_manager.md#target-and-telescope-controls)

## Related pages

- [Observatory Manager](../manual/observatory_manager.md)
- [Stacking images](../../tutorials/stacking_images.md)
- [First session](../../Getting_Started.md)
- [Planning, control and night review](../../observatory/planning_control_review.md)
