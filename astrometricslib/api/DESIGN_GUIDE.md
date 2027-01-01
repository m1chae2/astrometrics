# Public API design guide

This guide gives the rules for the public calls of both libraries, `astrometricslib` and `wayfindinglib`. The app, scripts, notebooks and the AI tools all use these calls. A person who knows one part can then guess the others.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## What is public

A public call goes through the `Astrometrics` or the `Wayfinder` object, and it serves something that a user does in the app or in a script. A call that only repeats one of Astropy, photutils, specutils or Siril is left out. Everything else is private and may change. The simulator alone may also use a short list of internal calls.

## How a name is chosen

The data has four main shapes: a target, a star, an observation (one target, planned and photographed) and an observation schedule (the observations of one night). Each is read and changed with the same verbs.

- **The name starts with a verb** from the table below.
- **The thing comes first.** A call takes the record, such as a target or a stack. Only `get` takes an id.
- **Everything after that is an option.** It is given by name and has a default.
- **One kind of answer.** `get` gives the record, or `None` when there is none. `query` gives a page with a `total`, and a filter that is left out hides nothing. Most commands to a device give nothing back.
- **A failure raises an error** from the `exceptions` module. No call answers "failed" with a yes or no.
- **A number says its unit** at the end of its name, such as `_s`, `_px` or `_deg`.

| Verb | Meaning |
| --- | --- |
| `get`, `query` | Read one record, or list those that match |
| `create`, `update`, `delete` | Make, change or remove a record |
| `add`, `reindex`, `restore` | Bring files into the library, read them again, or put back a frame that was set aside |
| `run` | Do the work, save the result (not with `save=False`) and record a job |
| `measure`, `predict` | Work out an answer and save nothing |
| `record` | Work out an answer and save it |
| `find`, `match`, `compare`, `resolve`, `check`, `suggest` | Answer the question that the name asks |
| `plot`, `render` | Draw a chart, or make a picture |
| `set` | Change one setting |
| `arrange` | Put a night in order, or build it |
| `download` | Copy what is new from the telescope computer |

A device has its own verbs, such as `slew`, `park`, `capture`, `refocus`, `warm` and `stop`.

## Word list

One idea has one name in both libraries, the app and the documentation.

| Idea | Use | Not |
| --- | --- | --- |
| Brightness | `magnitude` | `mag` |
| Error bar | a name that ends in `_err` | `uncertainty`, `error` |
| When it was made | `created_at` | `made_at`, `generated_at` |
| Why | `reason` for one cause, `notes` for remarks | `note`, `detail`, `message` |
| A night's observations in order | `schedule` | `package` |
| Exposure length | `exposure_s` | `exposure_seconds` |
| Filter | `filter` | `filter_name`, `filter_type` |
| Observing night | `night` | `night_id`, `session_id` |
| What made it | `job_id` | `run_id` |
| Equipment setup | `configuration_id` | `configuration_key` |
| Star size | `star_width` | `fwhm` |
| Signal strength | `signal_to_noise` | `snr` |
| File | `path` | `file_path` |

A few older fields still use a word from the last column. A new name does not.

## Where a new call belongs

1. Look for a field first. A fact about a record is a field, and a count is the `total` of a query.
2. Then look for an existing call that could take one more option.
3. Work on images and stars belongs in `astrometricslib`. Planning a night and commanding equipment belongs in `wayfindinglib`, which may use the first library. The first never uses the second.
4. Put the call in the group of the thing it works on. A name has at most four parts, such as `astrometrics.processing.stacking.run`.
5. The public call only checks its input and passes the work to one private function. The `Owner:` line of its docstring names that function.

## What quality means

Each frame, stack, light curve and spectrum has a `quality`: a flat group of plain numbers. The headline is the number to look at first. A number that was not measured is `None`, never a guess. A number belongs there only if one or two plain sentences can say what it tells the user and what to do about it.

`quality` gives no verdict, with one exception: the `verdict` of a frame is one word on a new picture, such as `clouded`, so that you see it during the night. It decides nothing. Limits, reasons and warnings are checks of the job that made the result, and `jobs.get_checks` lists them. How the equipment did is the `performance` of an observation. It never copies the quality of a frame. A measured value and a catalog value are always kept apart.

## How a name gets approved

The owner of the project approves each public name before it is built. This covers calls, options and fields, and also a change or a removal. The request lists each name with its arguments and the screen or script that needs it. An old name is removed, not kept beside the new one.

## What guards the rules

| Check | What it catches |
| --- | --- |
| [Surface test of the image library](../test/test_public_surface.py) and [of the observatory library](../../wayfindinglib/test/test_public_surface.py) | A public name that was added, lost or renamed, a call that breaks a rule above, and an internal call used outside the simulator |
| The baseline file beside each test | It lists the known exceptions, each with its reason |
| [Metric test](../test/test_metric_readers.py) | A stored measurement that nothing reads |
| `lint-imports` | One part of the software using a private part of another |
| [Tool inventory](../../mcp_servers/inventory/README.md) | A public call with no decision about the AI tools |

## Related pages

- [Public interface of the image library](README.md) and [of the observatory library](../../wayfindinglib/api/README.md)
- [Using the libraries](../../documentation/api/using_the_libraries.md)
- [Moving a script function into the library](../../.github/CONTRIBUTING.md#moving-a-script-function-into-the-library)
