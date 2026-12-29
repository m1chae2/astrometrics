# Public interface

This folder is the front door of the image library. The desktop app, Python scripts and the AI tools all use it to manage targets and stars, run the pipelines and read the results. Each file checks what it is given and passes the work to the [pipelines](../pipelines/README.md), so the front door stays small.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## The parts

One object, `Astrometrics`, opens the library and holds the parts. They all share the same settings and records, so a program builds one and uses it throughout.

| Files | Part |
| --- | --- |
| `targets.py`, `_target_frames.py` | The targets and their frames: find, add, change and delete them, and look up a name |
| `stars.py` | The stars found in the images: search, count and read them, and look for a period in a light curve |
| `processing.py`, `_processing_stacking.py`, `_processing_preview.py`, `_processing_analysis.py` | The pipelines. Each is run by its own call, and no call runs them all |
| `calibration.py` | The dark, bias and flat frames: which fit some frames, how good they are, and the camera's noise |
| `quality.py` | The stored quality measurements |
| `visualization.py` | Pictures of images, charts of results, and what the image viewer measures: a star's profile, the stars in an image and the same place on another image |
| `jobs.py` | The history, logs and checks of the jobs, and how to delete one |
| `equipment.py` | The equipment, as sets that were used together, with each camera's properties |
| `catalogs.py` | Which offline catalogs are on the disk |
| `script_calls.py` | A few private calls for the library's own scripts and tests |

## What to know

- Every pipeline run records a job, whoever starts it, and saves its own results. With `save=False` it leaves the library as it was and gives a temporary stack instead. A run whose input has not changed is skipped.
- Photometry and spectroscopy need a stack that has been through astrometry. They do not start it themselves.
- Reading and measuring change nothing in the library, unless the name of the call says that it records.
- A pixel position counts from 1, as in FITS files. The table of stars detected in a stack is the exception and counts from 0.
- A value outside its allowed range is refused, never changed to fit.
- A value that is not known, such as the gain of a frame whose file does not give it, is `None`.

## What a program may import

| Import from | What it holds |
| --- | --- |
| `astrometricslib` | `Astrometrics`, its parts, the settings, and the records a program builds or passes on |
| `astrometricslib.arguments` | Kinds of argument that both libraries share, such as a time or a page of results |
| `astrometricslib.exceptions` | The errors, which also say how the app should show them |
| `astrometricslib.reports` | The records that quality checks and stacks return |
| `astrometricslib.jobs` | Tools to run work as a job |
| `astrometricslib.drivers` | Storage and file tools shared with the observatory library and the app |
| `astrometricslib.parameters` | Tuned values and how they are declared |

Everything else is private and may change. A result can be read field by field, but its class is not imported. Only tests replace a driver (the code that talks to an outside program), so a real program always runs the real ones. The [design guide](DESIGN_GUIDE.md) gives the rules for naming and adding a public call.

## Related pages

- [Design guide](DESIGN_GUIDE.md)
- [Using the libraries](../../documentation/api/using_the_libraries.md)
- [Models](../models/README.md)
- [Drivers](../_internal/drivers/README.md)
- [Public interface of the observatory library](../../wayfindinglib/api/README.md)
