# Planning, control and night review

An observing night has three parts: deciding what to image, running the equipment, and judging how the night went. This library covers all three. It plans the night, commands the telescope and cameras, and reviews the result so the next night can be better. The reference equipment is a ZWO ASI 533MM Pro camera, an EFW Mini filter wheel, an EAF focuser, a Sky-Watcher Star Adventurer GTI mount and an ASI120MC-S guide camera. The library works through KStars/Ekos and INDI, an open protocol that lets software talk to astronomy hardware, and reads guide data from PHD2, a guiding program.

## Process

### Planning

Planning decides what to image and when. A target name is looked up in an online database, and the library computes when the target is high enough in the sky. A package is the plan for one target: which filters, how long each exposure lasts, how many frames, and how the camera is framed. A session is the ordered list of packages for one night. The library suggests packages from gaps in the data already collected and ranks targets for tonight by how much one more hour would reduce noise.

### Control

Control commands and reads the devices. The library points and parks the mount, corrects pointing by matching images to a star catalog, takes exposures, turns the filter wheel, moves the focuser and reads guiding. It runs a queue of packages, handles a meridian flip, which is the mount turning over as a target crosses the north-south line, and copies frames from the telescope computer into the library.

### Night review

Review judges the night from the stored data. Guiding, capture and sky conditions are each analyzed, and the library measures how much light each frame lost to clouds, a bright sky or low altitude. Each finding is a statement with its evidence and limit, such as a warning about frames already taken or a recommendation for the next action. Findings are calculated on request and are not stored, so they never become out of date.

## Results

Planning produces packages, sessions, visibility reports and the ranking for tonight. Control produces status for the mount, camera, guiding and safety, and the frames of each capture run. Review produces quality statements for guiding, capture and sky.

In the desktop app, the Observatory Manager holds the Session night menu, Targets panel, Telescope Control, Manual Guide, Guiding Trends and Calibration Library. The Observation Manager holds the Observation Packages library, the package editor, the Execution Queue and Visible Targets. Stellar Analysis shows quality statements for a star.

## Safety

The app starts in Safe Mode, which only watches the equipment. Commands are sent only after Allow Telescope Commands is ticked in Settings. Every device action is checked against this policy first. When PHD2 cannot be reached, guiding is estimated from the corrections sent to the mount, and the estimate is labeled. A night is judged only against earlier nights, and missing data is reported as not enough data, never as a pass.

## Python

The same work runs from Python. Here `target` is a target from the library, as on the [Stacking](../pipelines/stacking.md#python) page.

```python
from wayfindinglib import Wayfinder

wayfinder = Wayfinder()
report = wayfinder.planning.sky.get_visibility([target], until="2026-12-13T12:00:00")
ranking = wayfinder.planning.sky.get_tonight_advice()
```

The first call reports when a target is above the horizon. The second ranks the targets for the coming hour. The parts `wayfinder.control`, `wayfinder.execution` and `wayfinder.review` cover the devices, running a session and past nights.

The [Using the libraries](../api/using_the_libraries.md#night-planning-and-visibility) page describes these calls, and the [night planning notebook](../notebooks/wayfinding/planning/night_planning.ipynb) runs them on sample data.

## Related pages

- [Observatory control guide](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md)
- [Quality checks](../introduction/judging_quality.md)
- [Stacking](../pipelines/stacking.md)
- [Using the libraries](../api/using_the_libraries.md)
