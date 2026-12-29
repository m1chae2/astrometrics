# Foundation

This folder holds the basic tools that both libraries, the app and the scripts share: settings, errors, logging, jobs, storage and tuned values. They live here so that no single part has to own them. The code here depends on nothing above it, such as a pipeline, so every other part can use it.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Files

| Folder or file | Purpose |
| --- | --- |
| [`jobs/`](jobs/README.md) | Runs slow work as a job with progress and a log |
| [`storage/`](storage/README.md) | Opens databases, locks shared things and writes library files safely |
| `config.py`, `config_schema.py` | Read and save the settings file |
| `equipment_settings.py`, `observatory_setups.py`, `observatory_site.py` | Read the equipment and the place of the observatory from the settings |
| `errors.py` | The errors of both libraries. Each one says how it is shown and logged |
| `arguments.py` | Checks that a call was given sensible values |
| `logging.py`, `warn_once.py` | Set up the log, and keep one mistake from filling it |
| `parameters.py`, `parameter_context.py`, `run_bases.py`, `tuning.py` | Collect the tuned values, find the right one for the equipment in use, and work out new ones |
| `launch_identity.py`, `offline.py` | Say what kind of run this is, and keep a simulated one off the network |
| `run_abandonment.py`, `run_tally.py`, `work_progress.py` | Stop a cancelled run and its programs, count what a run went through, and report its progress |
| `saved_stars.py` | Notes which stars a pipeline run saves, for its result |
| `unsaved_run.py` | Marks a run made with `save=False`, which must leave the library as it is |
| `versioned_cache.py` | Keeps a slow result until the data behind it changes |
| `system.py`, `_system_posix.py`, `_system_windows.py`, `paths.py` | Hide the differences between Linux and Windows |
| `astropy_setup.py` | Makes Astropy work without the network |
| `camera_names.py`, `enums.py`, `constants.py`, `version.py` | Names, fixed lists and numbers that several parts share |

## What to know

- **Status or error.** A telescope or service that cannot be reached is a status. An error is for something the user asked for that failed.
- **Unsure means offline.** If the settings say something unclear about the network, the app stays off it. A simulated telescope must never reach a real one.
- **No guessed site.** Without the observatory's position the caller is told so, because a made-up one would put a wrong correction into every time.
- **A missing tuned value** falls back to its default, and the job lists it. A limit that protects the equipment has no default, and the run is refused.

## Related pages

- [Settings](../../documentation/user_interface/manual/settings.md)
- [Quality checks](../../documentation/introduction/judging_quality.md)
- [Utilities](../utilities/README.md), the smaller helpers of this library
