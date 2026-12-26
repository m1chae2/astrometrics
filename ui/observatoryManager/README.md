# Observatory Manager

This folder holds the Observatory Manager display, where the user sets up and watches the equipment: the mount, the cameras, guiding, the calibration frames and the connected devices. It can also show a past night.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## Who controls the equipment

Ekos, the imaging program of KStars, normally takes the frames, and the app only watches. The observatory library refuses a command to any equipment that Ekos controls. The display adds a clear message to that rule: it grays out the controls and gives the reason behind a Why unavailable? button.

Commands stay off until the library says that the app may send them. If the answer is missing, they stay off. With the simulated observatory they are on, because they reach only simulated devices.

## How it works

1. **Choose live or a past night.** The choice in the Performance panel applies to every panel. For a past night, the controls are off and the panels show what was recorded.
2. **Choose a target.** The menu on the Mount tab sets the target that the slew and alignment buttons use. It is the app's shared target.
3. **Control and watch.** The center panels command the mount, the camera and the focuser, and show guiding, alignment and the calibration frames.
4. **Set the limits.** The display shows and saves the safety limits. The library checks and applies them. Ekos keeps its own copy of a night's package, so the user must copy the package into Ekos again after a change.

A frame download continues when the display is hidden, because another part of the app follows it.

## Files

| Path | What it holds |
| --- | --- |
| `ObservatoryManager.tsx` | The display and its two columns |
| `ControlPanel.tsx` | The layout of the center column |
| `IndiStatusPanel.tsx` | The right column, with performance, the devices and their properties, and the mount |
| `CommandGate.tsx` | Grays out controls and gives the reason |
| `ObservatoryNightContext.tsx` | Tells every panel which night is shown |
| `panels/` | Telescope control, limits, focuser, alignment, guiding and device properties |
| `calibration/` | The calibration library and the health of each set |
| `hooks/` | The control actions, the night choice and past alignment data |
| `observatoryManager.css` | The layout. A comment in it explains how the panels share the height |
| `tests/` | The tests |

## Links

- [Observatory Manager in the user guide](../../documentation/user_interface/manual/observatory_manager.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Observation Manager](../observationManager/README.md)
- [Simulator](../../simulator/README.md)
