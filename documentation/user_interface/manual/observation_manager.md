# Observation Manager

![Observation Manager](../user_guides/assets/observation_manager.png)

The Observation Manager plans imaging. An observation is one target, planned and photographed: a list of exposure rows, the dither setting, the framing sent from the [Planetarium](planetarium.md), and later the pictures that came in. An observation package is the ordered list of observations for one night. The view lists the observations, edits one at a time, puts observations in tonight's package and shows the progress of the night. A night that [Ekos](../../observatory/planning_control_review.md#equipment-connection) runs must also be set up in Ekos, because the app does not send its plan to Ekos. This page describes the layout of the Observation Manager, the Execution Queue, the Observations panel, the editor, the Visible Targets table and the related settings.

## Layout

The Execution Queue runs across the top. Below it, the left column holds the Observations panel, the center holds the editor and the right column holds Visible Targets. In the editor, the Image Planner (Exposures and Dither tabs) is on the left with the Image List below it, and Last Image is on the right. The editor shows one observation, the one picked in the Observations panel or in the Execution Queue.

## Execution Queue

| Control | Action |
| --- | --- |
| Queue cards | One card for each observation in tonight's package, in order. A card shows the target name, the total exposure time, the status and the frame progress. A click shows the observation in the editor. Drag cards to reorder. × takes an observation out after confirmation, and it stays in the list as Planned. A card that has pictures cannot be edited or taken out |
| Status | A chip on each card: Planned, Imaging now, Waiting for download, Complete or Incomplete. Waiting for download means that all pictures are taken but still on the telescope computer. A progress bar reads, for example, 12 of 20 frames. An incomplete card says why. The status is counted from the frames that have arrived in the library, so it is right whether the app or Ekos runs the night |
| Start Imaging Session | Takes tonight's observations in order with the app's own sequencer. Only the exposures that are missing are taken. If a weather sensor reports a danger, no pictures are taken. Without a weather sensor the app does not know the weather, so watch the sky yourself. An observation that cannot be taken, for example because the target is too low, becomes incomplete with the reason on its card, and the next one starts. It is grayed out while Ekos controls the equipment and when nothing is planned |
| Pause Session | Ends the run after the observation being taken. Start Imaging Session goes on with the rest. Not shown while Ekos controls the equipment |
| Stop Session | Asks how to stop. Stop Exposures ends the exposure and the run at once, while tracking and guiding go on. A move to the next target is stopped where it is. Park Telescope also stops the guiding, PHD2's too, and parks the mount. If the app cannot tell that parking is safe, it stops the mount where it is and says why. What was not taken stays planned. Not shown while Ekos controls the equipment |

### The same target twice

A target can be in tonight's package more than once, for example early in the night and again after another target. Each time is an observation of its own, with its own card and its own frames:

- Frames that the app takes count for the observation it was working on.
- Frames from Ekos fill the first observation of the target that still needs frames like them, and then the next.
- A frame that is set aside later stays with its observation, so the other counts do not change.

For example, the package holds M 106 with 20 frames, then M 57, then M 106 again with 20 frames. Ekos takes 20 frames of M 106, then M 57, then 12 more of M 106. The first card is complete. The second shows 12 of 20 frames and is incomplete in the morning.

## Observations panel

| Control | Action |
| --- | --- |
| Observations and Complete tabs | Two lists, each with a count. Observations holds your plans first and then the suggestions, each with a label: Planned or Suggested. Planned observations are the ones you made or accepted. Suggested observations come from the library, with the exposures to take tonight. The target that an hour helps most is first. Targets that are too low tonight, planned already or not helped by more time are left out. Complete lists the nights that were photographed, newest first, also when Ekos ran them without a plan. A night that is missing exposures has an Incomplete label |
| New Observation | Opens a search box over the targets in the library. Selecting a target opens its planned or suggested observation. A target with neither is planned, with no exposures yet |
| Add Target | Opens the [Add New Target dialog](window.md#add-new-target-dialog), for a target not yet in the library |
| Refresh suggestions | At the top of the Observations tab. Asks the library to work out the suggestions for tonight again |
| Observation card | Shows the target name, the night if it has one, and the total exposure time: planned, suggested or, for a past night, taken. The arrow on a suggested card opens the reason below, with the exposure to add, and closes it again |
| ✕ and Undo | The ✕ on a suggested card hides the suggestion until the stack of the target changes. Undo brings it back |
| Plan Again | On a complete card. Plans the target again with the same exposures |

## Editor

| Control | Action |
| --- | --- |
| Image Planner: Type | Light, Dark, Flat or Bias |
| Exposures tab | Count, Filter, Exposure and Delay: the number of frames, the filter, the exposure time in seconds and the pause between frames in seconds. The Filter list holds the filters listed under Available Filters in the Observatory tab of Settings |
| Add to List | Adds the row to the observation. While a row is edited, the buttons read Update and Cancel |
| Test Image | Takes one frame with the current Type, Exposure and Filter. Last Image shows it. It is grayed out while Ekos controls the equipment |
| Dither tab | Dither shifts the pointing slightly between frames. Dither between frames turns it on. Every sets the number of frames between shifts, and Scale sets the size of the shift in pixels |
| Image List | Lists the rows with #, Type, Count, Exposure, Delay and Filter, and a pencil and an × that edit and remove a row |
| Add to Tonight | In the Image List title bar. Adds the observation to the end of tonight's package. If it is already in a night's package, the target is planned again with the same exposures and added |
| Delete Observation | In the Image List title bar. Asks for confirmation and cannot be undone |
| Last Image | Shows the newest captured frame. A button switches between the linear and the stretched view |

The plan of an observation is fixed once it has pictures. The Image Planner then says so and offers Plan Again.

## Visible Targets

A table with Target, Alt, Az and Until (UTC) for the targets now above the horizon. Until (UTC) is the time of day when the target sets, or Circumpolar. A click on a row opens or plans that target, as New Observation does.

## Related settings

- [Available Filters](settings.md#observatory-tab)

## Summary

- The Observation Manager plans imaging with observations and one package for each night.
- The Observations panel lists them, and the editor changes one at a time.
- A target can be photographed twice in a night, and each observation keeps its own frames.
- The Execution Queue shows the progress of the night.
- Visible Targets lists the targets now above the horizon.

## Sections

- [Window and views](window.md)
- [Planetarium](planetarium.md)
- [Observatory Manager](observatory_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
