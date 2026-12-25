# Observation Manager

![Observation Manager](../user_guides/assets/observation_manager.png)

The Observation Manager plans imaging. An observation is one target, planned and photographed: a list of exposure rows, the dither setting, the framing sent from the [Planetarium](planetarium.md), and later the pictures that came in. An observation package is the ordered list of observations for one night. The view lists the observations, edits one at a time, puts observations in tonight's package and shows the progress of the night. When the [telescope computer](../../observatory/planning_control_review.md#equipment-connection) can run the night by itself, the app sends it the plan and watches. This page describes the layout of the Observation Manager, the Execution Queue, the Observations panel, the editor and the related settings.

## Layout

A usual night starts in the [Planetarium](planetarium.md), where you pick targets on the sky and add them to tonight's package. Then you fill in the exposures here and start the run.

The Execution Queue runs across the top. Below it, the left column holds the Observations panel and the rest holds the editor. In the editor, the Image Planner (Exposures and Dither tabs) is on the left with the Image List below it, and Last Image is on the right. The editor shows one observation, the one picked in the Observations panel or in the Execution Queue.

## Execution Queue

| Control | Action |
| --- | --- |
| Queue cards | One card for each observation in tonight's package, in order. A card shows the target name, the time left or No exposures, the status and the frame progress. A click shows the observation in the editor. Drag cards to reorder. × takes an observation out after confirmation, and it stays in the list as Planned. A card that has pictures cannot be edited or taken out. While a session runs or is paused, tonight's order and exposures cannot change: nothing is moved, edited, taken out or added |
| Status | A chip on each card: Planned, Running, Waiting for download, Done or Incomplete. A target that the night left behind says why in its place: Alignment failure, Focus failure, Guiding failure, Failed or Skipped. Start tries a failed target again, but not a skipped one; to take that one after all, add it to tonight again. Waiting for download means that all pictures are taken but still on the telescope computer. A progress bar reads, for example, 12 of 20 frames. It counts every picture taken, also one not downloaded yet. An incomplete card says why. The status is counted from the frames that have arrived in the library, so it is right whichever program runs the night |
| Card being imaged | In place of the progress bar, one line for each kind of exposure still to take, for example L 30 s: 4 of 10 · 3 min left. When more than four kinds are left, it shows three and counts the rest |
| Guiding, such as Guiding 0.60″ | On the card being imaged while guiding runs. The number is the guiding error in arcseconds. It turns yellow when the error is more than one pixel of the main camera on the sky |
| Too low or Too high before it is done | On the card being imaged when the target leaves the [altitude limits](observatory_manager.md#telescope-controls) before all its pictures can be taken, for example Too low 40 min before it is done |
| Time in the title bar | While a session runs, about when it will be done, for example Done about 2:40 AM. Otherwise, how long tonight's plan is, for example 6 h 10 min planned. A paired phone shows the same numbers |
| Start | Takes tonight's observations in order. Only the exposures that are missing are taken. After Pause it reads Resume. If a weather sensor reports a danger, no pictures are taken. Without a weather sensor the app does not know the weather, so watch the sky yourself |
| Pause | Holds the session after the picture being taken, and reads Pausing after this picture until then. When the app takes the pictures itself, it holds after the current observation |
| Next target | Ends the current target for good and goes on with the next one, after you confirm. The picture being taken is cut, and Start does not take the target again tonight. After the last target the session ends and the telescope parks. It works only while the telescope runs the night by itself |
| Stop | Ends the picture and the session at once, after you confirm. The telescope keeps following the sky. A move to the next target is stopped where it is. Pictures not yet taken stay planned |
| Park | Ends the session, stops the guiding and parks the telescope at once, without asking. If the session cannot be ended, the telescope is still told to park, and the strip says so. If the app cannot tell that parking is safe, it stops the telescope where it is and says why |

The same buttons are grayed out here and on a paired phone. While a session runs or is paused, every other control of the telescope and the camera is off, because going on after a pause does not align again. The mount STOP button also ends the session. If a session cannot start, the strip says why until the next Start.

### The session

A *session* is one run of tonight's package. A program on the telescope computer can run it by itself, so the night goes on if the connection drops. When no such program is open, the app takes the pictures itself. The chip on the card of the current target says what the telescope is doing, such as Moving, Aligning, Calibrating, Starting guiding or Taking pictures, and the card lists with the pictures taken of those planned and the time left. This computer does not go to sleep while a session runs.

The app sends each filter under the name the filter wheel gives it. A target whose filter the wheel does not have is not sent, and its card says so. If a picture comes back through another filter, the strip says so, and the picture does not count.

### Time left

The time left is clock time. It includes the exposures, the pauses between them, the downloads and the dithers. The app times each target's move, alignment and start of guiding, keeps those times, and adds them for each target still to come. The first target of a night counts its longer time, with the calibration of the guider. Focusing is left out. The times on the separate lines are rounded, so they may not add up to the total.

### The same target twice

A target can be in tonight's package more than once, for example early in the night and again after another target. Each time is an observation of its own, with its own card and its own frames:

- Frames that the app takes count for the observation it was working on.
- Frames from a night run on the telescope fill the first observation of the target that still needs frames like them, and then the next.
- A frame that is set aside later stays with its observation, so the other counts do not change.

For example, the package holds M 106 with 20 frames, then M 57, then M 106 again with 20 frames. The telescope takes 20 frames of M 106, then M 57, then 12 more of M 106. The first card is complete. The second shows 12 of 20 frames and is incomplete in the morning.

## Observations panel

| Control | Action |
| --- | --- |
| Observations and Complete tabs | Two lists, each with a count. Observations holds your plans first and then the suggestions. A plan has a label such as Planned. A suggestion has an arrow and a ✕ in place of a label. Planned observations are the ones you made or accepted. Suggested observations come from the library, with the exposures to take tonight. The target that an hour helps most is first. Targets that are too low tonight, planned already or not helped by more time are left out. Complete lists the nights that were photographed, newest first, also when they were taken without a plan. A night that is missing exposures has an Incomplete label |
| New Observation | Opens a search box over the targets in the library. Selecting a target opens its planned or suggested observation. A target with neither is planned, with no exposures yet |
| Add Target | Opens the [Add New Target dialog](window.md#add-new-target-dialog), for a target not yet in the library |
| Refresh | Beside the tabs while Observations is shown. Asks the library to work out the suggestions for tonight again |
| Observation card | Shows the target name, the night if it has one, and the total exposure time: planned, suggested or, for a past night, taken. A past night also shows how many frames were taken and how many of them were set aside, for example 121 frames, 1 set aside. The arrow on a suggested card opens the reason below, with the exposure to add, and closes it again |
| Time window | On a card of the Observations tab. Says when the target is within the [altitude limits](observatory_manager.md#telescope-controls), in your local time: Until 2:50 AM, From 9:15 PM, Up all night, Too low all night or Too high all night. It looks 24 hours ahead. The hour angle limit is not counted |
| ✕ and Undo | The ✕ on a suggested card hides the suggestion until the stack of the target changes. Undo brings it back |
| Add | On a card of the Observations tab. Adds the observation to the end of tonight's package without opening it. A card that is in the package shows Tonight. A card with nothing to take shows No exposures, and can be added too, so you can fill in the exposures later |
| Plan Again | On a complete card. Plans the target again with the same exposures |

## Editor

| Control | Action |
| --- | --- |
| Image Planner: Type | Light, Dark, Flat or Bias |
| Exposures tab | Count, Filter, Exposure and Delay: the number of frames, the filter, the exposure time in seconds and the pause between frames in seconds. The Filter list holds the filters listed under Available Filters in the Observatory tab of Settings |
| Add to List | Adds the row to the observation. While a row is edited, the buttons read Update and Cancel |
| Test Image | Takes one frame with the current Type, Exposure and Filter. Last Image shows it. It is grayed out while a session runs or is paused, and while another program controls the equipment |
| Dither tab | Dither shifts the pointing slightly between frames. Dither between frames turns it on. Every sets the number of frames between shifts, and Scale sets the size of the shift in pixels |
| Image List | Lists the rows with #, Type, Count, Exposure, Delay and Filter, and a pencil and an × that edit and remove a row |
| Add to Tonight | In the Image List title bar. Adds the observation to the end of tonight's package, with or without exposures. If it is already in an earlier night's package, the target is planned again with the same exposures and added |
| Delete Observation | In the Image List title bar. Asks for confirmation and cannot be undone |
| Last Image | Shows the newest captured frame, with its target, filter, exposure and age underneath. The list in its title bar switches between Linear and Auto Stretch |

The plan of an observation is fixed once it has pictures. The Image Planner then says so, offers Plan Again and shows how many frames were taken.

## Related settings

- [Available Filters](settings.md#observatory-tab)

## Summary

- The Observation Manager plans imaging with observations and one package for each night.
- The Observations panel lists them, and the editor changes one at a time.
- A target can be photographed twice in a night, and each observation keeps its own frames.
- The Execution Queue shows the progress of the night.
- Each open observation says when its target can be imaged.

## Sections

- [Window and views](window.md)
- [Planetarium](planetarium.md)
- [Observatory Manager](observatory_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
