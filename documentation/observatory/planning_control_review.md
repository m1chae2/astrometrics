# Monitoring, control and planning

An observing night has three parts: running the equipment, deciding what to image, and judging how the night went. The observatory library watches and commands the telescope and cameras, plans the night, and measures how the equipment did so that the next night can be better. An observation is one target, planned and photographed: which filters, how long each exposure lasts, how many frames, how the camera is framed, and which frames came in. An observation schedule is the ordered list of observations for one night. This page explains monitoring the equipment, controlling it, planning a night, and the performance of the equipment.

## Monitoring

### Equipment connection

The reference equipment is a ZWO ASI 533MM Pro camera, a ZWO EFW Mini filter wheel, a ZWO EAF focuser, a Sky-Watcher Star Adventurer GTI mount and an ASI120MC-S guide camera. The app reaches the equipment through INDI, the open standard for communication between software and astronomy hardware. [KStars](https://kstars-docs.kde.org/en/user_manual/) is an INDI client, and Ekos is its imaging module. Ekos can work through a whole night's schedule by itself. While the app may not command the equipment, it only monitors, and controls that send a command to a device are grayed out. A Why unavailable? button in the title bar of the panel gives the reason.

1. Open Settings, then the Observatory tab.
2. Under Telescope Connection, enter the computer name or address of the INDI server in Mount Hostname and its port in INDI Port. INDI servers often use 7624.
3. Click Save, then open the Observatory Manager. The Devices panel lists the devices. If it reads No devices connected., check the host name, the port and the server.

Reading the status never switches a device on. To switch a device on, select it in the Devices panel and turn on CONNECT in its settings, or do it in the program that runs the telescope, such as Ekos.

When the telescope computer has been switched on, the app opens Ekos and connects the equipment by itself, once. It then connects the camera and mount of PHD2, the guiding program. It waits if the clock of the telescope computer is wrong, and it never undoes a disconnect of yours.

## Control

### Telescope command permission

The app may move the mount and run the camera. There is no switch for this. The limits on where the telescope may point, the check against the Sun and the park position always apply.

A script can tell the observatory library to only monitor and compute, which is called Safe Mode. The app takes command again the next time it starts.

### Running the equipment

Control commands and reads the devices. The library points and parks the mount, corrects pointing by matching images to a star catalog, takes exposures, turns the filter wheel, moves the focuser and reads guiding. It carries out the observations of a night's schedule and copies frames from the telescope computer into the library.

In the desktop app, these steps are on the Observatory Manager and the Observation Manager:

- **Slew.** A new target is added by its name with Add Target in the Observation Manager. In the Observatory Manager, pick the target on the Mount tab of the Telescope Control panel and click Slew to Target, which also releases a parked mount. Then click Tracking ON. For a place that is not a target, type its coordinates on the Manual tab and click Slew to Coordinates. The app never points the telescope below 2 degrees above the horizon, and it refuses a move that it cannot check, with a message that says why. Park parks the mount, and STOP on the Manual tab of the Telescope Control panel halts a move at once.
- **Centering.** Start Alignment, on the Mount tab of the Telescope Control panel, has Ekos take an image, plate solve it and correct the pointing until the target is near enough. Each row of the table on the Alignment tab of the Alignment and Guiding panel is one round, with the pointing error in arcseconds.
- **Guiding.** PHD2 or Ekos does the guiding. Start Guiding and Stop Guiding, on the Mount tab of the Telescope Control panel, start and stop it, and the app follows guiding started elsewhere. In the Guiding Trends panel and the Guiding target tab of the Alignment and Guiding panel, points near the center and flat lines indicate good guiding. The Guiding section of the Limits tab of the Telescope Control panel holds the exposure and gain of the guide camera. Some mounts have slack in their gears, so after a move to the east the telescope stands still for a few minutes while the motor turns through the gap. When the settings file holds the size of that gap, the telescope computer closes it each time guiding starts, and after a centering.
- **Capture.** Test Image takes one frame and Start runs the Observation Schedule. Pause holds the session and Next target goes on to the following one. Stop ends the exposure at once while tracking goes on, and Park also parks the mount.
- **Download.** The app normally copies new frames into the library by itself. For anything it missed, Download Frames in the Calibration Library panel opens a dialog of the same name, which copies the ticked frames from the folder named by Remote Pictures Path in Settings. For dark, bias and flat frames, use the target name Calibration.

:::{admonition} In Python
:class: python-call

- `Wayfinder()` opens the observatory library. While the app is open, control the telescope through `app.wayfinder` instead ([Working with the running app](../api/using_the_libraries.md#working-with-the-running-app)).
- {py:meth}`wayfinder.observatory.get_status(parts=["mount"]) <wayfindinglib.api.observatory.observatory.Observatory.get_status>` reads what the equipment is doing. Leave `parts` out to read everything.
- `wayfinder.observatory` also holds the commands, in six groups: `mount`, `imaging`, `guiding`, `safety`, `equipment` and `remote`.
- {py:meth}`wayfinder.observatory.equipment.update_settings <wayfindinglib.api.observatory.equipment.EquipmentControl.update_settings>` changes the pointing limits and the blocked parts of the sky. The meridian flip is set in Ekos.
- {py:meth}`wayfinder.observatory.start(schedule) <wayfindinglib.api.observatory.observatory.Observatory.start>` takes the observations of tonight's schedule. When KStars is open on the telescope computer, its scheduler carries out the schedule, so the work goes on if the connection drops, and the call returns as soon as the telescope has the plan. `wayfinder.observatory.pause()` pauses after the current picture, `wayfinder.observatory.skip()` ends the current target and goes on with the next, `wayfinder.observatory.stop()` ends the night at once, and `stop(park=True)` also parks the telescope.
- The [telescope control notebook](../notebooks/wayfinding/control/telescope_control.ipynb) runs these calls.
:::

## Planning

Planning decides what to image and when. A target name is looked up in the library, then in the catalogs of stars and other objects on your computer, and only then in the online SIMBAD database. If SIMBAD does not answer, the app says so. The library computes when the target is high enough in the sky. The library also suggests observations. Each says which exposures to take, why, and how much of the noise one more hour would remove. The most useful come first.

Noise has two parts. Random noise falls as exposure time is added: four times the exposure halves it. The other part is the same in every frame, so more time does not remove it. The library compares the noise of a stack with the noise its frames should give, and the excess is the part that stays. A stack reaches its exposure target when one more hour would make faint stars less than 5% clearer. A suggestion asks for the time to that target, at most 3 hours and what fits in the night. When the part that stays is most of the noise and the stack is past its target, the advice is to check the [flats and darks](../basics/images_and_calibration.md#calibration-frames). When that part is not known, the forecast is marked as the best case. Only stacks made with the setup in use count. Stars are left out, and so are targets that are too low that night or planned already.

A night has one schedule, and a target may be in it more than once.

In the desktop app, click Add Target in the Observations panel of the Observation Manager and select the target. In the Image Planner, set Type, Count, Filter, Exposure and Delay, the pause between frames, then click Add to List for each filter or exposure length. Add places the observation in the Observation Schedule, where cards can be dragged into order. An observation is complete when every planned frame has arrived and was kept. When Ekos photographs a target without a plan, that night gets an observation too.

:::{admonition} In Python
:class: python-call

- {py:meth}`wayfinder.planner.sky.get_visibility([target], until=...) <wayfindinglib.api.planner.sky.PlannerSky.get_visibility>` reports when a target is above the horizon and within the telescope's altitude limits.
- {py:meth}`wayfinder.planner.suggest(night) <wayfindinglib.api.planner.Planner.suggest>` suggests what to photograph, and groups what fits into the night.
- {py:class}`wayfinder.planner.observations <wayfindinglib.api.planner.observations.PlannerObservations>` plans targets and lists what was planned and photographed.
- {py:class}`wayfinder.planner.schedules <wayfindinglib.api.planner.schedules.PlannerSchedules>` puts observations in the schedule of a night.
:::

## Equipment performance

The performance of a night says how the equipment did: how well the mount was guided and pointed, how far the focus temperature changed, and how much time passed without an exposure. Each value covers a whole night, or only the exposures of one observation. A value that was not measured is left empty. Notes name what stood out, such as many cancelled exposures. The results of a finished night are kept in the library, so the next program that asks reads them at once. They are worked out again after a change of the recorded data, the equipment settings or the method. A new night counts as such a change, because the limits rest on all the nights there are. The night in progress is not kept. A night is judged only against earlier nights, and missing data is reported as not enough data, never as a pass. How good the pictures are is measured for each frame and stack, as [Quality checks](../introduction/judging_quality.md) explains. The desktop app shows the main values and the guiding of a past night in the [Observatory Manager](../user_interface/manual/observatory_manager.md#past-night-view). The rest is read from Python.

:::{admonition} In Python
:class: python-call

- {py:meth}`wayfinder.observatory.performance.query() <wayfindinglib.api.observatory.performance.EquipmentPerformance.query>` says how the equipment did on each night, and `observation.performance` during one observation.
- {py:meth}`wayfinder.observatory.performance.get_limits() <wayfindinglib.api.observatory.performance.EquipmentPerformance.get_limits>` says what the equipment normally manages.
:::

## Results

Control produces status for the mount, camera, guiding and safety, and the frames of each capture run. Planning produces observations, schedules, visibility reports and suggestions. The performance of the equipment is worked out for each night and each observation.

## Summary

- The observatory library monitors and controls the equipment, plans the night and says how the equipment did.
- The app connects to equipment through INDI and may command it, within its safety limits.
- A night is judged only against earlier nights, and missing data is reported as not enough data.

## Sections

- [Observatory Manager](../user_interface/manual/observatory_manager.md)
- [Observation Manager](../user_interface/manual/observation_manager.md)
- [Settings](../user_interface/manual/settings.md#observatory-tab)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
