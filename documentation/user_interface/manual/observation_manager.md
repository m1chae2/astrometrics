# Observation Manager

![Observation Manager](../user_guides/assets/observation_manager.png)

The Observation Manager plans imaging. An observation package is the plan for one target: a list of exposure rows, the dither setting and the framing sent from the [Planetarium](planetarium.md). An observing session is the ordered list of packages for one night. The view holds a library of packages, edits one package at a time, places packages in tonight's session and shows the progress of the night. A session that [Ekos](../../observatory/planning_control_review.md#equipment-connection) runs must also be set up in Ekos, because the app does not send its session to Ekos. This page describes the layout of the Observation Manager, the Execution Queue, the Observation Packages library, the package editor, the Visible Targets table and the related settings.

## Layout

The Execution Queue runs across the top. Below it, the left column holds the Observation Packages library, the center holds the package editor and the right column holds Visible Targets. In the editor, the Image Planner (Exposures and Dither tabs) is on the left with the Image List below it, and Last Image is on the right. One item is active at a time. Selecting a package in the library or a card in the Execution Queue clears the other selection.

## Execution Queue

| Control | Action |
| --- | --- |
| Queue cards | One card for each package in tonight's session, in order. A card shows the target name, total run time, run state and frame progress. A click loads the package into the editor. Drag cards to reorder. × removes a card after confirmation. |
| Run state | A chip on each card: Imaging now, Not imaging, Done, Partly done, Not run or Progress unknown. A progress bar reads, for example, 12 of 20 frames. The state is counted from the frames that have arrived in the library, so it is right whether the app or Ekos runs the queue |
| Start Imaging Session | Runs the queue with the app's own sequencer. It is grayed out while Ekos controls the equipment and when the queue is empty |
| Pause Session | Stops the queue after the package being imaged and keeps the rest. Start Imaging Session continues it |
| Stop Session | After confirmation, skips the packages not yet imaged and closes the session. It does not stop the mount or the guider |

## Observation Packages library

| Control | Action |
| --- | --- |
| Suggested, Planned and Complete tabs | Three lists, each with a count. Suggested packages come from the library, for the targets that gain most from more time tonight. Planned packages are those created or kept by the user. A package is Complete when enough good frames have arrived for all its rows |
| New package | Opens a search box over the targets in the library. Selecting a target opens its planned or suggested package. Only a target with neither gets a new, empty package |
| Add Target | Opens the [Add New Target dialog](window.md#add-new-target-dialog), for a target not yet in the library |
| Refresh suggestions | At the top of the Suggested tab. Asks the library to re-evaluate which targets need more frames |
| Package card | Shows the target name. A suggested card also shows a confidence chip: Measured, Partly measured or Tentative |
| Dismiss and Undo | On a suggested card. Dismiss hides the suggestion until the evidence behind it changes. |
| Reopen | On a complete card. Moves the package back to Planned, counting new frames only |
| Delete package | In the Image List title bar. Asks for confirmation and cannot be undone |

## Package editor

| Control | Action |
| --- | --- |
| Image Planner: Type | Light, Dark, Flat or Bias |
| Exposures tab | Count, Filter, Exposure and Delay: the number of frames, the filter, the exposure time in seconds and the pause between frames in seconds. The Filter list holds the filters listed under Available Filters in the Observatory tab of Settings |
| Add to List | Adds the row to the package. While a row is edited, the buttons read Update and Cancel |
| Test Image | Takes one frame with the current Type, Exposure and Filter. Last Image shows it. It is grayed out while Ekos controls the equipment |
| Dither tab | Dither shifts the pointing slightly between frames. Dither between frames turns it on. Every sets the number of frames between shifts, and Scale sets the size of the shift in pixels |
| Image List | Lists the package's rows with #, Type, Count, Exposure, Delay and Filter, and a pencil and an × that edit and remove a row |
| Add to Sequence | In the Image List title bar. Adds the edited package to the end of the Execution Queue. |
| Last Image | Shows the newest captured frame. A button switches between the linear and the stretched view |

## Visible Targets

A table with Target, Alt, Az and Until (UTC) for the targets now above the horizon. Until (UTC) is the time of day when the target sets, or Circumpolar. A click on a row opens the package of that target, as New package does.

## Related settings

- [Available Filters](settings.md#observatory-tab)

## Summary

- The Observation Manager plans imaging with observation packages and an observing session.
- The library holds the packages, and the editor changes one package at a time.
- The Execution Queue shows the progress of the night.
- Visible Targets lists the targets now above the horizon.

## Sections

- [Window and views](window.md)
- [Planetarium](planetarium.md)
- [Observatory Manager](observatory_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
