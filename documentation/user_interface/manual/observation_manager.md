# Observation Manager

![Observation Manager](../user_guides/assets/observation_manager.png)

The Observation Manager plans a night of imaging, starts it and shows how it goes. An *observation* is one target with a list of the frames to take. The *Observation Schedule* is the ordered list of observations for one night. This page explains the layout and then the steps of a night: planning the targets, setting the exposures, checking the schedule, starting and following it, taking the darks and looking at the results. Lookup tables follow at the end.

## Layout

- **Observation Schedule.** Across the top, with one card for each target of tonight.
- **Observations.** On the left, with your plans, the app's suggestions and the past nights.
- **Image Planner.** On the right, where you set the frames of the selected target. The Weather panel is beside it.
- **Last Image and Image Quality.** Under the Image Planner, with the newest frame and how good it is.

## 1. Plan the targets

The Observations tab lists the targets the app picked first, then your own. A *suggestion* is a target whose image would gain from more time, with the exposures to take. It asks for the time to the exposure target, where one more hour would make faint stars less than 5% clearer, at most 3 hours and what fits in the night. It has the chip Suggested, and keeps it after you accept or change it.

1. Look for a target in the list. Each row says when tonight the target can be observed, such as All night, Until 8:04 PM or Not tonight, and how long its exposures take. The arrow shows the exposures.
2. For a target that is not listed, click Add Target and type its name. Pick it from the list, or choose the entry marked New to look it up and add it. If the name cannot be found, the box asks for its sky coordinates, RA and Dec.
3. Click Add on the row. The target moves to the end of the Observation Schedule.

To remember why you want a target, open its row and type in the note under the frames. It is saved when you click elsewhere, and Escape takes your typing back. A suggestion's note starts with the app's reason, which you can change.

You can also find a target on the sky map. Add Observation in the [Planetarium](planetarium.md) puts it in this list.

To fill an empty schedule in one step, click Auto schedule. It picks targets from your plans and the suggestions. A suggestion that it picked is only a suggestion again when you take it off the schedule unchanged, before any of it has run. One that you added yourself or changed stays planned.

**Search and chips.** Search takes a catalog name or a common name. The chips Galaxies, Nebulae, Clusters and Stars narrow the list to one kind. Variable stars keeps targets with a star that changes in brightness. Emission stars keeps targets with a star whose [spectrum has bright lines](../../basics/spectra.md). The Sort menu changes the order.

## 2. Set the exposures

Click a card or a row to select the target. The title of the Image Planner then names it. For a target in the schedule, its note is at the bottom of the Image Planner. The first line is for the whole target:

- **Start.** Soonest takes the target when its turn comes. Start at sets the time of its first frame, and Finish by the time to be done.
- **Dither.** To *dither* is to move the telescope very slightly between frames. Faults of the camera then fall on a different place in each frame and fade when the frames are stacked. Choose how often, or Off. Scale is the size of the move in pixels.
- **Add missing darks.** Shown when the library has no dark frames that fit. A *dark frame* is taken with the telescope covered. It records the camera's own signal, so that the signal can be removed. Tick the box to take the darks at the end of the night.

The second line makes one row of frames:

1. Choose the Type, normally Light, which is a frame of the sky.
2. Choose the Filter, the Count of frames and the Exposure, the length of one frame in seconds. Delay adds a pause between frames.
3. Click Add to List. Repeat for each filter or exposure length.

To change a row, click it on the card. Save keeps the change, Remove deletes the row and Cancel leaves it as it was. Once an observation has frames, its plan can no longer change.

The Type can also be Dark, Flat or Bias. These are *calibration frames*, which a session takes after the targets ([step 5](#5-take-the-calibration-frames)). A *flat frame* is taken against an evenly lit surface and records dust and uneven light. A *bias frame* is the shortest dark frame and records the constant signal of the camera. A flat row here keeps the exposure you give it. Calibration frames that you took elsewhere come into the library with [Download Frames](window.md#download-frames-dialog).

## 3. Check the schedule

The cards stand in the order of the night. Each shows when the target is expected to run, its exposures and the frames taken so far. The edges of the schedule show sunset and the start of full darkness on the left, and the end of full darkness and sunrise on the right.

Smaller cards show the time between targets:

- A slim card is the time to move, align and start guiding. To *align* is to center the target. To *guide* is to follow a star and correct the telescope's small errors.
- A dashed card with a clock is a wait, and one with a moon is the dark time left after the last target.

Drag a card by its top bar to move it, or select it and press Alt with the Left or Right arrow. Auto sort puts the targets in the best order, with each one as high in the sky as possible. Undo takes the last Auto schedule or Auto sort back.

If a target is still too low when its turn comes, a later target may be taken first. The cards stay in your order and show the expected times.

A card may also say Flip and a time. In a *meridian flip*, the mount swings the telescope to its other side, because the target has crossed the north-south line of the sky.

### Solve a red Interrupts chip

Two cards get a red chip when the set start of one target falls into the run of another. The card that breaks in reads Interrupts, and the card that is cut off reads Interrupted by. You can still start: the telescope goes back to the first target afterwards, if the night leaves time.

To remove the conflict, select the card that reads Interrupts. On its Start line, pick a later time or choose Soonest. If the time cannot move, plan fewer frames for the other target. Both chips then go away.

## 4. Start and follow the schedule

:::{warning}
Without a weather sensor, the app does not know the weather, so watch the sky yourself. The forecast never stops a session.
:::

1. Open KStars on the telescope computer. The app hands the plan to Ekos, the part of KStars that runs the telescope.
2. Click Start. If KStars is not open, nothing starts and a message says so. If the Sun is up, the app asks first. Start also connects PHD2, the guiding program, to the guide camera and the mount if it is not. If there is nothing left to take, a message says why.
3. Follow the highlighted card. Its chip says what the telescope is doing, such as Slewing (moving to the target), Aligning, Starting guiding or Taking pictures. The card also counts the frames and shows the time left. The title bar says when the night will be done.

The telescope computer works through the schedule by itself, so it keeps going if the connection drops. While a session runs or is paused, you can still add targets and change, move or remove those the telescope has not begun. They go after the one being taken, and reach the telescope when that one ends; a paused session takes them with Resume. The target being taken and those with pictures stay as they are. A target added while the last one is being taken follows it, before the calibration frames. If those already wait for you, or are being taken, they come first, and the new target follows them (step 5).

When full darkness ends, the telescope stops and parks by itself, also with this computer switched off. A picture that ends within a minute may still finish. What was not taken stays planned, and the calibration frames then wait for you. A session you start by day runs on.

While a session waits for a later target, or for darkness, the telescope parks if the wait is longer than a few minutes, and starts again in time. Astrometrics turns off the Ekos setting that would otherwise close the telescope down for a wait of more than two hours and end the session.

A session never asks you to turn the camera. Astrometrics turns off the Ekos setting Automatic and Manual Rotator Control, which would otherwise stop the session after each alignment.

**Pause, skip or end.** Use Pause, Next target, Stop and Park in the title bar ([Buttons](#buttons)). After Stop, the telescope keeps following the sky. Click Park when you want it at rest. While calibration frames of tonight are missing, the question after Stop also offers Stop and Take Calibration: the telescope parks and waits for you to take them, as in the next step. A target that has pictures can be finished with the ✕ on its card. It takes no more pictures, and its calibration frames are still taken. If a change cannot reach the telescope, the session says so and goes on with the old plan.

**Check the frames.** Last Image shows the newest frame of tonight, and nothing before the first one. Image Quality judges it, and a value in yellow is off. A card also counts frames with a problem and names it, such as 2 clouded, 1 stretched. Click the count to open the pictures, with those first. Until a stack judges a picture, its Status column says Clouded, Stretched, Out of focus or Drifting.

**Check the weather.** The Weather panel shows the clouds from sunset to sunrise. Dark blue is a clear hour, gray is a cloudy one, and a hatched part has no forecast. A thin red line marks the present time, and an outline marks the time of the selected target. Below it, a bar shows when the Moon is up. If moonlight is likely to spoil the selected target, the text gives its distance from the Moon.

The forecast comes from [Open-Meteo](https://open-meteo.com/), under the CC BY 4.0 license. Astrometrics sends it the latitude and longitude of your observatory, rounded to about 1 km, and nothing about you or your plan.

## 5. Take the calibration frames

For darks on one target, tick Add missing darks (step 2). For darks, flats or bias frames with or without a target, click Add Calibration in the title bar of the Observation Schedule. Pick the Type, fill in what it asks and click Add:

| Type | What you fill in |
| --- | --- |
| Darks | The exposure length and the count |
| Flats | The filter and the count. The exposure is found automatically |
| Bias | The count. The camera's shortest exposure is used |

The app uses the gain and offset, two camera settings, of your newest frames. A night may hold calibration frames and no target at all.

The Calibration card lists them, one line each, such as 30 × L Flat, 20 × 300 s Dark and 30 × Bias. Equal ones are counted once. Click a line to change or remove it. A Start takes only the frames that the library does not have yet.

Darks and bias frames that are still missing when the night is over, at noon, move to the next night by themselves, until all are taken or you remove them. Flats do not move: the camera may be turned, or dust may move, before the next night. Their night then reads Incomplete.

Calibration frames are taken last, once for all targets. With no target, Start goes straight to them. The telescope parks. The flats come first, then the darks and bias frames. A part with nothing to take is left out.

**Flats.** The card reads Put the light on the telescope, then press Resume.

1. Put an evenly lit panel or tablet on the front of the telescope, at a steady brightness. Leave the focus as it is.
2. Click Resume.

Ekos takes test frames until one is about half as bright as the camera can record, and saves flats at that exposure. It may first show its own question on the telescope computer, which goes on by itself after a minute. If no exposure fits, the card reads Too bright. Dim the light, then press Resume, or Too dim. Brighten the light, then press Resume. Change the light and click Resume.

**Darks and bias frames.** The card reads Cover the telescope, then press Resume.

1. Take the light away and cover the telescope, so that no light reaches the camera.
2. Click Resume.

If you added a target while the calibration frames waited, the session stays paused after them, as long as that target can still be taken. The card then reads Uncover the telescope, then press Resume. Nothing is taken until you click Resume. After dawn the session ends instead, and the target stays planned.

The session waits for you, also into the next day. If the first dark or bias frame is too bright, the app stops and says that the telescope is not covered. To end the night without them, click Stop. They stay in the plan, and you can start them later, also by day.

The end of a session does not disconnect your equipment or close Ekos, the program on the telescope computer that runs the night. For this, Astrometrics turns off the Ekos setting that stops Ekos after its closing tasks. The camera may stay cooled until you turn its cooler off.

## 6. Look at the night

The next day, open the Complete tab of the Observations panel. It lists the nights with frames, newest first, also those taken without a plan. A night with frames missing reads Incomplete.

Click the arrow of a row to see how many frames came in and how many were set aside. To take more of the target, click Add Observation. It plans the target again with the same exposures.

## Chips and warnings

A card shows one chip at a time, the most important one. A row in the list can show Suggested and one more. Start still works with a warning.

| Chip | Meaning |
| --- | --- |
| Before dark, After dawn (red) | Some frames would be taken outside full darkness |
| Interrupts, Interrupted by (red) | [Two targets need the telescope at the same time](#solve-a-red-interrupts-chip) |
| Sets at and a time | The target gets too low before its frames are done. The limit is the [Minimum altitude](observatory_manager.md#limits-tab) of the telescope, or the horizon |
| Not up yet | The target is too low at its set start, or all night |
| Suggested | The app picked the target. A card shows this only when it has no other chip |
| Ends and a time | The target cannot be done by its Finish by time |
| No 600 s darks, No L flats | The library has no fitting dark or flat frames |
| No exposures | The target has no frames to take yet |
| Waiting | The telescope waits, for example for darkness or a set start |
| Paused | The session is paused |
| Alignment failure, Focus failure, Guiding failure, Failed | The telescope gave the target up and went on. Start tries it again |
| Too low, No filter, No position | The target could not be taken: it stays too low, the filter wheel lacks its filter, or its place in the sky is not known |
| Skipped | You left the target with Next target. Start does not take it again tonight |
| Not downloaded | The frames are taken, but some are still on the telescope computer |
| Incomplete, Done | Frames are missing, or all are there. An entry with only calibration frames is Done when the library has them all |
| Not taken | On the Calibration card: the night ended without the calibration frames |

## Buttons

| Button | What it does |
| --- | --- |
| Start, Resume | Takes the frames that are still missing, or goes on after a pause |
| Pause | Holds the session after the current frame. It works only while frames are taken |
| Next target | Ends the current target for tonight, after you confirm. After the last target, the telescope parks |
| Stop | Ends the session and the current frame at once, after you confirm. The telescope keeps following the sky. Frames not yet taken stay planned |
| Stop and Take Calibration | In the question after Stop, while calibration frames are missing. Parks the telescope and holds them for you |
| Park | Ends the session and parks the telescope, its rest position, without asking. If parking is not safe, the telescope stops where it is |
| Add Calibration | Plans dark, flat or bias frames for tonight, with or without a target |
| ✕ on a card | Moves a target without pictures back to Observations, after you confirm. Finishes a target that has pictures, and asks first only while it is being taken. During a session, only that target can be finished |
| ✕ on the Calibration card | Takes all calibration frames out of tonight, after you confirm |
| ✕ on a row | Deletes your plan, after you confirm. On a suggestion, it hides the suggestion until the stack of the target changes |
| Test Image | Takes one frame of the selected target with the values in the Image Planner |

## Image Quality values

The word at the top sums up the frame: Good, Clouds, Trailed, Drifting or Out of focus. A dash means that a value is not known. A dark has no stars to measure, so the panel stays empty.

| Value | What it tells you |
| --- | --- |
| Star width | How wide the stars are. Wide stars mean poor focus or unsteady air |
| Drift | How far the stars have moved since the first frame of the session |
| Saturated stars | The share of the brightest stars that are too bright to measure. If it is yellow, try a shorter exposure |
| Camera noise | How much noise the camera itself adds. If it is yellow, try a longer exposure |

## Common exposure lengths

Keep to a few lengths. A dark frame fits only frames of the same length, so your darks can then be used again.

| Seconds | Used for |
| --- | --- |
| 0.1 to 1 | The Moon, planets and the very brightest stars |
| 2 to 15 | Spectra of bright stars |
| 20 to 30 | Bright cores such as M 42 and spectra of fainter stars |
| 30 to 60 | Galaxies, nebulae and star clusters in L, the filter that passes all colors |
| 60 to 180 | Galaxies, nebulae and star clusters in R, G and B, the color filters |
| 300 to 600 | Narrowband filters, which pass only one color of glowing gas |

## Summary

- Add targets to the Observation Schedule, set their exposures, then check the times and the chips.
- A red Interrupts chip is solved on the Start line of the Image Planner.
- The telescope computer works through the schedule, with KStars open, even if the connection drops.
- Calibration frames are taken last: flats with a light on the telescope, then darks and bias frames with it covered.

## Sections

- [Window and views](window.md)
- [Planetarium](planetarium.md)
- [Observatory Manager](observatory_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
