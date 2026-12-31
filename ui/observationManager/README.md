# Observation Manager

This folder holds the Observation Manager display, where the user plans a night of imaging and follows its progress. An observation is one target, planned and photographed. An observation package is the ordered list of observations for one night.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How it works

1. **List observations.** The library suggests observations, and the user can create more. The Observations tab lists what the app suggested first, then the user's own plans, each with when its target is within the telescope's altitude limits. What the app made stays labelled Suggested. The Complete tab lists the past nights and how many frames each took. An opened row has one note field: the user's text, or until there is one, the app's reason.
2. **Edit one observation.** The editor sets the exposures and the dither, a small shift of the pointing between frames. An observation that has pictures cannot change; Add Observation on the Complete tab makes a new one. If another window changed it first, the library refuses the edit and the display shows why.
3. **Build the night.** The Observation Schedule holds tonight's package as a row of cards. Each card shows the time left. The card being imaged also lists what is left by filter and exposure time. A finished target leaves the row, and the Complete tab lists it. A target can be in it twice, each time with its own frames. An observation can be added before it has exposures. A run passes over it until it has some. An observation that plans only calibration frames (darks, flats and bias) has no card of its own: the Calibration card stands for it, and the user picks its rows there. A night may also hold calibration frames of its own, with no target: Add Calibration sets them.
4. **Follow the progress.** The library counts the frames that have arrived, so the progress is right whichever program takes them. The display reads the count again regularly, because no message announces a new frame.

The library decides which observations exist, which frames belong to each and how complete they are. The display does not rank or count anything itself.

The schedule's Start, Pause, Next target, Stop and Park buttons are turned on by the backend, so a phone shows the same ones. Next target and Stop ask first, and Park acts at once. Test Image is off while a session runs, and while another program controls the telescope.

## Files

| Path | What it holds |
| --- | --- |
| `ObservationManager.tsx` | The display and its one selected observation |
| `ExecutionQueue.tsx`, `ImagingCard.tsx` | Tonight's schedule and its cards |
| `DarksForm.tsx` | The form that adds or changes the night's own darks |
| `hooks/useTonightPackage.ts` | Reads tonight's package, often while a session runs |
| `../common/hooks/useObservingSession.ts` | Reads the session and keeps the computer awake while it runs |
| `ObservationLibraryPanel.tsx`, `AddTargetBox.tsx` | The lists of observations, and the search that starts a new one |
| `ObservationEditor.tsx`, `ImagePlanner.tsx`, `DitherSettings.tsx` | The editor for one observation |
| `ObservationNote.tsx` | The note field of one observation, saved when it is left |
| `LastImageViewer.tsx` | The newest frame |
| `ListFilterBar.tsx`, `listFilters.ts` | Search, kind chips and order of the observation lists |
| `ImageRow.tsx`, `ImageQualityPanel.tsx` | Image Quality beside Last Image |
| `WeatherPanel.tsx`, `hourLabel.ts`, `MoonLine.tsx` | The cloud forecast of the night beside the Image Planner, as a strip, and the Moon |
| `observationModel.ts` | Turns stored values into the words on screen |
| `hooks/`, `context/` | Reading and saving the observations and tonight's package |
| `tests/` | The tests |

The stylesheets only place the shared controls. They do not restyle them.

## Links

- [Observation Manager in the user guide](../../documentation/user_interface/manual/observation_manager.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Observatory Manager](../observatoryManager/README.md)
- [Shared components](../common/components/README.md)
