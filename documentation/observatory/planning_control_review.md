# Planning, control and night review

An observing night has three parts: deciding what to image, running the equipment, and judging how the night went. The observatory library covers all three. It plans the night, commands the telescope and cameras, and reviews the result so that the next night can be better. The reference equipment is a ZWO ASI 533MM Pro camera, an EFW Mini filter wheel, an EAF focuser, a Sky-Watcher Star Adventurer GTI mount and an ASI120MC-S guide camera. The [observatory control guide](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md) describes how the app connects to this equipment.

## Process

### Planning

Planning decides what to image and when. A target name is looked up in an online database, and the library computes when the target is high enough in the sky. A package is the plan for one target: which filters, how long each exposure lasts, how many frames, and how the camera is framed. An observing session is the planned, ordered list of packages for one night. The library suggests packages from gaps in the data already collected and ranks targets for tonight by how much one more hour would reduce noise.

:::{admonition} In Python
:class: python-call

- `Wayfinder()` opens the observatory library.
- {py:meth}`wayfinder.planning.sky.get_visibility([target], until=...) <wayfindinglib.api.planning.sky.PlanningSky.get_visibility>` reports when a target is above the horizon.
- {py:meth}`wayfinder.planning.sky.get_tonight_advice() <wayfindinglib.api.planning.sky.PlanningSky.get_tonight_advice>` ranks the targets for the coming hour.
- {py:attr}`wayfinder.planning.packages <wayfindinglib.ObservationPlanning.packages>` and {py:attr}`wayfinder.planning.sessions <wayfindinglib.ObservationPlanning.sessions>` create and edit packages and observing sessions.
- The [night planning notebook](../notebooks/wayfinding/planning/night_planning.ipynb) runs these calls.
:::

### Control

Control commands and reads the devices. The library points and parks the mount, corrects pointing by matching images to a star catalog, takes exposures, turns the filter wheel, moves the focuser and reads guiding. It runs the packages of an observing session, handles a meridian flip, which is the mount turning over as a target crosses the north-south line, and copies frames from the telescope computer into the library.

:::{admonition} In Python
:class: python-call

- {py:class}`wayfinder.control <wayfindinglib.ObservatoryControl>` holds the mount, imaging, guiding, safety and remote parts.
- {py:meth}`wayfinder.execution.run <wayfindinglib.ObservationExecution.run>` runs an observing session.
- The [telescope control notebook](../notebooks/wayfinding/control/telescope_control.ipynb) runs these calls.
:::

### Night review

Review judges the night from the stored data. The library analyzes guiding, capture and sky conditions, and measures how much light each frame lost to clouds, a bright sky or low altitude. Each finding is a statement, such as a warning about frames already taken or a recommendation for the next action. Findings are calculated on request and are not stored.

:::{admonition} In Python
:class: python-call

- {py:class}`wayfinder.review <wayfindinglib.ObservationReview>` reads the quality statements for past nights.
:::

## Results

Planning produces packages, sessions, visibility reports and the ranking for tonight. Control produces status for the mount, camera, guiding and safety, and the frames of each capture run. Review produces quality statements for guiding, capture and sky.

In the desktop app, the Observatory Manager holds the Target List, Telescope Control, Manual Guide, Guiding Trends and Calibration Library panels. The Observation Manager holds the Observation Packages panel, the Image Planner, the Execution Queue and Visible Targets. The Stellar Analysis panel shows quality statements for a star.

## Safety

The app sends no commands to the equipment until Allow Telescope Commands is ticked in Settings, as the [observatory control guide](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md#telescope-command-permission) describes. Every device action is checked against this rule first. A night is judged only against earlier nights, and missing data is reported as not enough data, never as a pass.

## Related pages

- [Observatory control guide](../user_interface/user_guides/Observatory_Control_and_Automation_Guide.md)
- [Quality checks](../introduction/judging_quality.md)
- [Stacking](../pipelines/stacking.md)
- [Using the libraries](../api/using_the_libraries.md)
