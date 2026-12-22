# Observation Manager

This folder holds the Observation Manager display, where the user plans a night of imaging and follows its progress. An observation package is the plan for one target. An observing session is the ordered list of packages for one night.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How it works

1. **Keep packages.** The library suggests packages, and the user can create more. The display lists them as Suggested, Planned or Complete.
2. **Edit one package.** The editor sets the exposures and the dither, a small shift of the pointing between frames. If another window changed the package first, the library refuses the edit and the display shows why.
3. **Build the night.** The Execution Queue holds tonight's session as a row of cards.
4. **Follow the progress.** The library counts the frames that have arrived, so the progress is right whether the app or Ekos takes them. Ekos is the imaging program that normally runs the night. The display reads the count again regularly, because no message announces a new frame.

The library decides which packages exist, how complete they are and how they are worded. The display does not rank or count anything itself.

Starting a session or taking a test image commands the telescope, so both are off while Ekos controls the equipment. Pause Session and Stop Session stay available, because they end only the app's own queue.

## Files

| Path | What it holds |
| --- | --- |
| `ObservationManager.tsx` | The display and its one selected package or card |
| `ExecutionQueue.tsx`, `ImagingCard.tsx`, `ChecklistDialog.tsx` | Tonight's queue, its cards and the checklist |
| `PackageLibraryPanel.tsx`, `NewPackageSearch.tsx` | The lists of packages, and the search that starts a new one |
| `PackageEditor.tsx`, `ImagePlanner.tsx`, `DitherSettings.tsx`, `ImageList.tsx` | The editor for one package |
| `LastImageViewer.tsx` | The newest frame |
| `TargetListStatus.tsx` | The Visible Targets table |
| `packageModel.ts` | Turns stored values into the words on screen |
| `hooks/`, `context/` | Reading and saving packages, the session and the queue |
| `tests/` | The tests |

The stylesheets only place the shared controls. They do not restyle them.

## Links

- [Observation Manager in the user guide](../../documentation/user_interface/manual/observation_manager.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Observatory Manager](../observatoryManager/README.md)
- [Shared components](../common/components/README.md)
