# Public interface

This folder is the front door of the observatory library. The desktop app, Python scripts and the AI tools all use it to plan a night, control the telescope and review the results. Each part passes its work to code elsewhere in the library, so the front door stays small.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## The three parts

One object, `Wayfinder`, opens the library and holds the three parts. All three share the same settings and records.

**Observatory** watches and commands the equipment. One call reads what is happening now. Another runs the package of a night: it takes the exposures that are missing, one observation after another. A pause ends it after the observation being taken, and a stop ends it at once or parks the telescope. What was not taken stays planned. Six groups hold the commands: the mount, imaging, guiding, safety, the equipment and the telescope computer. A seventh, performance, says how the equipment did on each past night and what it normally manages. The library commands a device only when the safety settings give it that right. A capture that Ekos started is never stopped from here.

**Planner** decides what to observe. It has four topics: the packages (the observations of each night), the observations (one target, planned and photographed), the sky (what is up, and what gains most tonight) and the star catalogs.

**Review** says how good the pictures are. It has two topics: the nights and the targets. It only reads. A night is judged only against earlier nights.

## Files

| Folder or file | Purpose |
| --- | --- |
| `observatory/` | Observatory, with one file for each of its seven groups |
| `planner/` | Planner, with one file for each of its four topics |
| `review/` | Review, with one file for each of its two topics |

## What a program may import

| Import from | What it holds |
| --- | --- |
| `wayfindinglib` | `Wayfinder` and the records a program builds, such as an exposure request or a framing |
| `wayfindinglib.drivers` | A client for the guiding program PHD2 |
| `wayfindinglib.exceptions` | The errors of this library |
| `wayfindinglib.reports` | The states and levels that results use |
| `wayfindinglib.logs` | Readers for the Ekos logs |

Everything else is private and may change. The simulator alone also uses a few internal calls, such as saving a made-up guider calibration. A result can be read field by field, but its class is not imported. While the app is open, a script controls the telescope through the app, because only one program can own the devices.

## Related pages

- [Using the libraries](../../documentation/api/using_the_libraries.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Models](../models/README.md)
