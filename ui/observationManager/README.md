# Observation Manager

This folder holds the Observation Manager display, where the user plans a night of imaging and follows its progress. An observation is one target, planned and photographed. An observation package is the ordered list of observations for one night.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How it works

1. **List observations.** The library suggests observations, and the user can create more. The Observations tab lists the plans and, below them, the suggestions, each with a label. The Complete tab lists the past nights. A suggestion opens to show its reason, and the most useful comes first.
2. **Edit one observation.** The editor sets the exposures and the dither, a small shift of the pointing between frames. An observation that has pictures cannot change; Plan Again makes a new one. If another window changed it first, the library refuses the edit and the display shows why.
3. **Build the night.** The Execution Queue holds tonight's package as a row of cards. A target can be in it twice, each time with its own frames.
4. **Follow the progress.** The library counts the frames that have arrived, so the progress is right whether the app or Ekos takes them. Ekos is the imaging program that normally runs the night. The display reads the count again regularly, because no message announces a new frame.

The library decides which observations exist, which frames belong to each and how complete they are. The display does not rank or count anything itself.

Starting a session or taking a test image commands the telescope, so both are off while Ekos controls the equipment. Pause Session and Stop Session are then not shown. Stop Session asks whether to stop the exposures or to park the telescope.

## Files

| Path | What it holds |
| --- | --- |
| `ObservationManager.tsx` | The display and its one selected observation |
| `ExecutionQueue.tsx`, `ImagingCard.tsx`, `ChecklistDialog.tsx` | Tonight's queue, its cards and the checklist |
| `ObservationLibraryPanel.tsx`, `NewObservationSearch.tsx` | The lists of observations, and the search that starts a new one |
| `ObservationEditor.tsx`, `ImagePlanner.tsx`, `DitherSettings.tsx`, `ImageList.tsx` | The editor for one observation |
| `LastImageViewer.tsx` | The newest frame |
| `TargetListStatus.tsx` | The Visible Targets table |
| `observationModel.ts` | Turns stored values into the words on screen |
| `hooks/`, `context/` | Reading and saving the observations and tonight's package |
| `tests/` | The tests |

The stylesheets only place the shared controls. They do not restyle them.

## Links

- [Observation Manager in the user guide](../../documentation/user_interface/manual/observation_manager.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Observatory Manager](../observatoryManager/README.md)
- [Shared components](../common/components/README.md)
