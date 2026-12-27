# Shared utilities

This folder holds small helpers that the whole app uses. They pass messages between displays, report errors, talk to the backend over an open connection, and turn data into text.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This document also defines each term the first time it appears.

## Hidden displays

The app keeps every display loaded and pauses the ones that are not on screen. A paused display keeps its state, but its timers and listeners stop. Three rules follow:

- **Leave a request, do not send an event.** A paused display does not hear events. To make another display do something, leave the request in the hand-off store. The display acts on it when it is shown.
- **Keep long work outside the display.** Work that must continue while the display is hidden, such as following a frame download, belongs in a part of the app that always runs.
- **Do not free what the display still uses.** Pausing runs a display's clean-up code, so an image that is freed there is missing when the display returns.

## Notifications

A message appears inside the app. It also goes to the desktop only when the user must act on it, is away from the app, and the app has finished starting. Such a message stays until it is dismissed.

## Files

| Files | What they do |
| --- | --- |
| `displayHandoffStore`, `displayCoordinator`, `navigateTarget`, `lastFocusedWindow` | Open an item in another display or window |
| `eventBus`, `libraryChanged`, `planChanged`, `targetsUpdatedVersion`, `catalogVersionStore`, `endedJobTargets` | Tell the displays that data changed |
| `socketClient` | Keeps the live connections to the backend open |
| `emitToast`, `presence`, `reportError`, `remoteLogger`, `guidingStopIntent` | Show messages, tell whether the user is at the app, and report errors |
| `appBootReadiness`, `runWhenIdle` | Track start-up, and run work when the app is idle |
| `imageViewStore`, `pictureChoice` | Remember the image view, and choose which image to open |
| `starDisplayFormat`, `coordinateParsing`, `coordinateValidation`, `searchLogic`, `isTrackingStatus` | Read and write names, coordinates and status text |
| `observableText` | Say when an object is within the telescope's altitude limits |
| `plotTools`, `zoomUtils`, `themeToken`, `reducedMotion`, `dataUrl` | Helpers for charts, images and motion |
| `nodeFsShim` | An empty stand-in that lets the app build for the browser |

## Shared code and the backend

Files under `ui/common/` must not import from another top-level `ui/` folder. Only `ui/common/services/backendApi.ts` and `socketClient.ts` may contact the backend, and only through the paths declared in `backend/public_interface.py`. ESLint, the tool that checks the code, and a backend test enforce these rules.

## Links

- [Window and views in the user guide](../../../documentation/user_interface/manual/window.md)
- [Shared components](../components/README.md)
- [Backend services](../../../backend/services/README.md)
