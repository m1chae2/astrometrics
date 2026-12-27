# Observation Manager

![Observation Manager](../user_guides/assets/observation_manager.png)

The Observation Manager plans imaging. An observation is one target, planned and photographed: a list of exposure rows, the dither setting, the framing sent from the [Planetarium](planetarium.md), and later the pictures that came in. An observation schedule is the ordered list of observations for one night. The view lists the observations, edits one at a time, puts observations in tonight's schedule and shows the progress of the night. When the [telescope computer](../../observatory/planning_control_review.md#equipment-connection) can run the night by itself, the app sends it the plan and watches. This page describes the layout of the Observation Manager, the Observation Schedule, the Observations panel, the editor and the related settings.

## Layout

A usual night starts in the [Planetarium](planetarium.md), where you pick targets on the sky and add them to tonight's schedule. Then you fill in the exposures here and start the run.

The Observation Schedule runs across the top. Below it, the Observations panel is on the left. The right column holds the Image Planner with the Weather panel beside it, and Last Image under them. In a narrow window, the Weather panel moves below the Image Planner. The first line of the Image Planner is for the whole target (Start, Dither, Add missing darks), and the second for one set of pictures. The editor shows one observation, the one picked in the Observations panel or in the Observation Schedule.

## Observation Schedule

| Control | Action |
| --- | --- |
| Schedule cards | One small card for each observation in tonight's schedule, in running order. An observation is either in the schedule or in the Observations panel. A card shows the target name, when it is expected to run, for example 9:10 – 9:36 PM, its exposures, such as 5 × 300 s L, and the pictures taken of those planned. A click shows it in the editor. Drag a card to another place in the order, or press Alt with the Left or Right arrow on it. × moves it back to Observations, after confirmation. A card that has pictures cannot be edited or taken out. While a session runs or is paused, tonight's order and exposures cannot change |
| Chip | The top bar of a card holds the name, one chip only when there is something to say, and ✎ and ✕. Drag a card by this bar. The chip tells what the telescope is doing, such as Slewing, Aligning, Calibrating or Taking pictures; Paused, Done, Skipped, Incomplete, Waiting for download, No exposures; or why the night left the target behind, such as Alignment failure. Start tries a failed target again, but not a skipped one |
| Problem count | On the card being imaged, above the progress line, when a picture had a problem: for example 3 clouded, with the words clouded, trailed, out of focus and drifting. With more than one kind it reads, for example, 5 with problems. A good night shows nothing |
| Progress | The pictures taken of those planned, for example 12 of 20, also ones not downloaded yet. The card being imaged also shows the time left |
| Auto schedule, Auto sort | In the head of the Observation Schedule. With no target in tonight's schedule, Auto schedule fills the night with targets; with targets there, Auto sort puts them in the best order. Both favor targets high in the sky, where there is less air to look through. Undo takes the last change back. Grayed out while a session runs or is paused |
| Exposure row on a card | Click it, or press Enter on it, to load it into the Image Planner. There Save keeps the change, Remove takes the row out, and Cancel or Escape leaves it as it was. Picking another target also leaves it as it was |
| Slew, Align, Guide card | Before each target, a slim card shows how long the move, alignment and start of guiding are expected to take, from what earlier sessions took. While it runs it names the step, such as Aligning. It goes with its target when that is dragged |
| Marks during a session | The card under way has a cyan border and top bar, yellow while the session is paused. A finished card is dimmed and has a check mark before its name; a skipped one is dimmed too |
| Selection | Click a card or a row to open it in the Image Planner. A click anywhere else, or Escape, lets go of it, and the Image Planner is grayed out. When the display is first opened the card being taken is selected, else none |
| Darkness card | After the last target, a dashed card with a crescent moon shows how much full darkness is left and from when to when. It fills the rest of the row. With an empty schedule it shows the whole night |
| Flip | On the line with a card's times, when the mount changes sides while the pictures are taken, such as Flip 11:42 PM. It is left out when the line is too narrow |
| Gap card | When the telescope stands still for five minutes or more before a target, a dashed card before it shows how long and from when to when, such as 1 h 37 min |
| Start | In the Image Planner. Soonest (the default), Start at or Finish by, with a time of the coming night; 1:30 AM means after midnight. Soonest and Start at set when the first picture is taken; the telescope moves and aligns before that. A card warns when the plan cannot keep the time: Not up yet, or Ends and the time. When a set start falls into another target's run, both cards carry a red chip: Interrupts and the other target's name on the one that starts, Interrupted by on the other. The order of the cards stays as you set it |
| Lowest altitude | A target is not photographed below the telescope's Minimum altitude or the observation's own, whichever is higher, or below the horizon when neither is set. While one waits to rise, a later target that can start more than ten minutes sooner is taken first, and is broken off when the earlier one is up. The cards stay in your order and show when each is taken. A night that is running keeps the limit it started with |
| Missing calibration | A warning when the library has no darks or flats for the planned pictures, such as No 600 s darks or No L flats. Frames at another gain or temperature do not count, although stacking would still use them with a warning. Start still works. Flats need an even light and are taken in the [Observatory Manager](observatory_manager.md) |
| Add missing darks | In the Image List, shown when darks are missing. Ticked, the dark rows are added to the observation; unticked, they leave |
| Darks card | After the last target, when any observation has dark rows. Equal rows count once, with the largest count. ✕ takes the darks out of all of them. When the session waits, the schedule scrolls to this card: cover the telescope and press Resume. It reads Not taken when the session ended without them. A button that was refused, and a session that failed, are told in the app's notifications |
| Sunset and sunrise | At the left edge of the schedule, sunset and the time it is fully dark (the Sun 18 degrees below the horizon). At the right edge, when full darkness ends and sunrise |
| Before dark, After dawn | A red warning on a card that would be taken outside full darkness. Start still works |
| Sets at | A warning on a card whose target goes below its [lowest altitude](observatory_manager.md#telescope-controls) before its pictures are done, for example Sets at 9:20 PM |
| Time in the title bar | While a session runs, about when it will be done, for example Done about 2:40 AM. Otherwise, how long tonight's plan is, for example 6 h 10 min planned. A paired phone shows the same numbers |
| Start | Takes tonight's observations in order. Only the exposures that are missing are taken. After Pause it reads Resume. If a weather sensor reports a danger, no pictures are taken. Without a weather sensor the app does not know the weather, so watch the sky yourself |
| Pause | Holds the session after the picture being taken, and reads Pausing after this picture until then. |
| Next target | Ends the current target for good and goes on with the next one, after you confirm. The picture being taken is cut, and Start does not take the target again tonight. After the last target the session ends and the telescope parks. It works only while the telescope runs the night by itself |
| Stop | Ends the picture and the session at once, after you confirm. The telescope keeps following the sky. A move to the next target is stopped where it is. Pictures not yet taken stay planned |
| Park | Ends the session, stops the guiding and parks the telescope at once, without asking. If the session cannot be ended, the telescope is still told to park, and the strip says so. If the app cannot tell that parking is safe, it stops the telescope where it is and says why |

The same buttons are grayed out here and on a paired phone. While a session runs or is paused, every other control of the telescope and the camera is off, because going on after a pause does not align again. The mount STOP button also ends the session. If a session cannot start, the strip says why until the next Start.

### The session

A *session* is one run of tonight's schedule. A program on the telescope computer, KStars with its scheduler Ekos, runs it by itself, so the night goes on if the connection drops. It has to be open there. When it is not, Start does nothing and a notification asks you to open it. The chip on the card of the current target says what the telescope is doing, such as Slewing, Aligning, Calibrating, Starting guiding or Taking pictures, and the card lists with the pictures taken of those planned and the time left. This computer does not go to sleep while a session runs.

The app sends each filter under the name the filter wheel gives it. A target whose filter the wheel does not have is not sent, and its card says so. If a picture comes back through another filter, the strip says so, and the picture does not count.

### Darks

A dark frame is an exposure with no light on the sensor, and the camera has no shutter. Dark rows in tonight's plan are taken last, once for all targets. After the last target, or Next target on it, the telescope parks, the camera stays cooled, and the strip asks you to cover the telescope and press Resume. The app waits as long as you like, into the next day too. Stop, or Next target while the darks wait or run, ends the night without them; they stay on the list. If the first picture is too bright, the app stops and says that the telescope is not covered.

When only darks are left, Start parks the telescope without slewing and asks for the cover, by day too.

If the darks could not be taken, the app says so and Start offers them again.

Your own shutdown tasks in the telescope's software run after the darks. The app names your setting again at the next start.

### Time left

The time left is clock time. It includes the exposures, the pauses between them, the downloads and the dithers. The app times each target's move, alignment and start of guiding, keeps those times, and adds them for each target still to come. The first target of a night counts its longer time, with the calibration of the guider. Focusing is left out. The times on the separate lines are rounded, so they may not add up to the total.

### The same target twice

A target can be in tonight's schedule more than once, for example early in the night and again after another target. Each time is an observation of its own, with its own card and its own frames:

- Frames that the app takes count for the observation it was working on.
- Frames from a night run on the telescope fill the first observation of the target that still needs frames like them, and then the next.
- A frame that is set aside later stays with its observation, so the other counts do not change.

For example, the schedule holds M 106 with 20 frames, then M 57, then M 106 again with 20 frames. The telescope takes 20 frames of M 106, then M 57, then 12 more of M 106. The first card is complete. The second shows 12 of 20 frames and is incomplete in the morning.

## Observations panel

| Control | Action |
| --- | --- |
| Observations and Complete tabs | Two lists, each with a count. Observations holds your plans first and then the suggestions. A plan has a label such as Planned. A suggestion has an arrow and a ✕ in place of a label. Planned observations are the ones you made or accepted. Suggested observations come from the library, with the exposures to take tonight. The target that an hour helps most is first. Targets that are too low tonight, planned already or not helped by more time are left out. Complete lists the nights that were photographed, newest first, also when they were taken without a plan. A night that is missing exposures has an Incomplete label |
| Add Target | Opens a box with a name field. Matching targets of the library are listed as you type, and picking one opens its planned or suggested observation, or plans it with no exposures yet. A name the library does not list ends the list, marked New: choosing it, or pressing Enter, looks it up, adds it and plans it. A second name of a target you have, such as Andromeda for M 31, opens that target. If the name cannot be found, the box asks for RA and Dec |
| Search | Narrows both tabs as you type, by the target's name or common name. Spaces and capital letters do not count, so m31 finds M 31 |
| Sort | Suggested first, Name, Longest up tonight or Least time needed |
| Kind chips | Galaxies, Nebulae, Clusters or Stars, one at a time. Variable stars and Emission stars each narrow to targets with such a star. They combine with a kind and with each other, so every chip that is on narrows the list. A chip is greyed out when no target in either tab matches it. When nothing matches, Clear filters shows everything again |
| Observation card | A row of either tab looks the same. It shows the target name, the time and a chip only when there is something to say. On the Observations tab it says when the target can be observed and how long it takes, with Add. On the Complete tab it shows the night, the time taken and Add Observation. The arrow opens the table of exposures; a past night also says how many frames were taken and set aside |
| Time window | On a card of the Observations tab. Says when in the night the target can be observed: in the dark of the coming night by day, or of this night in the dark, and within the [altitude limits](observatory_manager.md#telescope-controls), in your local time: All night, Until 8:04 PM, From 11:43 PM, 8:11 PM – 2:10 AM or Not tonight. Of two times in one night, the longer one is shown. The hour angle limit is not counted |
| ✕ and Undo | The ✕ on a suggested card hides the suggestion until the stack of the target changes. Undo brings it back |
| Add | On a card of the Observations tab. Moves the observation to the end of tonight's schedule without opening it. It reads Adding until the answer comes, and Try again when that failed. A card with nothing to take shows No exposures, and can be added too, so you can fill in the exposures later |
| Add Observation | On the Complete tab. Plans the target again with the same exposures |

## Editor

| Control | Action |
| --- | --- |
| Image Planner: Type | Light, Dark, Flat or Bias |
| Count, Filter and Delay | The number of frames, the filter and the pause between frames in seconds. The Filter list holds the filters of your filter wheel. The app reads them from the telescope and remembers them while it is off |
| Exposure | The length of one frame in seconds. The arrows, and the Up and Down keys, go through common values, and any other value can be typed |
| Add to List | Adds the row to the selected observation, named in the Image Planner's title. While a row is edited, the buttons read Cancel and Save |
| Test Image | At the top of Last Image. Takes one frame with the current Type, Exposure and Filter, and Last Image shows it. It is grayed out while a session runs or is paused, and while another program controls the equipment |
| Dither | Dither shifts the pointing slightly between frames. Choose Off, or how many frames stand between shifts. While it is on, Scale sets the size of the shift in pixels. The telescope uses one size for the whole night, the largest any target asks for |
| Opened observation | Click a row, or its arrow, to show its exposures as a table of Type, Filter, Count, Exposure and Delay. ✎ loads a row into the Image Planner and ✕ removes it. |
| Add | In the Observations panel. Moves the observation to the end of tonight's schedule. If it was taken on an earlier night, the target is planned again with the same exposures |
| ✕ on an observation | Deletes one of your own, after asking. It dismisses a suggestion. Rows the app made from your data carry the chip Suggested; a suggestion you change becomes your own |
| Last Image | Shows the newest captured frame, with its target, filter, exposure and age underneath. The list in its title bar switches between Linear and Auto Stretch |

Common exposure lengths:

| Seconds | What they are used for |
| --- | --- |
| 0.1 to 1 | The Moon, planets and the very brightest stars |
| 2 to 15 | Spectra of bright stars |
| 20 to 30 | Bright cores such as M 42 and spectra of fainter stars |
| 30 to 60 | Galaxies, nebulae and star clusters in L |
| 60 to 180 | Galaxies, nebulae and star clusters in R, G and B |
| 300 to 600 | Narrowband filters |

A dark frame serves only pictures of the same length. If you keep to the same few lengths, you can use your darks again.

The plan of an observation is fixed once it has pictures. The Image Planner then shows only its exposures, to read. To take more of the target, use Add Observation on the Complete tab.

## Image Quality

The Image Quality panel stands beside Last Image and describes the picture shown there. A value that is off is yellow, and a value that is not known shows a dash. The word at the top, Good, Clouds, Trailed, Drifting, Out of focus or Off target, sums up the picture once it is known. In a narrow window the panel stands below Last Image.

| Value | What it tells you |
| --- | --- |
| Star width | How wide the stars are. Wider stars mean poorer focus or unsteady air |
| Drift | How far the stars have moved since the first picture of the session |
| Saturated stars | The share of the brightest stars that are too bright to measure. More of them means the exposure is long for the field |
| Camera noise | How much the camera's own noise adds. Above 5% the exposure is short, and longer pictures are worth it |

## Weather

The Weather panel shows the forecast for cloud on the planned night. One strip runs from sunset to sunrise with a part for each hour. Dark blue means a clear sky and gray an overcast one, and a hatched part is an hour with no forecast. A thin red line marks the present time while it is within those hours. When you select a target, the time its pictures cover is outlined. The forecast data come from [Open-Meteo](https://open-meteo.com/), under the CC BY 4.0 license.

Under the strip, a thin bar shows when the Moon is up, with its lit part, such as Moon 93%, up from 7 PM. When moonlight is likely to spoil the selected target, the line gives the distance from it instead.

The forecast comes from [Open-Meteo](https://open-meteo.com/). Astrometrics sends it the latitude and longitude of your observatory, rounded to about 1 km, and nothing about you or your plan. Without a forecast, for example with no internet connection, the panel reads No forecast. The forecast never changes or stops a session.

## Summary

- The Observation Manager plans imaging with observations and one schedule for each night.
- The Observations panel lists them, and the editor changes one at a time.
- A target can be photographed twice in a night, and each observation keeps its own frames.
- The Observation Schedule shows the progress of the night.
- Each open observation says when its target can be imaged.

## Sections

- [Window and views](window.md)
- [Planetarium](planetarium.md)
- [Observatory Manager](observatory_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
